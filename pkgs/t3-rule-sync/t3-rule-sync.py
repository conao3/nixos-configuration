#!/usr/bin/env python3
"""Print the always-loaded agent rules as JSON for T3 Code's running-thread rule sync.

Output: {"sources": {"<name>": "<text>"}}. A source that cannot be read in time
is left out, so the server keeps the text it already has. The exit code is
always 0 and errors are never printed.

The server (pkgs/t3code-running-thread-rule-sync.patch) runs this at most once a
minute when a turn starts, and sends each running thread the lines that are new
since its last turn. T3_RULE_SNAPSHOT_COMMAND in the server environment replaces
the command; an empty value turns the sync off.

Environment:
    T3_RULE_SYNC_REPO           nixos-configuration checkout (default: this file's)
    T3_RULE_SYNC_[REDACTED-APP]_URL  MCP endpoint; empty skips [REDACTED-APP]
    T3_RULE_SYNC_TOKEN_FILE     bearer token file; a missing file skips [REDACTED-APP]
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import sys
import threading
import time
import urllib.request

# The server kills the command after 2 seconds; finish before that with what is ready.
DEADLINE_SEC = 1.5
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_DOCUMENT_BYTES = 512_000
SESSION_RULES = "home-manager/features/claude/t3-code-session.md"
PICK_MODEL = "pkgs/pick-model/pick-model.py"
[REDACTED-APP]_URL = "https://[REDACTED-APP].[REDACTED-DOMAIN]/mcp"
[REDACTED-APP]_DOCUMENTS = (
    "personal/AGENTS.md",
    "public/MEMORY.md",
    "personal/MEMORY-personal.md",
)
NUMBERED_LINE = re.compile(r"\d+: ?(.*)")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token must only reach the configured host."""

    def redirect_request(self, *_args):
        return None


def read_session_rules(repo: pathlib.Path) -> str:
    return (repo / SESSION_RULES).read_text(encoding="utf-8")


def read_routing_rules(repo: pathlib.Path) -> str:
    spec = importlib.util.spec_from_file_location("pick_model", repo / PICK_MODEL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render_prompt()


def parse_document(raw: str) -> str:
    """Return the document text of a complete `memory_read` result."""
    header, separator, body = raw.partition("\n\n")
    if not separator or "truncated: false" not in header.split("\n"):
        raise ValueError("incomplete document")
    lines = []
    for line in body.removesuffix("\n").split("\n"):
        match = NUMBERED_LINE.fullmatch(line)
        if match is None:
            raise ValueError("unexpected document format")
        lines.append(match[1])
    return "\n".join(lines)


def read_document(url: str, token: str, path: str) -> str:
    request = urllib.request.Request(
        url,
        data=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "memory_read",
                    "arguments": {"path": path, "max_bytes": MAX_DOCUMENT_BYTES},
                },
            }
        ).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "t3-rule-sync",
        },
    )
    opener = urllib.request.build_opener(NoRedirect)
    with opener.open(request, timeout=DEADLINE_SEC) as response:
        result = json.loads(response.read(MAX_RESPONSE_BYTES))["result"]
    if result.get("isError"):
        raise ValueError("memory_read failed")
    return parse_document(result["content"][0]["text"])


def collect(readers: dict, deadline_sec: float = DEADLINE_SEC) -> dict[str, str]:
    """Run every reader at once and return the ones that finish before the deadline."""
    found: dict[str, str] = {}

    def run(name, reader):
        # A failed source is simply absent; SystemExit from an imported tool counts as failure.
        with contextlib.suppress(BaseException):
            text = reader()
            if text.strip():
                found[name] = text

    threads = [
        threading.Thread(target=run, args=item, daemon=True) for item in readers.items()
    ]
    end = time.monotonic() + deadline_sec
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    snapshot = dict(found)
    return {name: snapshot[name] for name in readers if name in snapshot}


def build_readers(environ=os.environ) -> dict:
    repo = pathlib.Path(
        environ.get("T3_RULE_SYNC_REPO") or pathlib.Path(__file__).resolve().parents[2]
    )
    readers = {
        "t3-code-session.md": lambda: read_session_rules(repo),
        "pick-model prompt": lambda: read_routing_rules(repo),
    }
    url = environ.get("T3_RULE_SYNC_[REDACTED-APP]_URL", [REDACTED-APP]_URL)
    token_file = pathlib.Path(
        environ.get("T3_RULE_SYNC_TOKEN_FILE")
        or pathlib.Path.home() / ".config/[REDACTED-APP]/general-token"
    )
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        token = ""
    if url and token:
        for path in [REDACTED-APP]_DOCUMENTS:
            readers[f"[REDACTED-APP] {path}"] = lambda path=path: read_document(url, token, path)
    return readers


def main() -> int:
    # Imported tools must not write into the JSON.
    with contextlib.redirect_stdout(io.StringIO()):
        sources = collect(build_readers())
    print(json.dumps({"sources": sources}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    main()
    # Do not wait for a reader that is still blocked on the network.
    sys.stdout.flush()
    os._exit(0)
