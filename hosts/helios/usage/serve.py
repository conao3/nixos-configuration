"""Revalidating HTTP/1.1 server for the usage dashboard."""

import argparse
import datetime
import gzip
import json
import mimetypes
import os
import stat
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


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, directory):
        self.root = Path(directory).resolve(strict=True)
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.meters = {}
        self.version = 0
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

    def scan_meters(self):
        """Return the version and {key: (version, item)} of the current meters."""
        with self.lock:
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
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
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
        if self.command == "GET" and body:
            self.wfile.write(body)

    def send_meters(self, version, meters, since=0, histories=True):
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
        body = json.dumps({"ver": str(version), "at": at, "items": items}, separators=(",", ":")).encode()
        compress = self.compresses(len(body))
        if compress:
            body = gzip.compress(body, compresslevel=6, mtime=0)
        self.respond(etag, body, "application/json; charset=utf-8", compress)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ("/changes", "/summary.json"):
            version, meters = self.server.scan_meters()
            if url.path == "/changes":
                since = parse_qs(url.query).get("since", [""])[0]
                valid = since.isascii() and since.isdigit() and len(since) <= 20
                self.send_meters(version, meters, int(since) if valid else 0)
                return
            if meters:
                self.send_meters(version, meters, histories=False)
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    with DashboardServer((args.bind, args.port), args.directory) as server:
        server.serve_forever()
