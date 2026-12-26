#!/usr/bin/env python3
"""Unit tests for pkgs/t3-rule-sync/t3-rule-sync.py."""

from __future__ import annotations

import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "t3-rule-sync" / "t3-rule-sync.py"


def load_module():
    spec = importlib.util.spec_from_file_location("t3_rule_sync", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rule_sync = load_module()
DOCUMENTS = ("rules/a.md", "rules/b.md", "rules/c.md")


def document(text: str, truncated: str = "false") -> str:
    lines = "\n".join(f"{n}: {line}" for n, line in enumerate(text.split("\n"), 1))
    return f"path: x.md\netag: sha256:0\ntruncated: {truncated}\nprotected: true\n\n{lines}\n"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        path = body["params"]["arguments"]["path"]
        server.requests.append((path, self.headers["Authorization"]))
        if server.mode == "hang":
            server.release.wait(10)
            return
        if server.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{server.server_port}/other")
            self.end_headers()
            return
        if server.mode == "error" and path == DOCUMENTS[1]:
            result = {"isError": True, "content": [{"type": "text", "text": "denied"}]}
        else:
            result = {"content": [{"type": "text", "text": document(f"rule of {path}\n\n12: x")}]}
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.server.requests.append(("GET", self.headers["Authorization"]))
        self.send_error(404)

    def log_message(self, *_args):
        pass


class TestT3RuleSync(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = pathlib.Path(self.tmpdir.name)
        self.session_rules = self.root / "session-rules.md"
        self.session_rules.write_text("- session rule\n", encoding="utf-8")
        self.pick_model = self.root / "pick-model.py"
        self.pick_model.write_text( "print('noise')\ndef render_prompt():\n    return '- routing'\n")
        self.token = self.root / "token"
        self.token.write_text("secret-token\n", encoding="utf-8")
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.mode = "ok"
        self.server.requests = []
        self.server.release = threading.Event()
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)

    def env(self, **overrides: str) -> dict[str, str]:
        return {
            "PYTHONDONTWRITEBYTECODE": "1",
            "T3_RULE_SYNC_SESSION_RULES": str(self.session_rules),
            "T3_RULE_SYNC_PICK_MODEL": str(self.pick_model),
            "T3_RULE_SYNC_MEMORY_DOCUMENTS": ":".join(DOCUMENTS),
            "T3_RULE_SYNC_MEMORY_URL": f"http://127.0.0.1:{self.server.server_port}/mcp",
            "T3_RULE_SYNC_TOKEN_FILE": str(self.token),
            "no_proxy": "127.0.0.1",
            **overrides,
        }

    def read_sources(self, **overrides: str) -> dict[str, str]:
        """Collect in process with a deadline that a busy machine cannot miss."""
        env = self.env(**overrides)
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(rule_sync, "DEADLINE_SEC", 30),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            return rule_sync.collect(rule_sync.build_readers(env), 30)

    def run_tool(self) -> dict[str, str]:
        done = subprocess.run(
            [sys.executable, str(TOOL_PATH)],
            env={**os.environ, **self.env()},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout)["sources"]

    def test_reads_every_source(self) -> None:
        sources = self.read_sources()
        self.assertEqual(sources["session-rules.md"], "- session rule\n")
        self.assertEqual(sources["pick-model prompt"], "- routing")
        for path in DOCUMENTS:
            self.assertEqual(sources[f"memory {path}"], f"rule of {path}\n\n12: x")
        self.assertEqual({auth for _, auth in self.server.requests}, {"Bearer secret-token"})
        self.assertNotIn("secret-token", json.dumps(sources))

    def test_leaves_out_only_the_failed_source(self) -> None:
        self.server.mode = "error"
        self.pick_model.write_text("raise SystemExit(3)\n")
        sources = self.read_sources()
        self.assertEqual(
            list(sources),
            ["session-rules.md", f"memory {DOCUMENTS[0]}", f"memory {DOCUMENTS[2]}"],
        )

    def test_local_rules_survive_a_hung_or_missing_memory_server(self) -> None:
        local = ["session-rules.md", "pick-model prompt"]
        self.server.mode = "hang"
        started = time.monotonic()
        self.assertEqual(list(self.run_tool()), local)
        self.assertLess(time.monotonic() - started, 10)
        self.server.requests.clear()
        missing = str(self.root / "missing")
        self.assertEqual(list(self.read_sources(T3_RULE_SYNC_TOKEN_FILE=missing)), local)
        self.assertEqual(list(self.read_sources(T3_RULE_SYNC_MEMORY_URL="")), local)
        self.assertEqual(list(self.read_sources(T3_RULE_SYNC_MEMORY_DOCUMENTS="")), local)
        self.assertEqual(list(self.read_sources(T3_RULE_SYNC_MEMORY_URL="", T3_RULE_SYNC_SESSION_RULES="")), local[1:])
        self.assertEqual(self.server.requests, [])

    def test_does_not_follow_redirects_with_the_token(self) -> None:
        self.server.mode = "redirect"
        self.assertEqual(len(self.read_sources()), 2)
        self.assertNotIn("GET", [path for path, _ in self.server.requests])

    def test_collect_stops_at_the_deadline(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        started = time.monotonic()
        found = rule_sync.collect(
            {"slow": lambda: release.wait(10) and "x", "blank": lambda: " ", "ok": lambda: "y"}, 0.2
        )
        self.assertEqual(found, {"ok": "y"})
        self.assertLess(time.monotonic() - started, 5)

    def test_parse_document_rejects_partial_text(self) -> None:
        self.assertEqual(rule_sync.parse_document(document("a\n\n- b: c")), "a\n\n- b: c")
        for raw in [document("a", truncated="true"), "", "truncated: false\n\nno numbers"]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                rule_sync.parse_document(raw)


if __name__ == "__main__":
    unittest.main()
