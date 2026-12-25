"""Revalidating HTTP/1.1 server for the usage dashboard."""

import argparse
import datetime
import gzip
import json
import mimetypes
import os
import stat
import tempfile
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from collect import HISTORY_KEYS

TEXT = {".html", ".json", ".js", ".css", ".svg"}


def accepts_gzip(header):
    for entry in header.lower().split(","):
        name, *params = entry.split(";")
        if name.strip() != "gzip":
            continue
        for param in params:
            key, _, value = param.partition("=")
            if key.strip() == "q":
                try:
                    return 0 < float(value) <= 1
                except ValueError:
                    return False
        return True
    return False


def newest(items):
    # Compare instants, since collectors record different UTC offsets.
    best = at = None
    for item in items:
        try:
            instant = datetime.datetime.fromisoformat(item["time"]).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if best is None or instant > best:
            best, at = instant, item["time"]
    return at or ""


def valid_layout(columns):
    """Accept 1..20 non-empty columns of at most 100 names of 80 characters."""
    if not isinstance(columns, list) or not 1 <= len(columns) <= 20:
        return False
    count = 0
    for column in columns:
        if not isinstance(column, list) or not column:
            return False
        for name in column:
            if not isinstance(name, str) or not name or len(name) > 80:
                return False
            count += 1
    return count <= 100


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, directory):
        self.root = Path(directory).resolve(strict=True)
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.meters = {}
        self.version = 0
        self.layout_signature = None
        self.layout_columns = None
        self.layout_version = 0
        super().__init__(address, Handler)

    def open_file(self, relpath):
        # Walk relative to open directories so a concurrent symlink swap cannot
        # redirect a request outside the dashboard.
        parts = relpath.split("/")
        if any(not part or part.startswith(".") for part in parts):
            raise FileNotFoundError
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(self.root, flags)
        try:
            for part in parts[:-1]:
                child = os.open(part, flags, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        finally:
            os.close(parent)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise FileNotFoundError
        return os.fdopen(fd, "rb"), st

    def _scan_layout(self):
        # Caller holds self.lock. Track layout.json by (mtime, size, inode) so
        # edits made outside this server still reach polling clients exactly once.
        try:
            st = (self.root / "layout.json").stat(follow_symlinks=False)
            signature = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            signature = None
        if signature == self.layout_signature:
            return
        had_layout = self.layout_signature is not None
        self.layout_signature = signature
        self.layout_columns = None
        if signature is not None:
            try:
                file, _ = self.open_file("layout.json")
                with file:
                    layout = json.load(file)
                columns = layout.get("columns") if isinstance(layout, dict) else None
                self.layout_columns = columns if valid_layout(columns) else None
            except (OSError, ValueError):
                self.layout_columns = None
        # A missing file at startup keeps version 0 so the combined version never moves;
        # removing a previously saved layout bumps the version so polling clients reset.
        self.layout_version = (
            0 if signature is None and not had_layout and self.layout_columns is None else self.version + 1
        )
        self.version = max(self.version, self.layout_version)

    def read_layout(self):
        """Return (version, columns) of the saved layout, or (0, None) for the default."""
        with self.lock:
            self._scan_layout()
            return self.layout_version, self.layout_columns

    def write_layout(self, columns):
        """Save columns atomically as layout.json and return (version, columns)."""
        if columns is not None and not valid_layout(columns):
            raise ValueError("invalid layout")
        with self.lock:
            fd, temp = tempfile.mkstemp(dir=self.root, prefix=".layout-", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(json.dumps({"columns": columns}, separators=(",", ":")).encode())
                os.replace(temp, self.root / "layout.json")
            except BaseException:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
                raise
            st = (self.root / "layout.json").stat(follow_symlinks=False)
            self.version += 1
            self.layout_signature = (st.st_mtime_ns, st.st_size, st.st_ino)
            self.layout_columns = columns
            self.layout_version = self.version
            return self.version, columns

    def delete_layout(self):
        """Remove layout.json to restore the default layout and return the new version."""
        with self.lock:
            try:
                (self.root / "layout.json").unlink()
            except FileNotFoundError:
                pass
            self.version += 1
            self.layout_signature = None
            self.layout_columns = None
            self.layout_version = self.version
            return self.version

    def scan_meters(self):
        """Return the version and {key: (version, item)} of the current meters."""
        with self.lock:
            self._scan_layout()
            found = []
            try:
                with os.scandir(self.root / "meters") as entries:
                    for entry in entries:
                        if not entry.name.endswith(".json") or entry.name.startswith("."):
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        found.append((st.st_mtime_ns, entry.name, st.st_size, st.st_ino))
            except OSError:
                pass
            meters = {}
            baseline = self.version
            for mtime, name, *signature in sorted(found):
                signature = (mtime, *signature)
                cached = self.meters.get(name)
                if not cached or cached[0] != signature:
                    try:
                        file, _ = self.open_file(f"meters/{name}")
                        with file:
                            item = json.load(file)
                    except (OSError, ValueError):
                        item = None
                    # A collector can rename its file after another one with a newer
                    # mtime was already served. Move it past every served version so
                    # that pages polling from that version still receive it.
                    version = mtime if mtime > baseline else self.version + 1
                    cached = signature, version, item if isinstance(item, dict) else None
                if cached[2] is not None:
                    self.version = max(self.version, cached[1])
                meters[name] = cached
            self.meters = meters
            return self.version, {
                name.removesuffix(".json"): (version, item)
                for name, (_, version, item) in meters.items() if item is not None
            }

    def content(self, key, file, compress):
        with self.lock:
            if key not in self.cache:
                self.cache[key] = {False: file.read()}
                if len(self.cache) > 64:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(key)
            variants = self.cache[key]
            if compress and True not in variants:
                variants[True] = gzip.compress(variants[False], compresslevel=6, mtime=0)
            return variants[compress]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def __getattr__(self, name):
        # BaseHTTPRequestHandler dispatches methods by looking up do_<verb>.
        if name.startswith("do_"):
            return self.method_not_allowed
        raise AttributeError(name)

    def method_not_allowed(self):
        allowed = "GET, HEAD, PUT, DELETE" if urlsplit(self.path).path == "/layout" else "GET, HEAD"
        self.send_response(405)
        self.send_header("Allow", allowed)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def matches(self, etag):
        tokens = self.headers.get("If-None-Match", "").split(",")
        return any(token.strip().removeprefix("W/") in ("*", etag) for token in tokens)

    def compresses(self, size):
        return size >= 256 and accepts_gzip(self.headers.get("Accept-Encoding", ""))

    def respond(self, etag, body, mime="", compressed=False):
        """Send the body, or 304 when it is None."""
        self.send_response(304 if body is None else 200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body or b"")))
        if body is not None:
            self.send_header("Content-Type", mime)
            if compressed:
                self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def send_meters(self, version, meters, since=0, histories=True, layout=(0, None)):
        etag = f'"{version}"'
        if self.matches(etag) or 0 < since and version <= since:
            self.respond(etag, None)
            return
        items = {key: item for key, (changed, item) in sorted(meters.items()) if changed > since}
        if not histories:
            items = {
                key: {field: value for field, value in item.items() if field not in HISTORY_KEYS}
                for key, item in items.items()
            }
        at = newest(item for _, item in meters.values())
        payload = {"ver": str(version), "at": at, "items": items}
        layout_version, columns = layout
        if layout_version > since:
            payload["layout"] = columns
        body = json.dumps(payload, separators=(",", ":")).encode()
        compress = self.compresses(len(body))
        if compress:
            body = gzip.compress(body, compresslevel=6, mtime=0)
        self.respond(etag, body, "application/json; charset=utf-8", compress)

    def send_layout(self):
        version, columns = self.server.read_layout()
        etag = f'"{version}"'
        body = None if self.matches(etag) else json.dumps(
            {"columns": columns}, separators=(",", ":")
        ).encode()
        self.respond(etag, body, "application/json; charset=utf-8")

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/layout":
            return self.send_layout()
        if url.path in ("/changes", "/summary.json"):
            version, meters = self.server.scan_meters()
            layout = self.server.read_layout()
            if url.path == "/changes":
                since = parse_qs(url.query).get("since", [""])[0]
                valid = since.isascii() and since.isdigit() and len(since) <= 20
                self.send_meters(version, meters, int(since) if valid else 0, layout=layout)
                return
            if meters:
                self.send_meters(version, meters, histories=False, layout=layout)
                return
        try:
            path = unquote(url.path, errors="strict")
            if not path.startswith("/"):
                raise FileNotFoundError
            relpath = "index.html" if path == "/" else path[1:]
            file, st = self.server.open_file(relpath)
            with file:
                etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
                text = Path(relpath).suffix.lower() in TEXT
                compress = text and self.compresses(st.st_size)
                key = (relpath, st.st_mtime_ns, st.st_size)
                body = None if self.matches(etag) else self.server.content(key, file, compress)
        except (OSError, ValueError):
            self.send_error(404)
            return
        mime = mimetypes.guess_type(relpath)[0] or "application/octet-stream"
        self.respond(etag, body, mime + ("; charset=utf-8" if text else ""), compress)

    do_HEAD = do_GET

    def do_PUT(self):
        if urlsplit(self.path).path != "/layout":
            return self.method_not_allowed()
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length > 16384:
            self.send_error(413)
            return
        try:
            data = json.loads(self.rfile.read(length))
            columns = data["columns"]
        except (ValueError, TypeError, KeyError):
            self.send_error(400)
            return
        if columns is not None and not valid_layout(columns):
            self.send_error(400)
            return
        version, columns = self.server.write_layout(columns)
        body = json.dumps({"ver": str(version), "columns": columns}, separators=(",", ":")).encode()
        self.respond(f'"{version}"', body, "application/json; charset=utf-8")

    def do_DELETE(self):
        if urlsplit(self.path).path != "/layout":
            return self.method_not_allowed()
        version = self.server.delete_layout()
        body = json.dumps({"ver": str(version), "columns": None}, separators=(",", ":")).encode()
        self.respond(f'"{version}"', body, "application/json; charset=utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    with DashboardServer((args.bind, args.port), args.directory) as server:
        server.serve_forever()
