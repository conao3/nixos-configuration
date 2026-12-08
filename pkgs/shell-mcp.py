#!/usr/bin/env python3
"""Lightweight Streamable HTTP MCP server for Linux command execution and file operations.

Zero external dependencies (Python 3 standard library only). Designed to run as a
per-host systemd user service behind ContextForge (`shell-helios` / `shell-eos`).
"""

from __future__ import annotations

import difflib
import fnmatch
import hmac
import json
import logging
import os
import platform
import pwd
import re
import signal
import socket
import stat
import subprocess
import tempfile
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
MAX_EDIT_FILE_BYTES = 10 * 1024 * 1024
MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024
SEARCH_TIME_LIMIT_SECONDS = 15.0
DEFAULT_LIST_MAX_ENTRIES = 200
MAX_LIST_ENTRIES = 2000
DEFAULT_SEARCH_MAX_RESULTS = 100
MAX_SEARCH_RESULTS = 1000
SKIP_SEARCH_DIRS = {
    ".git",
    "node_modules",
    "target",
    "__pycache__",
    ".venv",
    "venv",
    ".direnv",
}


def is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample[:8192]


def get_umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


def atomic_write_text(path: str, content: str, *, create_parents: bool) -> bool:
    parent = os.path.dirname(path) or "."
    if create_parents:
        os.makedirs(parent, exist_ok=True)
    elif not os.path.isdir(parent):
        raise FileNotFoundError(f"Parent directory does not exist: {parent}")

    existed = os.path.exists(path)
    mode = stat.S_IMODE(os.stat(path).st_mode) if existed else (0o666 & ~get_umask())
    data = content.encode("utf-8")

    fd, tmp_path = tempfile.mkstemp(prefix=".shell-mcp-", dir=parent)
    fd_owned = True
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            fd_owned = False
            f.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return not existed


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
        {
            "name": "read_file",
            "description": (
                f"Read a UTF-8 text file on host '{host_label}' with optional 1-based line range "
                "and byte limit."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "File path (supports ~ expansion; relative paths resolve from default cwd).",
                    },
                    "start_line": {
                        "type": "integer",
                        "minimum": 1,
                        "default": 1,
                        "description": "1-based inclusive start line.",
                    },
                    "end_line": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Optional 1-based inclusive end line.",
                    },
                    "max_bytes": {
                        "type": "integer",
                        "minimum": MIN_OUTPUT_BYTES,
                        "maximum": MAX_OUTPUT_BYTES,
                        "default": DEFAULT_MAX_OUTPUT_BYTES,
                        "description": f"Maximum bytes returned (default {DEFAULT_MAX_OUTPUT_BYTES}, max {MAX_OUTPUT_BYTES}).",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "write_file",
            "description": (
                f"Create or overwrite a UTF-8 text file atomically on host '{host_label}'."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "File path (supports ~ expansion; relative paths resolve from default cwd).",
                    },
                    "content": {
                        "type": "string",
                        "description": "Full text content to write.",
                    },
                    "create_parents": {
                        "type": "boolean",
                        "default": True,
                        "description": "Create missing parent directories (default true).",
                    },
                    "overwrite": {
                        "type": "boolean",
                        "default": True,
                        "description": "Allow overwriting an existing file (default true).",
                    },
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "edit_file",
            "description": (
                f"Replace exact text in a UTF-8 file on host '{host_label}' atomically and "
                "return a unified diff."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "File path (supports ~ expansion; relative paths resolve from default cwd).",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "Exact non-empty substring to replace.",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "Replacement text (empty string deletes old_text).",
                    },
                    "replace_all": {
                        "type": "boolean",
                        "default": False,
                        "description": "Replace all occurrences instead of requiring a unique match (default false).",
                    },
                },
                "required": ["path", "old_text", "new_text"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "list_directory",
            "description": (
                f"List entries in a directory on host '{host_label}' with types and file sizes."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory path (supports ~ expansion; defaults to user home).",
                    },
                    "include_hidden": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include dotfiles and dot-directories (default false).",
                    },
                    "max_entries": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_LIST_ENTRIES,
                        "default": DEFAULT_LIST_MAX_ENTRIES,
                        "description": f"Maximum entries returned (default {DEFAULT_LIST_MAX_ENTRIES}, max {MAX_LIST_ENTRIES}).",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "search_files",
            "description": (
                f"Search filenames by glob or text content recursively under a directory on host '{host_label}'."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Root directory to search (supports ~ expansion; defaults to user home).",
                    },
                    "glob": {
                        "type": "string",
                        "description": "Optional filename or relative path glob pattern (e.g. '*.py', 'src/*.ts').",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional text or regex pattern to search inside file contents.",
                    },
                    "regex": {
                        "type": "boolean",
                        "default": False,
                        "description": "Treat `query` as a regular expression (default false).",
                    },
                    "case_sensitive": {
                        "type": "boolean",
                        "default": True,
                        "description": "Case-sensitive content match (default true).",
                    },
                    "include_hidden": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include hidden files and directories (default false).",
                    },
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SEARCH_RESULTS,
                        "default": DEFAULT_SEARCH_MAX_RESULTS,
                        "description": f"Maximum matches returned (default {DEFAULT_SEARCH_MAX_RESULTS}, max {MAX_SEARCH_RESULTS}).",
                    },
                },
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

    def _resolve_path(self, raw_path: Any, *, allow_default: bool = False) -> tuple[str | None, str | None]:
        if raw_path is None or raw_path == "":
            if allow_default:
                return self.default_cwd, None
            return None, "`path` must be a non-empty string."
        if not isinstance(raw_path, str):
            return None, "`path` must be a string."
        expanded = os.path.expanduser(raw_path)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self.default_cwd, expanded)
        return os.path.abspath(expanded), None

    def _read_file(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        path, err = self._resolve_path(args.get("path"))
        if err or path is None:
            return {"error": err}, True

        raw_start = args.get("start_line", 1)
        if isinstance(raw_start, bool) or not isinstance(raw_start, int) or raw_start < 1:
            return {"error": "`start_line` must be an integer >= 1."}, True

        raw_end = args.get("end_line")
        if raw_end is not None:
            if isinstance(raw_end, bool) or not isinstance(raw_end, int) or raw_end < 1:
                return {"error": "`end_line` must be an integer >= 1."}, True
            if raw_end < raw_start:
                return {"error": "`end_line` must be >= `start_line`."}, True

        raw_max = args.get("max_bytes", DEFAULT_MAX_OUTPUT_BYTES)
        if isinstance(raw_max, bool) or not isinstance(raw_max, int):
            return {"error": "`max_bytes` must be an integer."}, True
        max_bytes = max(MIN_OUTPUT_BYTES, min(MAX_OUTPUT_BYTES, raw_max))

        if not os.path.exists(path):
            return {"error": f"File not found: {path}"}, True
        if os.path.isdir(path):
            return {"error": f"Path is a directory: {path}"}, True

        try:
            size_bytes = os.path.getsize(path)
            with open(path, "rb") as f:
                sample = f.read(8192)
                if is_binary_bytes(sample):
                    return {
                        "error": f"Refusing to read binary file ({size_bytes} bytes): {path}",
                    }, True
                f.seek(0)
                chunks: list[bytes] = []
                used_bytes = 0
                truncated = False
                next_start_line: int | None = None
                total_lines = 0
                last_included_line = 0

                for lineno, line_bytes in enumerate(f, start=1):
                    total_lines = lineno
                    if lineno < raw_start:
                        continue
                    if raw_end is not None and lineno > raw_end:
                        continue
                    if truncated:
                        continue
                    if used_bytes + len(line_bytes) > max_bytes:
                        if not chunks:
                            chunks.append(line_bytes[:max_bytes])
                            last_included_line = lineno
                            next_start_line = lineno + 1
                        else:
                            next_start_line = lineno
                        truncated = True
                        continue
                    chunks.append(line_bytes)
                    used_bytes += len(line_bytes)
                    last_included_line = lineno
        except OSError as exc:
            return {"error": f"Failed to read {path}: {exc}"}, True

        content = b"".join(chunks).decode("utf-8", errors="replace")
        effective_end = last_included_line if last_included_line else (raw_start - 1)
        result: dict[str, Any] = {
            "host": self.host_label,
            "path": path,
            "start_line": raw_start,
            "end_line": effective_end,
            "total_lines": total_lines,
            "size_bytes": size_bytes,
            "truncated": truncated,
            "content": content,
        }
        if truncated and next_start_line is not None and next_start_line <= total_lines:
            result["next_start_line"] = next_start_line
        return result, False

    def _write_file(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        path, err = self._resolve_path(args.get("path"))
        if err or path is None:
            return {"error": err}, True

        content = args.get("content")
        if not isinstance(content, str):
            return {"error": "`content` must be a string."}, True

        create_parents = args.get("create_parents", True)
        if not isinstance(create_parents, bool):
            return {"error": "`create_parents` must be a boolean."}, True

        overwrite = args.get("overwrite", True)
        if not isinstance(overwrite, bool):
            return {"error": "`overwrite` must be a boolean."}, True

        if os.path.isdir(path):
            return {"error": f"Path is a directory: {path}"}, True
        if not overwrite and os.path.exists(path):
            return {"error": f"File already exists and overwrite is false: {path}"}, True

        try:
            created = atomic_write_text(path, content, create_parents=create_parents)
        except OSError as exc:
            return {"error": f"Failed to write {path}: {exc}"}, True

        bytes_written = len(content.encode("utf-8"))
        lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
        log.info(
            "write_file host=%s path=%s created=%s bytes=%d",
            self.host_label,
            path,
            created,
            bytes_written,
        )
        return {
            "host": self.host_label,
            "path": path,
            "created": created,
            "bytes_written": bytes_written,
            "lines": lines,
        }, False

    def _edit_file(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        path, err = self._resolve_path(args.get("path"))
        if err or path is None:
            return {"error": err}, True

        old_text = args.get("old_text")
        if not isinstance(old_text, str) or old_text == "":
            return {"error": "`old_text` must be a non-empty string."}, True

        new_text = args.get("new_text")
        if not isinstance(new_text, str):
            return {"error": "`new_text` must be a string."}, True

        replace_all = args.get("replace_all", False)
        if not isinstance(replace_all, bool):
            return {"error": "`replace_all` must be a boolean."}, True

        if not os.path.exists(path):
            return {"error": f"File not found: {path}"}, True
        if os.path.isdir(path):
            return {"error": f"Path is a directory: {path}"}, True

        try:
            size_bytes = os.path.getsize(path)
            if size_bytes > MAX_EDIT_FILE_BYTES:
                return {
                    "error": f"File exceeds {MAX_EDIT_FILE_BYTES} bytes limit: {path}",
                }, True
            with open(path, "rb") as f:
                raw = f.read()
        except OSError as exc:
            return {"error": f"Failed to read {path}: {exc}"}, True

        if is_binary_bytes(raw):
            return {"error": f"Refusing to edit binary file: {path}"}, True

        try:
            original = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            return {"error": f"File is not valid UTF-8 ({path}): {exc}"}, True

        count = original.count(old_text)
        if count == 0:
            return {"error": f"`old_text` not found in {path}."}, True
        if count > 1 and not replace_all:
            return {
                "error": (
                    f"`old_text` matched {count} times in {path}; "
                    "provide more surrounding context or set `replace_all: true`."
                ),
            }, True

        updated = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)
        replacements = count if replace_all else 1

        try:
            atomic_write_text(path, updated, create_parents=False)
        except OSError as exc:
            return {"error": f"Failed to write {path}: {exc}"}, True

        diff_lines = list(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=f"a/{os.path.basename(path)}",
                tofile=f"b/{os.path.basename(path)}",
            )
        )
        diff_text, diff_trunc = truncate_utf8("".join(diff_lines).encode("utf-8"), 32768)
        log.info(
            "edit_file host=%s path=%s replacements=%d",
            self.host_label,
            path,
            replacements,
        )
        return {
            "host": self.host_label,
            "path": path,
            "replacements": replacements,
            "diff": diff_text,
            "diff_truncated": diff_trunc,
        }, False

    def _list_directory(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        path, err = self._resolve_path(args.get("path"), allow_default=True)
        if err or path is None:
            return {"error": err}, True

        include_hidden = args.get("include_hidden", False)
        if not isinstance(include_hidden, bool):
            return {"error": "`include_hidden` must be a boolean."}, True

        raw_max = args.get("max_entries", DEFAULT_LIST_MAX_ENTRIES)
        if isinstance(raw_max, bool) or not isinstance(raw_max, int):
            return {"error": "`max_entries` must be an integer."}, True
        max_entries = max(1, min(MAX_LIST_ENTRIES, raw_max))

        if not os.path.exists(path):
            return {"error": f"Directory not found: {path}"}, True
        if not os.path.isdir(path):
            return {"error": f"Path is not a directory: {path}"}, True

        entries: list[dict[str, Any]] = []
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if not include_hidden and entry.name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            kind = "symlink"
                            size_bytes = None
                        elif entry.is_dir(follow_symlinks=False):
                            kind = "dir"
                            size_bytes = None
                        elif entry.is_file(follow_symlinks=False):
                            kind = "file"
                            size_bytes = entry.stat(follow_symlinks=False).st_size
                        else:
                            kind = "other"
                            size_bytes = None
                    except OSError:
                        kind = "other"
                        size_bytes = None
                    item: dict[str, Any] = {"name": entry.name, "type": kind}
                    if size_bytes is not None:
                        item["size_bytes"] = size_bytes
                    entries.append(item)
        except OSError as exc:
            return {"error": f"Failed to list {path}: {exc}"}, True

        entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"]))
        total_entries = len(entries)
        truncated = total_entries > max_entries
        return {
            "host": self.host_label,
            "path": path,
            "total_entries": total_entries,
            "truncated": truncated,
            "entries": entries[:max_entries],
        }, False

    def _search_files(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        root, err = self._resolve_path(args.get("path"), allow_default=True)
        if err or root is None:
            return {"error": err}, True

        glob_pat = args.get("glob")
        if glob_pat is not None and not isinstance(glob_pat, str):
            return {"error": "`glob` must be a string."}, True

        query = args.get("query")
        if query is not None and not isinstance(query, str):
            return {"error": "`query` must be a string."}, True
        if query == "":
            query = None

        use_regex = args.get("regex", False)
        if not isinstance(use_regex, bool):
            return {"error": "`regex` must be a boolean."}, True

        case_sensitive = args.get("case_sensitive", True)
        if not isinstance(case_sensitive, bool):
            return {"error": "`case_sensitive` must be a boolean."}, True

        include_hidden = args.get("include_hidden", False)
        if not isinstance(include_hidden, bool):
            return {"error": "`include_hidden` must be a boolean."}, True

        raw_max = args.get("max_results", DEFAULT_SEARCH_MAX_RESULTS)
        if isinstance(raw_max, bool) or not isinstance(raw_max, int):
            return {"error": "`max_results` must be an integer."}, True
        max_results = max(1, min(MAX_SEARCH_RESULTS, raw_max))

        if not os.path.exists(root):
            return {"error": f"Path not found: {root}"}, True
        if not os.path.isdir(root):
            return {"error": f"Path is not a directory: {root}"}, True

        compiled_re: re.Pattern[str] | None = None
        needle = ""
        if query is not None:
            if use_regex:
                flags = 0 if case_sensitive else re.IGNORECASE
                try:
                    compiled_re = re.compile(query, flags)
                except re.error as exc:
                    return {"error": f"Invalid regex: {exc}"}, True
            else:
                needle = query if case_sensitive else query.lower()

        deadline = time.monotonic() + SEARCH_TIME_LIMIT_SECONDS
        matches: list[Any] = []
        truncated = False
        timed_out = False

        for dirpath, dirnames, filenames in os.walk(root):
            if time.monotonic() >= deadline:
                timed_out = True
                break

            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in SKIP_SEARCH_DIRS and (include_hidden or not d.startswith("."))
            )
            filenames.sort()

            for fname in filenames:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                if not include_hidden and fname.startswith("."):
                    continue

                full_path = os.path.join(dirpath, fname)
                rel_path = os.path.relpath(full_path, root)
                if glob_pat:
                    if "/" in glob_pat:
                        if not fnmatch.fnmatch(rel_path, glob_pat):
                            continue
                    elif not (fnmatch.fnmatch(fname, glob_pat) or fnmatch.fnmatch(rel_path, glob_pat)):
                        continue

                if query is None:
                    matches.append(rel_path)
                    if len(matches) >= max_results:
                        truncated = True
                        break
                    continue

                try:
                    if os.path.islink(full_path):
                        continue
                    if os.path.getsize(full_path) > MAX_SEARCH_FILE_BYTES:
                        continue
                    with open(full_path, "rb") as f:
                        sample = f.read(8192)
                        if is_binary_bytes(sample):
                            continue
                        raw = sample + f.read()
                except OSError:
                    continue

                text = raw.decode("utf-8", errors="replace")
                for lineno, line in enumerate(text.splitlines(), start=1):
                    matched = (
                        bool(compiled_re.search(line))
                        if compiled_re is not None
                        else (needle in (line if case_sensitive else line.lower()))
                    )
                    if matched:
                        matches.append({"path": rel_path, "line": lineno, "text": line[:500]})
                        if len(matches) >= max_results:
                            truncated = True
                            break
                if truncated:
                    break

            if truncated or timed_out:
                break

        return {
            "host": self.host_label,
            "path": root,
            "mode": "content" if query is not None else "files",
            "truncated": truncated,
            "timed_out": timed_out,
            "matches": matches,
        }, False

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

            tool_dispatch = {
                "run_command": self._run_command,
                "read_file": self._read_file,
                "write_file": self._write_file,
                "edit_file": self._edit_file,
                "list_directory": self._list_directory,
                "search_files": self._search_files,
            }
            if tool_name in tool_dispatch:
                result_obj, is_err = tool_dispatch[tool_name](args)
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
