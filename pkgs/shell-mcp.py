#!/usr/bin/env python3
"""Lightweight Streamable HTTP MCP server for Linux command execution.

Zero external dependencies (Python 3 standard library only). Designed to run as a
per-host systemd user service behind ContextForge (`shell-helios` / `shell-eos`).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import platform
import pwd
import signal
import socket
import subprocess
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("shell-mcp")

SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}

DEFAULT_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 600
DEFAULT_MAX_OUTPUT_BYTES = 65536
MAX_OUTPUT_BYTES = 262144
MIN_OUTPUT_BYTES = 1024


def truncate_utf8(data: bytes, max_bytes: int) -> tuple[str, bool]:
    if len(data) <= max_bytes:
        return data.decode("utf-8", errors="replace"), False
    head = data[:max_bytes].decode("utf-8", errors="replace")
    omitted = len(data) - max_bytes
    return f"{head}\n... [truncated {omitted} bytes]", True


def build_tools_spec(host_label: str) -> list[dict[str, Any]]:
    return [
        {
            "name": "run_command",
            "description": (
                f"Execute a Linux shell command on host '{host_label}' using `bash -lc` "
                "and return exit_code, stdout, stderr, and duration_ms."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command string to execute via `bash -lc`.",
                    },
                    "cwd": {
                        "type": "string",
                        "description": "Optional working directory (supports ~ expansion; defaults to user home).",
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_TIMEOUT_SECONDS,
                        "default": DEFAULT_TIMEOUT_SECONDS,
                        "description": f"Timeout in seconds (default {DEFAULT_TIMEOUT_SECONDS}, max {MAX_TIMEOUT_SECONDS}).",
                    },
                    "max_output_bytes": {
                        "type": "integer",
                        "minimum": MIN_OUTPUT_BYTES,
                        "maximum": MAX_OUTPUT_BYTES,
                        "default": DEFAULT_MAX_OUTPUT_BYTES,
                        "description": f"Maximum bytes returned per stream (default {DEFAULT_MAX_OUTPUT_BYTES}, max {MAX_OUTPUT_BYTES}).",
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "host_info",
            "description": (
                f"Return basic system identity and load information for host '{host_label}'."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
    ]


class ShellMcpApp:
    def __init__(
        self,
        *,
        host_label: str | None = None,
        default_cwd: str | None = None,
        bearer_token: str = "",
        bash_bin: str = "bash",
    ) -> None:
        self.host_label = host_label or socket.gethostname()
        self.default_cwd = os.path.expanduser(default_cwd or os.environ.get("HOME") or os.getcwd())
        self.bearer_token = bearer_token
        self.bash_bin = bash_bin

    def check_auth(self, auth_header: str) -> bool:
        if not self.bearer_token:
            return True
        if not auth_header.startswith("Bearer "):
            return False
        provided = auth_header[7:].strip()
        return hmac.compare_digest(provided, self.bearer_token)

    def _run_command(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return {"error": "`command` must be a non-empty string."}, True

        raw_cwd = args.get("cwd")
        if raw_cwd is None or raw_cwd == "":
            cwd = self.default_cwd
        elif isinstance(raw_cwd, str):
            cwd = os.path.abspath(os.path.expanduser(raw_cwd))
        else:
            return {"error": "`cwd` must be a string."}, True

        if not os.path.isdir(cwd):
            return {"error": f"Working directory does not exist: {cwd}"}, True

        raw_timeout = args.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
        try:
            timeout = int(raw_timeout)
        except (TypeError, ValueError):
            return {"error": "`timeout_seconds` must be an integer."}, True
        timeout = max(1, min(MAX_TIMEOUT_SECONDS, timeout))

        raw_max_out = args.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES)
        try:
            max_out = int(raw_max_out)
        except (TypeError, ValueError):
            return {"error": "`max_output_bytes` must be an integer."}, True
        max_out = max(MIN_OUTPUT_BYTES, min(MAX_OUTPUT_BYTES, max_out))

        start = time.monotonic()
        timed_out = False
        proc = subprocess.Popen(
            [self.bash_bin, "-lc", command],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out_bytes, err_bytes = proc.communicate(timeout=timeout)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                out_bytes, err_bytes = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                out_bytes, err_bytes = proc.communicate()
            exit_code = proc.returncode if proc.returncode is not None else -1

        duration_ms = int((time.monotonic() - start) * 1000)
        stdout_text, stdout_trunc = truncate_utf8(out_bytes or b"", max_out)
        stderr_text, stderr_trunc = truncate_utf8(err_bytes or b"", max_out)

        cmd_preview = command.replace("\n", " ")[:160]
        log.info(
            "run_command host=%s cwd=%s exit=%s timed_out=%s duration_ms=%d cmd=%r",
            self.host_label,
            cwd,
            exit_code,
            timed_out,
            duration_ms,
            cmd_preview,
        )

        return (
            {
                "host": self.host_label,
                "cwd": cwd,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_ms": duration_ms,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "stdout_truncated": stdout_trunc,
                "stderr_truncated": stderr_trunc,
            },
            False,
        )

    def _host_info(self) -> dict[str, Any]:
        loadavg = list(os.getloadavg()) if hasattr(os, "getloadavg") else []
        uptime_seconds: float | None = None
        try:
            with open("/proc/uptime", "r", encoding="utf-8") as f:
                uptime_seconds = float(f.read().split()[0])
        except OSError:
            pass
        return {
            "host": self.host_label,
            "hostname": socket.gethostname(),
            "user": pwd.getpwuid(os.getuid()).pw_name,
            "home": self.default_cwd,
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "uptime_seconds": uptime_seconds,
            "loadavg": loadavg,
        }

    def handle_rpc(self, payload: Any) -> tuple[int, dict[str, Any] | None]:
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            return 400, {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
            }
        method = payload.get("method", "")
        req_id = payload.get("id")
        params = payload.get("params") or {}

        if "id" not in payload or (req_id is None and method.startswith("notifications/")):
            return 202, None

        if method == "initialize":
            requested_ver = params.get("protocolVersion", "2025-03-26")
            proto = requested_ver if requested_ver in SUPPORTED_PROTOCOL_VERSIONS else "2025-03-26"
            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": f"shell-mcp-{self.host_label}",
                        "version": "1.0.0",
                    },
                },
            }

        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": build_tools_spec(self.host_label)},
            }

        if method == "tools/call":
            tool_name = params.get("name", "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "arguments must be an object"}],
                        "isError": True,
                    },
                }

            if tool_name == "run_command":
                result_obj, is_err = self._run_command(args)
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(result_obj, ensure_ascii=False, indent=2)}
                        ],
                        "isError": is_err,
                    },
                }

            if tool_name == "host_info":
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(self._host_info(), ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                }

            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }

        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def make_handler(app: ShellMcpApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            log.info("%s - %s", self.address_string(), fmt % args)

        def _send_json(self, status: int, body: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_empty(self, status: int, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()

        def _read_body(self, max_bytes: int = 2 * 1024 * 1024) -> bytes:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > max_bytes:
                raise ValueError("request body too large")
            return self.rfile.read(length) if length else b""

        def do_OPTIONS(self) -> None:
            self._send_empty(
                HTTPStatus.NO_CONTENT,
                {"Allow": "POST, DELETE, HEAD, OPTIONS"},
            )

        def do_HEAD(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path in ("/health", "/mcp"):
                if path == "/mcp" and not app.check_auth(self.headers.get("Authorization") or ""):
                    self._send_empty(401)
                    return
                self._send_empty(200)
                return
            self._send_empty(404)

        def do_DELETE(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/mcp":
                self._send_empty(HTTPStatus.NO_CONTENT)
                return
            self._send_json(404, {"error": "not_found"})

        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                self._send_json(200, {"status": "ok", "host": app.host_label})
                return
            if path == "/mcp":
                if not app.check_auth(self.headers.get("Authorization") or ""):
                    self._send_json(401, {"error": "unauthorized"})
                    return
                self._send_empty(405, {"Allow": "POST, DELETE, HEAD, OPTIONS"})
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            try:
                raw_body = self._read_body()
            except ValueError:
                self.close_connection = True
                self._send_json(413, {"error": "payload_too_large"})
                return

            path = urllib.parse.urlsplit(self.path).path
            if path != "/mcp":
                self._send_json(404, {"error": "not_found"})
                return

            if not app.check_auth(self.headers.get("Authorization") or ""):
                self._send_json(401, {"error": "unauthorized"})
                return

            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self._send_json(
                    400,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                )
                return

            status, resp = app.handle_rpc(payload)
            if status == 202 or resp is None:
                self._send_empty(202)
            else:
                self._send_json(status, resp)

    return Handler


def read_token_file(path: str | None) -> str:
    if not path:
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def main() -> None:
    host = os.environ.get("SHELL_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("SHELL_MCP_PORT", "3735"))
    host_label = os.environ.get("SHELL_MCP_LABEL") or socket.gethostname()
    default_cwd = os.environ.get("SHELL_MCP_DEFAULT_CWD") or os.environ.get("HOME")
    token = os.environ.get("SHELL_MCP_TOKEN") or read_token_file(os.environ.get("SHELL_MCP_TOKEN_FILE"))
    bash_bin = os.environ.get("SHELL_MCP_BASH", "bash")

    app = ShellMcpApp(
        host_label=host_label,
        default_cwd=default_cwd,
        bearer_token=token,
        bash_bin=bash_bin,
    )
    server = ThreadingHTTPServer((host, port), make_handler(app))
    log.info("shell-mcp (%s) listening on %s:%d", host_label, host, port)
    server.serve_forever()


if __name__ == "__main__":
    main()
