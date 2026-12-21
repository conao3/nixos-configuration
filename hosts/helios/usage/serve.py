"""Revalidating HTTP/1.1 server for the usage dashboard."""

import argparse
import gzip
import mimetypes
import os
import stat
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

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


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, directory):
        self.root = Path(directory).resolve(strict=True)
        self.cache = OrderedDict()
        self.lock = threading.Lock()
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

    def do_GET(self):
        try:
            path = unquote(urlsplit(self.path).path, errors="strict")
            if not path.startswith("/"):
                raise FileNotFoundError
            relpath = "index.html" if path == "/" else path[1:]
            file, st = self.server.open_file(relpath)
            with file:
                etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
                matches = self.headers.get("If-None-Match", "").split(",")
                unchanged = any(token.strip().removeprefix("W/") in ("*", etag) for token in matches)
                ext = Path(relpath).suffix.lower()
                compress = (ext in TEXT and st.st_size >= 256
                            and accepts_gzip(self.headers.get("Accept-Encoding", "")))
                key = (relpath, st.st_mtime_ns, st.st_size)
                body = b"" if unchanged else self.server.content(key, file, compress)
        except (OSError, ValueError):
            self.send_error(404)
            return

        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        if not unchanged:
            mime = mimetypes.guess_type(relpath)[0] or "application/octet-stream"
            self.send_header("Content-Type", mime + ("; charset=utf-8" if ext in TEXT else ""))
            if compress:
                self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command == "GET" and body:
            self.wfile.write(body)

    do_HEAD = do_GET


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    with DashboardServer((args.bind, args.port), args.directory) as server:
        server.serve_forever()
