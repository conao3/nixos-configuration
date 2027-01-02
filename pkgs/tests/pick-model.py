#!/usr/bin/env python3
"""Unit tests for pick-model.py."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import http.client
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "pick-model" / "pick-model.py"
SPEC = importlib.util.spec_from_file_location("pick_model", TOOL_PATH)
assert SPEC is not None and SPEC.loader is not None
pick_model = importlib.util.module_from_spec(SPEC)
sys.modules["pick_model"] = pick_model
SPEC.loader.exec_module(pick_model)

PROMPT_CONFIG = '''
advisor = "Advisor: run `cwire gemini send-message --text file:///dev/stdin`."
memory = "`example-memory`"
'''

SAMPLE_ROUTES = """# sample routes
[[route]]
id = "fable-codex"
class = "fable"
provider = "codex_agent001"
bb_provider = "codex"
launch = "delegate"
series = "astra"
status = "available"
until = ""
note = ""

[[route]]
id = "fable-claude"
class = "fable"
provider = "claude_conao3"
bb_provider = "claude-code"
launch = "agent"
series = "fable"
status = "available"
until = ""
note = ""

[[route]]
id = "opus-codex"
class = "opus"
provider = "codex_agent001"
bb_provider = "codex"
launch = "delegate"
series = "sol"
status = "available"
until = ""
note = ""

[[route]]
id = "opus-opencode-models"
class = "opus"
provider = "opencode_agent001"
launch = "delegate"
series = "sol"
status = "no-balance"
until = ""
note = "no balance"

[[route]]
id = "opus-claude"
class = "opus"
provider = "claude_conao3"
bb_provider = "claude-code"
launch = "agent"
series = "opus"
status = "available"
until = ""
note = ""

[[route]]
id = "haiku-devin"
class = "haiku"
provider = "acp_devin"
bb_provider = "acp-devin"
launch = "delegate"
model = "swe-2-1-medium"
status = "available"
until = ""
note = ""
"""


BB_ROUTES = [
    {
        "id": "opus-claude",
        "class": "opus",
        "provider": "claude_conao3",
        "bb_provider": "claude-code",
        "launch": "agent",
        "series": "opus",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "opus-codex",
        "class": "opus",
        "provider": "codex_agent001",
        "bb_provider": "codex",
        "launch": "delegate",
        "series": "astra",
        "fixed_effort": "medium",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "opus-antigravity",
        "class": "opus",
        "provider": "antigravity_agent001",
        "bb_provider": "acp-agy-agent001",
        "launch": "delegate",
        "model": "gemini-4-neon",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "sonnet-nexus",
        "class": "sonnet",
        "provider": "opencode_agent001",
        "bb_provider": "acp-opencode",
        "launch": "delegate",
        "model": "nexus-fireworks/auto",
        "fixed_effort": "high",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "sonnet-boundless",
        "class": "sonnet",
        "provider": "opencode_agent001",
        "bb_provider": "acp-opencode",
        "launch": "delegate",
        "model": "boundless/deepseek/deepseek-v4.1-flash-1214",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "sonnet-codex",
        "class": "sonnet",
        "provider": "codex_agent001",
        "bb_provider": "codex",
        "launch": "delegate",
        "series": "astra",
        "fixed_effort": "medium",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "sonnet-antigravity",
        "class": "sonnet",
        "provider": "antigravity_agent001",
        "bb_provider": "acp-agy-agent001",
        "launch": "delegate",
        "model": "gemini-4-hydrogen",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "haiku-boundless",
        "class": "haiku",
        "provider": "opencode_agent001",
        "bb_provider": "acp-opencode",
        "launch": "delegate",
        "model": "boundless/deepseek/deepseek-v4.1-flash-1214",
        "status": "available",
        "until": "",
        "note": "",
    },
    {
        "id": "haiku-antigravity",
        "class": "haiku",
        "provider": "antigravity_agent001",
        "bb_provider": "acp-agy-agent001",
        "launch": "delegate",
        "model": "gemini-4-hydrogen",
        "status": "available",
        "until": "",
        "note": "",
    },
]

BB_CATALOG = {
    "acp-opencode": [
        {
            "id": "nexus-fireworks/auto",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
        },
        {
            "id": "boundless/deepseek/deepseek-v4.1-flash-1214",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
        },
    ],
    "claude-code": [
        {
            "id": "claude-opus-5",
            "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
        },
        {
            "id": "claude-opus-5-6",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
        },
    ],
    "codex": [
        {
            "id": "gpt-6.1-astra",
            "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
        },
        {
            "id": "gpt-6.2-astra",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
        },
    ],
    "acp-agy-agent001": [
        {
            "id": "gemini-4-neon",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
        },
        {
            "id": "gemini-4-hydrogen",
            "supportedReasoningEfforts": [
                {"reasoningEffort": "low"},
                {"reasoningEffort": "medium"},
            ],
        },
    ],
}


def write_json(path: pathlib.Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class PickModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.routes_path = self.root / "pkgs" / "pick-model" / "model-routes.toml"
        self.routes_path.parent.mkdir(parents=True)
        self.routes_path.write_text(SAMPLE_ROUTES, encoding="utf-8")
        self.prompt_path = self.root / "prompt.toml"
        self.prompt_path.write_text(PROMPT_CONFIG, encoding="utf-8")
        self.last_path = self.root / "state" / "last.json"
        self.route_history_path = self.root / "state" / "route-history.jsonl"
        self.t3_dir = self.root / ".t3"
        self.home_dir = self.root / "home"
        self.home_dir.mkdir(parents=True, exist_ok=True)

        write_json(
            self.t3_dir / "userdata" / "settings.json",
            {
                "providerInstances": {
                    "codex_agent001": {"driver": "codex"},
                    "claude_conao3": {"driver": "claudeAgent"},
                    "claude_agent001": {"driver": "claudeAgent", "enabled": False},
                    "opencode_agent001": {"driver": "opencode", "enabled": True},
                }
            },
        )
        write_json(
            self.t3_dir / "caches" / "codex_agent001.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "gpt-6.1-sol",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "reasoningEffort",
                                    "type": "select",
                                    "options": [{"id": "low", "isDefault": True}, {"id": "high"}],
                                }
                            ]
                        },
                    },
                    {
                        "slug": "gpt-6.2-sol",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "reasoningEffort",
                                    "type": "select",
                                    "options": [
                                        {"id": "low", "isDefault": True},
                                        {"id": "medium"},
                                        {"id": "high"},
                                        {"id": "xhigh"},
                                    ],
                                }
                            ]
                        },
                    },
                ],
            },
        )
        write_json(
            self.t3_dir / "caches" / "claude_conao3.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "claude-opus-5",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "effort",
                                    "type": "select",
                                    "options": [{"id": "medium", "isDefault": True}, {"id": "high"}],
                                }
                            ]
                        },
                    },
                    {
                        "slug": "claude-opus-5-5",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "effort",
                                    "type": "select",
                                    "options": [
                                        {"id": "low"},
                                        {"id": "medium", "isDefault": True},
                                        {"id": "high"},
                                        {"id": "max"},
                                    ],
                                }
                            ]
                        },
                    },
                ],
            },
        )

        self.patchers = [
            mock.patch.object(pick_model, "ROUTES", self.routes_path),
            mock.patch.object(pick_model, "PROMPT_CONFIG", self.prompt_path),
            mock.patch.object(pick_model, "LAST", self.last_path),
            mock.patch.object(pick_model, "ROUTE_HISTORY", self.route_history_path),
        ]
        for patcher in self.patchers:
            patcher.start()
        self.addCleanup(self._stop_patchers)
        self.addCleanup(self.tmp.cleanup)

    def test_validate_routes(self):
        routes = pick_model.load()
        self.assertEqual(pick_model.validate_routes(routes), (routes, []))
        route = dict(routes[0], model="", fixed_effort="", bb_provider="")
        del route["until"], route["note"]
        normalized, errors = pick_model.validate_routes([route])
        self.assertFalse(errors)
        self.assertEqual(normalized, [{k: v for k, v in routes[0].items() if k != "bb_provider"}])
        for candidate in (None, [], {}, [None], [route, route]):
            with self.subTest(candidate=candidate):
                self.assertTrue(pick_model.validate_routes(candidate)[1])
        for changes in (
            {"class": " "}, {"id": ""}, {"provider": 1}, {"launch": "shell"},
            {"status": "bad"}, {"status": "limited"}, {"until": "tomorrow"},
            {"series": ""}, {"series": None}, {"model": "also"}, {"extra": "bad"},
            {"note": 1}, {"fixed_effort": []}, {"bb_provider": False}, {"until": None},
        ):
            with self.subTest(changes=changes):
                self.assertTrue(pick_model.validate_routes([{**route, **changes}])[1])
        self.assertFalse(pick_model.validate_routes([
            dict(route, status="limited", until="2030-01-01T12:00:00Z")
        ])[1])

    def test_ui_punctuation(self):
        html = TOOL_PATH.with_name("ui.html").read_text()
        for char in "\u00b7\u30fb\u2014":
            self.assertNotIn(char, html)

    def start_server(self, **kwargs):
        self.init_git()
        server = pick_model.RoutesServer(("127.0.0.1", 0), t3_dir=self.t3_dir, **kwargs)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.address = server.server_address

    def request(self, path, data=None, status=200, headers=None):
        conn = http.client.HTTPConnection(*self.address, timeout=5)
        try:
            body = json.dumps(data) if isinstance(data, dict) else data
            conn.request("GET" if data is None else "POST", path, body, headers or {})
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:300])
            if path in ("/", "/index.html"):
                self.assertEqual(response.getheader("Content-Type"), "text/html; charset=utf-8")
                self.assertEqual(response.getheader("Cache-Control"), "no-cache")
                return raw.decode()
            return json.loads(raw)
        finally:
            conn.close()

    def test_http_routes_and_preview(self):
        self.start_server()
        for path in ("/", "/index.html"):
            self.assertEqual(self.request(path), TOOL_PATH.with_name("ui.html").read_text())
        state = self.request("/api/routes")
        self.assertEqual(state["routes"], pick_model.load())
        self.assertEqual(state["toml"], SAMPLE_ROUTES)
        self.assertEqual(state["sha256"], hashlib.sha256(SAMPLE_ROUTES.encode()).hexdigest())
        self.assertEqual([c["id"] for c in state["classes"]], ["fable", "opus", "haiku"])
        opus = state["resolved"]["opus"]
        self.assertEqual(opus["route"], "opus-codex")
        self.assertEqual(opus["resolvedModel"], "gpt-6.2-sol")
        self.assertFalse(opus["routes"]["opus-opencode-models"]["usable"])
        self.assertEqual(state["options"]["statuses"], list(pick_model.STATUSES))
        routes = state["routes"]
        routes[0].update(note="日本語", launch="api", **{"class": "decision"})
        preview = self.request("/api/preview", {"routes": routes})
        self.assertEqual(preview["resolved"]["decision"]["route"], routes[0]["id"])
        self.assertTrue(preview["changed"])
        self.assertEqual(preview["toml"], pick_model.render_routes(routes))
        self.assertIn('+note = "日本語"', preview["diff"])
        self.assertIn('-note = ""', preview["diff"])
        self.assertEqual(self.routes_path.read_text(), SAMPLE_ROUTES)

    def test_http_save_and_commit(self):
        self.start_server()
        state = self.request("/api/routes")
        routes = state["routes"]
        routes[0], routes[1] = routes[1], routes[0]
        data = {"routes": routes, "expectedSha256": state["sha256"], "mode": "save_only"}
        saved = self.request("/api/routes", data)
        self.assertTrue(saved["saved"])
        self.assertFalse(saved["commit"]["committed"])
        self.assertEqual(pick_model.load(), routes)
        self.assertFalse(self.request("/api/preview", data)["changed"])
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")
        routes[0]["note"] = "edited"
        conflict = self.request("/api/routes", data, 409)
        self.assertEqual(conflict["currentSha256"], saved["sha256"])
        self.assertEqual(pick_model.load(), saved["routes"])
        data.update(expectedSha256=saved["sha256"], mode="commit_local", commitMessage="pick-model: test edit")
        result = self.request("/api/routes", data)
        self.assertTrue(result["commit"]["committed"])
        self.assertEqual(result["routes"], routes)
        self.assert_route_commit(data["commitMessage"])

    def test_http_no_sync_and_commit_error(self):
        self.start_server(no_sync=True)
        state = self.request("/api/routes")
        with mock.patch.object(pick_model, "sync_repo") as sync:
            result = self.request("/api/routes", {"routes": state["routes"], "expectedSha256": state["sha256"]})
            self.assertEqual(result["mode"], "commit_local")
            sync.assert_not_called()
        self.assert_route_commit("pick-model: update routes via web UI")
        hooks = self.root / "no-hooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        result["routes"][0]["note"] = "changed"
        failed = self.request("/api/routes", {"routes": result["routes"], "expectedSha256": result["sha256"]})
        self.assertTrue(failed["commit"]["error"])
        self.assertFalse(failed["commit"]["committed"])
        self.assertEqual(self.request("/api/routes")["routes"], result["routes"])

    def test_http_request_guards(self):
        self.start_server()
        data = {"routes": [], "expectedSha256": self.request("/api/routes")["sha256"]}
        for path in ("/api/preview", "/api/routes"):
            for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://other.invalid"}):
                self.request(path, data, 403, headers)
            self.request(path, "{", 400)
            self.request(path, "[]", 400)
            self.request(path, "{}", 413, {"Content-Length": str(1024**2 + 1)})
            error = self.request(path, data, 400, {"Origin": "http://%s:%s" % self.address})
            self.assertTrue(error["errors"])
        self.assertEqual(self.routes_path.read_text(), SAMPLE_ROUTES)

    def _stop_patchers(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()

    def run_command(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["pick-model", *args]), redirect_stdout(stdout), redirect_stderr(stderr):
            pick_model.main()
        return stdout.getvalue(), stderr.getvalue()

    def prefer(self, target, *args):
        stdout, _ = self.run_command("prefer", target, "--t3-dir", str(self.t3_dir), *args)
        return json.loads(stdout)

    def route_ids(self, cls):
        return [r["id"] for r in pick_model.load() if r["class"] == cls]

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    def init_git(self):
        self.git("init", "--quiet", "--template=")
        self.git("config", "user.name", "Pick Model Test")
        self.git("config", "user.email", "pick-model@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", str(self.root / "no-hooks"))
        self.git("add", "--", str(self.routes_path))
        self.git("commit", "-qm", "Initial routes")
        (self.root / "unrelated.txt").write_text("staged separately\n", encoding="utf-8")
        self.git("add", "--", "unrelated.txt")

    def assert_route_commit(self, message):
        self.assertEqual(self.git("log", "-1", "--format=%s"), message)
        self.assertEqual(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"), "pkgs/pick-model/model-routes.toml")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "unrelated.txt")

    def install_gemini_routes(self):
        routes = pick_model.load()
        routes.extend([
            {
                "id": "write-gemini",
                "class": "write",
                "provider": "cwire_gemini",
                "launch": "delegate",
                "model": "neon",
                "status": "available",
                "until": "",
                "note": "Gemini app",
            },
            {
                "id": "proofread-gemini",
                "class": "proofread",
                "provider": "cwire_gemini",
                "launch": "delegate",
                "model": "neon",
                "status": "available",
                "until": "",
                "note": "Gemini app",
            },
        ])
        pick_model.save(routes)

    def install_bb_routes(self, ids=None, extra=()):
        routes = [dict(r) for r in BB_ROUTES if ids is None or r["id"] in ids]
        routes.extend(dict(r) for r in extra)
        pick_model.save(routes)
        return self.write_bb_catalog()

    def write_bb_catalog(self, catalog=None):
        path = self.root / "bb-models.json"
        write_json(path, BB_CATALOG if catalog is None else catalog)
        return path

    def test_dots_uses_pinned_settings_outside_t3(self) -> None:
        route = {
            "id": "dots-primary", "class": "dots", "provider": "dots", "launch": "dots",
            "model": "test-model", "fixed_effort": "max", "status": "available",
        }
        pick_model.save([*pick_model.load(), route])
        result, _ = self.run_command("pick", "dots")
        self.assertEqual(json.loads(result), {
            "route": "dots-primary", "launch": "dots", "model": "test-model", "reasoning_effort": "max",
        })
        self.assertFalse(self.last_path.exists())
        self.assertEqual(pick_model.resolve_t3_routes("dots", t3_dir=self.t3_dir)[0], [])
        with self.assertRaisesRegex(SystemExit, "no usable route"):
            self.run_command("board", "dots", "--harness", "t3")

    def test_resolve_is_deterministic_and_ignores_last_json(self) -> None:
        write_json(self.last_path, {"opus:sol": "opus-codex", "opus:opus": "opus-claude"})
        for _ in range(3):
            payload, ok = pick_model.build_resolve_payload(
                "opus",
                effort="high",
                t3_dir=self.t3_dir,
                include_all=True,
            )
            self.assertTrue(ok)
            self.assertEqual(payload["route"], "opus-codex")
            self.assertEqual(
                payload["target"],
                {
                    "providerInstanceId": "codex_agent001",
                    "model": "gpt-6.2-sol",
                    "options": {"reasoningEffort": "high"},
                },
            )
            self.assertEqual(
                payload["fallbacks"],
                [
                    {
                        "route": "opus-claude",
                        "target": {
                            "providerInstanceId": "claude_conao3",
                            "model": "claude-opus-5-5",
                            "options": {"effort": "high"},
                        },
                    }
                ],
            )
            skipped = [e for e in payload["evaluated"] if not e["usable"]]
            self.assertEqual(len(skipped), 1)
            self.assertEqual(skipped[0]["route"], "opus-opencode-models")
            self.assertEqual(skipped[0]["reason"], "status=no-balance")

    def test_resolve_applies_fixed_effort_only_to_the_configured_route(self) -> None:
        routes = pick_model.load()
        codex = next(route for route in routes if route["id"] == "opus-codex")
        codex["fixed_effort"] = "medium"
        pick_model.save(routes)

        stdout, _ = self.run_command("resolve", "opus", "--effort", "high", "--t3-dir", str(self.t3_dir))
        payload = json.loads(stdout)

        self.assertEqual(payload["route"], "opus-codex")
        self.assertEqual(payload["target"]["options"], {"reasoningEffort": "medium"})
        self.assertEqual(payload["fallbacks"][0]["route"], "opus-claude")
        self.assertEqual(payload["fallbacks"][0]["target"]["options"], {"effort": "high"})

    def test_board_uses_fixed_effort_for_t3_and_bb(self) -> None:
        routes = pick_model.load()
        codex = next(route for route in routes if route["id"] == "opus-codex")
        codex["fixed_effort"] = "low"
        pick_model.save(routes)
        for harness in ("t3", "bb"):
            with self.subTest(harness=harness), mock.patch.object(
                pick_model, f"board_{harness}", return_value=("model", ["low", "high"])
            ):
                stdout, _ = self.run_command("board", "opus", "--harness", harness, "--bb", "bb", "--effort", "high")
                result = json.loads(stdout)
                self.assertEqual(result["effort"], "low")
                if harness == "t3":
                    self.assertEqual(result["option"], "reasoningEffort=low")

    def test_save_round_trip_preserves_optional_fixed_effort(self) -> None:
        routes = pick_model.load()
        codex = next(route for route in routes if route["id"] == "opus-codex")
        codex["fixed_effort"] = "medium"

        pick_model.save(routes)

        self.assertEqual(pick_model.load(), routes)

    def test_resolve_skips_disabled_and_limited_and_uses_codex_fallback(self) -> None:
        # Mark codex limited in the future -> falls back to claude
        pick_model.cmd_mark(
            argparse.Namespace(
                id="opus-codex",
                status="limited",
                until="2099-01-01T00:00:00Z",
                note="rate limit",
                no_sync=False,
            )
        )
        payload, ok = pick_model.build_resolve_payload("opus", effort="high", t3_dir=self.t3_dir)
        self.assertTrue(ok)
        self.assertEqual(payload["route"], "opus-claude")

        # Mark available again, disable in settings.json -> skipped
        pick_model.cmd_mark(argparse.Namespace(id="opus-codex", status="available", until="", note="", no_sync=False))
        write_json(
            self.t3_dir / "userdata" / "settings.json",
            {"providerInstances": {"codex_agent001": {"enabled": False}}},
        )
        payload, ok = pick_model.build_resolve_payload("opus", effort="high", t3_dir=self.t3_dir, include_all=True)
        self.assertTrue(ok)
        self.assertEqual(payload["route"], "opus-claude")
        self.assertEqual(payload["evaluated"][0]["reason"], "disabled in T3 settings")

        # Re-enable in settings.json, remove T3 cache, and verify fallback to codex models_cache.json
        write_json(
            self.t3_dir / "userdata" / "settings.json",
            {"providerInstances": {"codex_agent001": {"enabled": True}}},
        )
        (self.t3_dir / "caches" / "codex_agent001.json").unlink()
        write_json(
            self.home_dir / ".agents" / ".codex.agent001" / "models_cache.json",
            {
                "models": [
                    {
                        "slug": "gpt-6.3-sol",
                        "supported_reasoning_levels": [{"effort": "medium"}, {"effort": "high"}],
                    }
                ]
            },
        )
        usable_entries, _ = pick_model.resolve_t3_routes(
            "opus",
            effort="high",
            t3_dir=self.t3_dir,
            home_dir=self.home_dir,
        )
        self.assertEqual(usable_entries[0]["route"], "opus-codex")
        self.assertEqual(
            usable_entries[0]["target"],
            {
                "providerInstanceId": "codex_agent001",
                "model": "gpt-6.3-sol",
                "options": {"reasoningEffort": "high"},
            },
        )

    def test_prefer_round_trip_preserves_other_classes(self) -> None:
        before_fable = self.route_ids("fable")
        before_haiku = self.route_ids("haiku")

        after_claude = self.prefer("claude", "--class", "opus")
        self.assertEqual(after_claude["route"], "opus-claude")
        self.assertEqual(after_claude["updatedClasses"], ["opus"])
        self.assertEqual(
            self.route_ids("opus"),
            ["opus-claude", "opus-codex", "opus-opencode-models"],
        )
        self.assertEqual(self.route_ids("fable"), before_fable)
        self.assertEqual(self.route_ids("haiku"), before_haiku)

        after_codex = self.prefer("codex", "--class", "opus")
        self.assertEqual(after_codex["route"], "opus-codex")
        self.assertEqual(
            self.route_ids("opus"),
            ["opus-codex", "opus-claude", "opus-opencode-models"],
        )

    def test_prefer_defaults_and_all(self) -> None:
        routes = pick_model.load()
        codex = next(r for r in routes if r["id"] == "opus-codex")
        claude = next(r for r in routes if r["id"] == "opus-claude")
        routes.extend([
            dict(codex, id="sonnet-codex", **{"class": "sonnet"}),
            dict(claude, id="sonnet-claude", **{"class": "sonnet"}),
            dict(codex, id="haiku-codex", **{"class": "haiku"}),
            dict(claude, id="haiku-claude", **{"class": "haiku"}),
        ])
        pick_model.save(routes)
        before_haiku = self.route_ids("haiku")

        default = self.prefer("claude")
        self.assertEqual(default["updatedClasses"], ["fable", "opus", "sonnet"])
        for cls in default["updatedClasses"]:
            self.assertEqual(self.route_ids(cls)[0], f"{cls}-claude")
        self.assertEqual(self.route_ids("haiku"), before_haiku)

        all_classes = self.prefer("codex", "--class", "all")
        self.assertCountEqual(all_classes["updatedClasses"], ["fable", "opus", "sonnet", "haiku"])
        for cls in all_classes["updatedClasses"]:
            self.assertEqual(self.route_ids(cls)[0], f"{cls}-codex")

    def test_board_follows_table_order_and_claude_web_filters_routes(self) -> None:
        routes = pick_model.load()
        codex = next(r for r in routes if r["id"] == "opus-codex")
        routes.append(dict(codex, id="opus-codex-backup", provider="codex_agent002"))
        pick_model.save(routes)
        for name in ("agent001", "agent002"):
            write_json(
                self.home_dir / ".agents" / f".codex.{name}" / "models_cache.json",
                {"models": [{"slug": "gpt-6.2-sol", "supported_reasoning_levels": [{"effort": "high"}]}]},
            )
        write_json(self.last_path, {"opus:sol": "opus-codex"})
        with mock.patch.object(pathlib.Path, "home", return_value=self.home_dir):
            stdout, _ = self.run_command("board", "opus", "--harness", "t3", "--effort", "high")
            self.assertEqual(json.loads(stdout)["route"], "opus-codex")
            stdout, _ = self.run_command("board", "opus", "--harness", "claudecodeweb")
            self.assertEqual(json.loads(stdout), {"route": "opus-claude", "provider": "claude", "model": "opus"})
            stdout, _ = self.run_command("board", "opus", "--harness", "codexcloud")
            self.assertEqual(json.loads(stdout), {"route": "opus-codex", "provider": "codex_agent001", "model": "gpt-6.2-sol"})

            self.prefer("claude", "--class", "opus")
            stdout, _ = self.run_command("board", "opus", "--harness", "t3", "--effort", "high")
            self.assertEqual(json.loads(stdout)["route"], "opus-claude")

    def test_board_t3_supports_antigravity_thought_level(self) -> None:
        routes = pick_model.load()
        routes.insert(
            0,
            {
                "id": "opus-antigravity",
                "class": "opus",
                "provider": "antigravity_agent001",
                "launch": "delegate",
                "model": "gemini-4-neon",
                "status": "available",
                "until": "",
                "note": "",
            },
        )
        pick_model.save(routes)
        with mock.patch.object(pathlib.Path, "home", return_value=self.home_dir):
            stdout, _ = self.run_command("board", "opus", "--harness", "t3", "--effort", "medium")
            self.assertEqual(
                json.loads(stdout),
                {
                    "route": "opus-antigravity",
                    "provider": "antigravity_agent001",
                    "model": "gemini-4-neon",
                    "effort": "medium",
                    "option": "thought_level=medium",
                },
            )

    def test_opencode_variant_fixed_effort_across_resolve_pick_and_board(self) -> None:
        write_json(
            self.t3_dir / "caches" / "opencode_agent001.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "nexus-fireworks/auto",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "variant",
                                    "label": "Reasoning",
                                    "type": "select",
                                    "options": [
                                        {"id": "t3:default"},
                                        {"id": "low"},
                                        {"id": "medium"},
                                        {"id": "high"},
                                    ],
                                }
                            ]
                        },
                    }
                ],
            },
        )
        routes = pick_model.load()
        routes.append(
            {
                "id": "sonnet-nexus",
                "class": "sonnet",
                "provider": "opencode_agent001",
                "launch": "delegate",
                "model": "nexus-fireworks/auto",
                "fixed_effort": "high",
                "status": "available",
                "until": "",
                "note": "",
            }
        )
        pick_model.save(routes)

        stdout, _ = self.run_command("resolve", "sonnet", "--effort", "medium", "--t3-dir", str(self.t3_dir))
        resolved = json.loads(stdout)
        self.assertEqual(resolved["route"], "sonnet-nexus")
        self.assertEqual(
            resolved["target"],
            {
                "providerInstanceId": "opencode_agent001",
                "model": "nexus-fireworks/auto",
                "options": {"variant": "high"},
            },
        )

        stdout, _ = self.run_command("pick", "sonnet")
        picked = json.loads(stdout)
        self.assertEqual(picked["route"], "sonnet-nexus")
        self.assertEqual(
            picked["target"],
            {
                "providerInstanceId": "opencode_agent001",
                "model": "nexus-fireworks/auto",
                "options": {"variant": "high"},
            },
        )

        with mock.patch.object(pathlib.Path, "home", return_value=self.home_dir):
            stdout, _ = self.run_command("board", "sonnet", "--harness", "t3", "--effort", "medium")
            self.assertEqual(
                json.loads(stdout),
                {
                    "route": "sonnet-nexus",
                    "provider": "opencode_agent001",
                    "model": "nexus-fireworks/auto",
                    "effort": "high",
                    "option": "variant=high",
                },
            )

    def test_prefer_and_mark_commit_only_the_route_table(self) -> None:
        self.init_git()
        with mock.patch.object(pick_model.shutil, "which") as which, mock.patch.object(pick_model, "sync_repo") as sync:
            payload = self.prefer("claude", "--class", "opus", "--no-sync")
            self.assertEqual(payload["route"], "opus-claude")
            self.assert_route_commit("pick-model: prefer claude (opus)")

            stdout, _ = self.run_command("mark", "opus-codex", "no-balance", "--no-sync")
            self.assertEqual(stdout, "")
            self.assert_route_commit("pick-model: mark opus-codex no-balance")
            self.assertEqual(self.git("rev-list", "--count", "HEAD"), "3")

            self.run_command("mark", "opus-codex", "no-balance", "--no-sync")
            self.assertEqual(self.git("rev-list", "--count", "HEAD"), "3")
            which.assert_not_called()
            sync.assert_not_called()

    def test_mark_provider_updates_all_routes_in_one_commit_and_resets(self) -> None:
        self.install_gemini_routes()
        self.init_git()
        stdout, _ = self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2099-01-01T00:00:00Z",
            "--note",
            "Gemini app quota",
            "--no-sync",
        )
        self.assertEqual(stdout, "")
        self.assert_route_commit("pick-model: mark provider cwire_gemini limited")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "2")
        routes = {r["id"]: r for r in pick_model.load()}
        for route_id in ("write-gemini", "proofread-gemini"):
            self.assertEqual(routes[route_id]["status"], "limited")
            self.assertEqual(routes[route_id]["until"], "2099-01-01T00:00:00Z")
            self.assertEqual(routes[route_id]["note"], "Gemini app quota")
        self.assertEqual(routes["opus-codex"]["status"], "available")

        # Equivalent UTC offset and option ordering is a no-op.
        self.run_command(
            "mark",
            "limited",
            "--provider",
            "cwire_gemini",
            "--until",
            "2099-01-01T09:00:00+09:00",
            "--note",
            "Gemini app quota",
            "--no-sync",
        )
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "2")

        self.run_command("mark", "--provider", "cwire_gemini", "available", "--no-sync")
        self.assert_route_commit("pick-model: mark provider cwire_gemini available")
        routes = {r["id"]: r for r in pick_model.load()}
        for route_id in ("write-gemini", "proofread-gemini"):
            self.assertEqual(routes[route_id]["status"], "available")
            self.assertEqual(routes[route_id]["until"], "")
            self.assertEqual(routes[route_id]["note"], "")
        count = self.git("rev-list", "--count", "HEAD")
        self.assertEqual(count, "3")
        self.run_command("mark", "--provider", "cwire_gemini", "available", "--no-sync")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), count)

    def test_mark_single_route_idempotent_across_utc_offsets(self) -> None:
        self.init_git()
        self.run_command(
            "mark",
            "opus-codex",
            "limited",
            "--until",
            "2099-01-01T00:00:00Z",
            "--note",
            "quota",
            "--no-sync",
        )
        self.assert_route_commit("pick-model: mark opus-codex limited")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "2")
        self.run_command(
            "mark",
            "opus-codex",
            "limited",
            "--until",
            "2099-01-01T09:00:00+09:00",
            "--note",
            "quota",
            "--no-sync",
        )
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "2")
        route = next(r for r in pick_model.load() if r["id"] == "opus-codex")
        self.assertEqual(route["until"], "2099-01-01T00:00:00Z")

    def test_mark_rejects_unknown_provider_and_invalid_arguments(self) -> None:
        self.init_git()
        before = self.routes_path.read_text(encoding="utf-8")
        cases = (
            (("mark", "--provider", "unknown", "limited", "--until", "2099-01-01T00:00:00Z", "--no-sync"), "no routes for provider"),
            (("mark", "--provider", "cwire_gemini"), "mark --provider needs a status"),
            (("mark", "opus-codex"), "mark needs <id> <status>"),
            (("mark", "--provider", "cwire_gemini", "bogus"), "invalid status"),
            (("mark", "opus-codex", "limited"), "limited needs --until"),
            (("mark", "opus-codex", "limited", "--until", "tomorrow"), "invalid --until timestamp"),
        )
        for args, message in cases:
            with self.subTest(args=args), self.assertRaises(SystemExit) as caught:
                self.run_command(*args)
            self.assertNotEqual(caught.exception.code, 0)
            self.assertIn(message, str(caught.exception))
        self.assertEqual(self.routes_path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")

    def test_render_prompt_reflects_gemini_quota_limit(self) -> None:
        now = datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.timezone.utc)

        def gemini_routes(write_until="", write_status="available", proofread_until="", proofread_status="available"):
            return [
                {
                    "id": "write-gemini",
                    "class": "write",
                    "provider": "cwire_gemini",
                    "launch": "delegate",
                    "model": "neon",
                    "status": write_status,
                    "until": write_until,
                    "note": "Gemini app",
                },
                {
                    "id": "proofread-gemini",
                    "class": "proofread",
                    "provider": "cwire_gemini",
                    "launch": "delegate",
                    "model": "neon",
                    "status": proofread_status,
                    "until": proofread_until,
                    "note": "Gemini app",
                },
            ]

        available = pick_model.render_prompt(routes=gemini_routes(), now=now)
        self.assertIn(
            "cwire gemini send-message --text file:///dev/stdin",
            available,
        )
        self.assertNotIn("Currently unavailable", available)

        limited = pick_model.render_prompt(
            routes=gemini_routes(
                write_until="2099-01-02T00:00:00Z",
                write_status="limited",
                proofread_until="2099-01-01T00:00:00Z",
                proofread_status="limited",
            ),
            now=now,
        )
        self.assertIn(
            "Currently unavailable: Gemini app quota is limited until 2099-01-01T00:00:00Z; skip cwire gemini until reset.",
            limited,
        )
        self.assertNotIn("2099-01-02", limited)
        self.assertLess(len(limited.encode("utf-8")), 3800)

        recovered = pick_model.render_prompt(
            routes=gemini_routes(
                write_until="2000-01-01T00:00:00Z",
                write_status="limited",
                proofread_until="2000-01-01T00:00:00Z",
                proofread_status="limited",
            ),
            now=now,
        )
        self.assertIn(
            "cwire gemini send-message --text file:///dev/stdin",
            recovered,
        )
        self.assertNotIn("Currently unavailable", recovered)

        partial = pick_model.render_prompt(
            routes=gemini_routes(
                proofread_until="2099-01-01T00:00:00Z",
                proofread_status="limited",
            ),
            now=now,
        )
        self.assertNotIn("Currently unavailable", partial)

    def test_gemini_limited_hides_from_resolve_pick_list_and_recovers(self) -> None:
        self.install_gemini_routes()
        self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2099-01-01T00:00:00Z",
            "--note",
            "Gemini app quota",
            "--no-sync",
        )
        stdout, _ = self.run_command("list")
        write_line = next(line for line in stdout.splitlines() if "write-gemini" in line)
        self.assertIn("cwire_gemini", write_line)
        self.assertIn("limited until 2099-01-01T00:00:00Z", write_line)
        proofread_line = next(line for line in stdout.splitlines() if "proofread-gemini" in line)
        self.assertIn("limited until 2099-01-01T00:00:00Z", proofread_line)

        payload, ok = pick_model.build_resolve_payload("write", t3_dir=self.t3_dir, include_all=True)
        self.assertFalse(ok)
        self.assertIsNone(payload["route"])
        self.assertEqual(payload["evaluated"][0]["reason"], "status=limited until 2099-01-01T00:00:00Z")
        with self.assertRaisesRegex(SystemExit, "no usable T3 route of the class 'write'"):
            self.run_command("resolve", "write", "--t3-dir", str(self.t3_dir))
        with self.assertRaisesRegex(SystemExit, "no usable route of the class 'write'"):
            self.run_command("pick", "write")
        with self.assertRaisesRegex(SystemExit, "no usable T3 route of the class 'write'"):
            self.run_command(
                "route",
                "Write docs",
                "--default-class",
                "write",
                "--t3-dir",
                str(self.t3_dir),
                "--no-history",
            )

        self.run_command("mark", "--provider", "cwire_gemini", "available", "--no-sync")
        stdout, _ = self.run_command("resolve", "write", "--t3-dir", str(self.t3_dir))
        self.assertEqual(json.loads(stdout)["route"], "write-gemini")
        stdout, _ = self.run_command("pick", "write")
        self.assertEqual(json.loads(stdout)["route"], "write-gemini")
        stdout, _ = self.run_command(
            "route",
            "Write docs",
            "--default-class",
            "write",
            "--t3-dir",
            str(self.t3_dir),
            "--no-history",
        )
        self.assertEqual(json.loads(stdout)["route"], "write-gemini")

        # A limited route whose until has passed is usable automatically.
        self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2000-01-01T00:00:00Z",
            "--note",
            "expired quota",
            "--no-sync",
        )
        stdout, _ = self.run_command("resolve", "write", "--t3-dir", str(self.t3_dir))
        self.assertEqual(json.loads(stdout)["route"], "write-gemini")
        stdout, _ = self.run_command("pick", "write")
        self.assertEqual(json.loads(stdout)["route"], "write-gemini")
        stdout, _ = self.run_command("list")
        write_line = next(line for line in stdout.splitlines() if "write-gemini" in line)
        self.assertIn("available", write_line)
        self.assertNotIn("2000-01-01", write_line)

    def test_prune_clears_expired_limits_and_is_idempotent(self) -> None:
        self.install_gemini_routes()
        self.init_git()
        self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2000-01-01T00:00:00Z",
            "--note",
            "expired quota",
            "--no-sync",
        )
        self.run_command(
            "mark",
            "opus-codex",
            "limited",
            "--until",
            "2099-01-01T00:00:00Z",
            "--note",
            "active quota",
            "--no-sync",
        )
        # Marking opus-codex already pruned unrelated expired routes (cwire_gemini).
        routes = {r["id"]: r for r in pick_model.load()}
        self.assertEqual(routes["write-gemini"]["status"], "available")
        self.assertEqual(routes["write-gemini"]["until"], "")
        self.assertEqual(routes["proofread-gemini"]["status"], "available")
        self.assertEqual(routes["opus-codex"]["status"], "limited")

        # Re-add an expired limit directly and verify `prune` clears only expired limits.
        self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2000-01-01T00:00:00Z",
            "--note",
            "expired quota",
            "--no-sync",
        )
        before_count = int(self.git("rev-list", "--count", "HEAD"))
        stdout, _ = self.run_command("prune", "--no-sync")
        self.assertEqual(json.loads(stdout), {"cleared": ["write-gemini", "proofread-gemini"]})
        self.assert_route_commit("pick-model: clear expired limits (write-gemini,proofread-gemini)")
        self.assertEqual(int(self.git("rev-list", "--count", "HEAD")), before_count + 1)

        routes = {r["id"]: r for r in pick_model.load()}
        for route_id in ("write-gemini", "proofread-gemini"):
            self.assertEqual(routes[route_id]["status"], "available")
            self.assertEqual(routes[route_id]["until"], "")
            self.assertEqual(routes[route_id]["note"], "")
        self.assertEqual(routes["opus-codex"]["status"], "limited")
        self.assertEqual(routes["opus-codex"]["until"], "2099-01-01T00:00:00Z")

        # Running prune again makes no commit.
        stdout, _ = self.run_command("prune", "--no-sync")
        self.assertEqual(json.loads(stdout), {"cleared": []})
        self.assertEqual(int(self.git("rev-list", "--count", "HEAD")), before_count + 1)

    def test_prefer_clears_expired_limits(self) -> None:
        self.install_gemini_routes()
        self.init_git()
        self.run_command(
            "mark",
            "--provider",
            "cwire_gemini",
            "limited",
            "--until",
            "2000-01-01T00:00:00Z",
            "--note",
            "expired quota",
            "--no-sync",
        )
        self.prefer("claude", "--class", "opus", "--no-sync")
        routes = {r["id"]: r for r in pick_model.load()}
        self.assertEqual(routes["write-gemini"]["status"], "available")
        self.assertEqual(routes["proofread-gemini"]["status"], "available")

    def test_resolve_maps_cwire_gemini_thinking_option(self) -> None:
        # The cwire ACP bridge exposes ACP config options "mode" and "thinking"; T3 mirrors
        # the thought_level option as a reasoning optionDescriptor, which
        # pick-model must map to delegate options without code changes.
        write_json(
            self.t3_dir / "caches" / "cwire_gemini.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "neon",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "mode",
                                    "label": "Mode",
                                    "type": "select",
                                    "options": [
                                        {"id": "chat"},
                                        {"id": "task", "isDefault": True},
                                    ],
                                },
                                {
                                    "id": "thinking",
                                    "label": "Thinking Level",
                                    "type": "select",
                                    "role": "reasoning",
                                    "options": [
                                        {"id": "low"},
                                        {"id": "medium"},
                                        {"id": "high", "isDefault": True},
                                    ],
                                },
                            ]
                        },
                    }
                ],
            },
        )
        self.install_gemini_routes()
        stdout, _ = self.run_command(
            "resolve", "write", "--effort", "high", "--t3-dir", str(self.t3_dir)
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["route"], "write-gemini")
        self.assertEqual(
            payload["target"],
            {
                "providerInstanceId": "cwire_gemini",
                "model": "neon",
                "options": {"thinking": "high"},
            },
        )
        stdout, _ = self.run_command("resolve", "write", "--t3-dir", str(self.t3_dir))
        self.assertEqual(
            json.loads(stdout)["target"]["options"], {"thinking": "medium"}
        )

    def test_sync_uses_local_and_peer_and_keeps_json_on_stdout(self) -> None:
        self.init_git()
        local = ["/test/bin/ghq-sync", f"--repo={self.root}"]
        peer = [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "conao-nixos-helios",
            "ghq-sync", f'--repo="$HOME"/{self.root.name}',
        ]
        run_git = subprocess.run
        sync_commands = []

        def run(command, **kwargs):
            if command[0] == "git":
                return run_git(command, **kwargs)
            sync_commands.append(command)
            if command == local:
                return subprocess.CompletedProcess(command, 0, stdout="PUSHED (1 commits)\n")
            return subprocess.CompletedProcess(command, 255, stdout="peer offline\n")

        with (
            mock.patch.object(pick_model.shutil, "which", return_value=local[0]),
            mock.patch.object(pick_model.socket, "gethostname", return_value="conao-nixos-eos"),
            mock.patch.object(pick_model.pathlib.Path, "home", return_value=self.root.parent),
            mock.patch.object(pick_model.subprocess, "run", side_effect=run),
        ):
            stdout, stderr = self.run_command("prefer", "claude", "--t3-dir", str(self.t3_dir), "--class", "opus")

        self.assertEqual(json.loads(stdout)["route"], "opus-claude")
        self.assertEqual(sync_commands, [local, peer])
        self.assertIn("PUSHED (1 commits)", stderr)
        self.assertIn("warning: ghq-sync on conao-nixos-helios: peer offline", stderr)
        self.assert_route_commit("pick-model: prefer claude (opus)")

    def test_prompt_output_size_and_auto_routing_policy(self) -> None:
        rendered = pick_model.render_prompt(cls="opus", effort="high", t3_dir=self.t3_dir)
        self.assertLess(len(rendered.encode("utf-8")), 3800)
        self.assertNotRegex(rendered, "[\\u00b7\\u30fb\\u2014]")
        self.assertIn("without change history", rendered)
        self.assertIn("Before reporting completion", rendered)
        self.assertIn("U+00B7, U+30FB, or U+2014", rendered)
        self.assertIn("Keep URLs clickable", rendered)
        self.assertIn("delegate_task", rendered)
        self.assertIn("interface model", rendered)
        self.assertIn("save your own context and tokens", rendered)
        self.assertIn("do it yourself", rendered)
        self.assertIn("pick-model route", rendered)
        self.assertIn("omit `target`", rendered)
        self.assertIn("Anti-recursion rule", rendered)
        self.assertIn("t3_thread_launch", rendered)
        self.assertIn("MUST use `t3_thread_launch`", rendered)
        self.assertIn("Omit `modelSelection`", rendered)
        self.assertIn("notifyOnCompletion: true", rendered)
        self.assertIn('t3_thread_organize(action="settle")', rendered)
        self.assertIn(
            "Advisor: run `cwire gemini send-message --text file:///dev/stdin`.",
            rendered,
        )
        self.assertIn("never copy model names or versions into `example-memory`", rendered)
        self.assertNotIn('"providerInstanceId": "codex_agent001"', rendered)
        self.assertNotIn('"model": "gpt-6.2-sol"', rendered)
        self.assertIn("model-routes.toml", rendered)
        self.assertNotIn("personal/notes/model-selection.md", rendered)
        self.assertIn("t3_thread_configure", rendered)
        self.assertIn("image-gen", rendered)
        self.assertIn("media-inspect", rendered)
        self.assertIn("deep-research", rendered)
        self.assertIn("doc-office", rendered)
        self.assertIn("media-tools", rendered)
        self.assertIn("t3-media", rendered)

    def test_prompt_without_personal_lines(self) -> None:
        self.prompt_path.unlink()
        rendered = pick_model.render_prompt(t3_dir=self.t3_dir)
        self.assertNotIn("cwire", rendered)
        self.assertIn("into shared notes)", rendered)

    def test_decision_endpoint_uses_the_service_account_project(self) -> None:
        account = self.root / "sa.json"
        account.write_text('{"project_id": "from-account"}', encoding="utf-8")
        config = {**pick_model.API_ENDPOINTS["vertex-decision"], "key_file": str(account)}
        with mock.patch.dict(pick_model.os.environ):
            pick_model.os.environ.pop("PICK_MODEL_GCP_PROJECT", None)
            self.assertIn("/projects/from-account/locations/", pick_model.api_endpoint(config))
            pick_model.os.environ["PICK_MODEL_GCP_PROJECT"] = "from-env"
            self.assertIn("/projects/from-env/locations/", pick_model.api_endpoint(config))

    def test_route_table_follows_a_symlink_and_a_missing_table_is_an_error(self) -> None:
        link = self.root / "home" / ".config" / "pick-model" / "model-routes.toml"
        env = {**os.environ, "HOME": str(self.home_dir)}
        env.pop("PICK_MODEL_ROUTES", None)
        command = [sys.executable, pick_model.__file__, "list"]
        missing = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("model-routes.example.toml", missing.stderr)
        link.parent.mkdir(parents=True)
        link.symlink_to(self.routes_path)
        subprocess.run([*command[:2], "prefer", "claude", "--class", "opus", "--no-sync", "--t3-dir", str(self.t3_dir)],
                       env=env, capture_output=True, check=True)
        self.assertTrue(link.is_symlink())
        self.assertNotEqual(self.routes_path.read_text(encoding="utf-8"), SAMPLE_ROUTES)

    def test_example_routes_are_valid(self) -> None:
        path = pathlib.Path(pick_model.__file__).with_name("model-routes.example.toml")
        _, errors = pick_model.validate_routes(pick_model.tomllib.loads(path.read_text(encoding="utf-8"))["route"])
        self.assertEqual(errors, [])

    def test_route_selects_class_and_effort_via_decision_api(self) -> None:
        routes = pick_model.load()
        routes.extend([
            {
                "id": "sonnet-claude",
                "class": "sonnet",
                "provider": "claude_conao3",
                "launch": "agent",
                "model": "claude-opus-5-5",
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "decision-vertex",
                "class": "decision",
                "provider": "vertex-decision",
                "launch": "api",
                "model": "gemini-decision-2",
                "status": "available",
                "until": "",
                "note": "",
            },
        ])
        pick_model.save(routes)

        fake_resp = (
            {
                "answers": {
                    "class": {
                        "type": "choice",
                        "choice": "sonnet",
                        "confidence": 0.91,
                        "probabilities": {"sonnet": 0.91, "opus": 0.09},
                    },
                    "effort": {
                        "type": "choice",
                        "choice": "high",
                        "confidence": 0.85,
                        "probabilities": {"low": 0.05, "medium": 0.10, "high": 0.85},
                    },
                },
                "usage": {"total_input_tokens": 120, "total_output_tokens": 0},
            },
            142,
        )
        with mock.patch.object(pick_model, "call_decision_api", return_value=fake_resp) as call_mock:
            stdout, _ = self.run_command("route", "Search docs and summarize options", "--t3-dir", str(self.t3_dir))
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "sonnet")
        self.assertEqual(payload["route"], "sonnet-claude")
        self.assertEqual(payload["target"]["options"], {"effort": "high"})
        self.assertEqual(payload["decision"]["decisionRoute"], "decision-vertex")
        self.assertEqual(payload["decision"]["decisionModel"], "gemini-decision-2")
        self.assertFalse(payload["decision"]["fallback"])
        self.assertEqual(payload["decision"]["latencyMs"], 142)
        self.assertEqual(call_mock.call_count, 1)

        history_lines = self.route_history_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(history_lines), 1)
        self.assertEqual(self.route_history_path.stat().st_mode & 0o777, 0o600)
        entry = json.loads(history_lines[0])
        self.assertEqual(entry["task"], "Search docs and summarize options")
        self.assertEqual(entry["request"]["classes"], list(pick_model.ROUTE_CLASS_CRITERIA))
        self.assertIn("class", entry["request"]["questions"])
        self.assertIn("effort", entry["request"]["questions"])
        self.assertEqual(entry["decision"]["decisionRoute"], "decision-vertex")
        self.assertEqual(entry["rawResponse"], fake_resp[0])
        self.assertEqual(
            entry["result"],
            {
                "ok": True,
                "class": "sonnet",
                "effort": "high",
                "route": "sonnet-claude",
                "target": payload["target"],
            },
        )

    def test_route_falls_back_on_low_confidence_and_api_errors(self) -> None:
        routes = pick_model.load()
        routes.extend([
            {
                "id": "decision-vertex",
                "class": "decision",
                "provider": "vertex-decision",
                "launch": "api",
                "model": "gemini-decision-2",
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "decision-opencode-free",
                "class": "decision",
                "provider": "opencode-systemone",
                "launch": "api",
                "model": "jev-1.13-free",
                "status": "available",
                "until": "",
                "note": "",
            },
        ])
        pick_model.save(routes)

        # Primary decision route fails, secondary returns low confidence -> fallback to default class (opus)
        low_conf_resp = (
            {
                "answers": {
                    "class": {"type": "choice", "choice": "haiku", "confidence": 0.40},
                    "effort": {"type": "choice", "choice": "low", "confidence": 0.80},
                }
            },
            95,
        )
        with mock.patch.object(
            pick_model,
            "call_decision_api",
            side_effect=[OSError("vertex unavailable"), low_conf_resp],
        ):
            stdout, _ = self.run_command(
                "route",
                "Ambiguous task",
                "--t3-dir",
                str(self.t3_dir),
                "--min-confidence",
                "0.55",
                "--default-class",
                "opus",
            )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "opus")
        self.assertEqual(payload["route"], "opus-codex")
        self.assertEqual(payload["target"]["options"], {"reasoningEffort": "low"})
        self.assertEqual(payload["decision"]["decisionRoute"], "decision-opencode-free")
        self.assertTrue(payload["decision"]["fallback"])
        self.assertIn("0.400 < 0.55", payload["decision"]["fallbackReason"])
        self.assertEqual(len(payload["decision"]["errors"]), 1)

        # All decision routes fail -> still resolves default class cleanly
        with mock.patch.object(pick_model, "call_decision_api", side_effect=OSError("offline")):
            stdout, _ = self.run_command(
                "route",
                "Offline task",
                "--effort",
                "high",
                "--t3-dir",
                str(self.t3_dir),
                "--default-class",
                "opus",
            )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "opus")
        self.assertEqual(payload["target"]["options"], {"reasoningEffort": "high"})
        self.assertTrue(payload["decision"]["fallback"])
        self.assertIsNone(payload["decision"]["decisionRoute"])
        self.assertEqual(len(payload["decision"]["errors"]), 2)

        history_entries = [json.loads(line) for line in self.route_history_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(history_entries), 2)
        self.assertEqual(history_entries[0]["task"], "Ambiguous task")
        self.assertTrue(history_entries[0]["decision"]["fallback"])
        self.assertEqual(history_entries[0]["rawResponse"], low_conf_resp[0])
        self.assertEqual(history_entries[0]["result"]["class"], "opus")
        self.assertEqual(history_entries[1]["task"], "Offline task")
        self.assertIsNone(history_entries[1]["rawResponse"])
        self.assertEqual(history_entries[1]["request"]["requestedEffort"], "high")
        self.assertNotIn("effort", history_entries[1]["request"]["questions"])

    def test_route_low_confidence_sonnet_haiku_falls_back_to_sonnet(self) -> None:
        routes = pick_model.load()
        routes.extend([
            {
                "id": "sonnet-claude",
                "class": "sonnet",
                "provider": "claude_conao3",
                "launch": "agent",
                "model": "claude-opus-5-5",
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "decision-vertex",
                "class": "decision",
                "provider": "vertex-decision",
                "launch": "api",
                "model": "gemini-decision-2",
                "status": "available",
                "until": "",
                "note": "",
            },
        ])
        pick_model.save(routes)

        split_haiku = (
            {
                "answers": {
                    "class": {
                        "type": "choice",
                        "choice": "haiku",
                        "confidence": 0.46,
                        "probabilities": {"haiku": 0.46, "sonnet": 0.26, "opus": 0.24},
                    },
                    "effort": {"type": "choice", "choice": "low", "confidence": 0.80},
                }
            },
            80,
        )
        with mock.patch.object(pick_model, "call_decision_api", return_value=split_haiku):
            stdout, _ = self.run_command("route", "Batch update 6 repos", "--t3-dir", str(self.t3_dir))
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "sonnet")
        self.assertEqual(payload["route"], "sonnet-claude")
        self.assertTrue(payload["decision"]["fallback"])
        self.assertIn("routed to sonnet (sonnet+haiku=0.720)", payload["decision"]["fallbackReason"])

        ambiguous_opus = (
            {
                "answers": {
                    "class": {
                        "type": "choice",
                        "choice": "sonnet",
                        "confidence": 0.41,
                        "probabilities": {"sonnet": 0.41, "opus": 0.40, "haiku": 0.03},
                    },
                    "effort": {"type": "choice", "choice": "medium", "confidence": 0.70},
                }
            },
            85,
        )
        with mock.patch.object(pick_model, "call_decision_api", return_value=ambiguous_opus):
            stdout, _ = self.run_command("route", "Ambiguous split with opus", "--t3-dir", str(self.t3_dir))
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "opus")
        self.assertEqual(payload["route"], "opus-codex")
        self.assertTrue(payload["decision"]["fallback"])
        self.assertEqual(payload["decision"]["fallbackReason"], "class confidence 0.410 < 0.55")

    def test_route_history_flags_and_write_error_tolerance(self) -> None:
        routes = pick_model.load()
        routes.append(
            {
                "id": "decision-vertex",
                "class": "decision",
                "provider": "vertex-decision",
                "launch": "api",
                "model": "gemini-decision-2",
                "status": "available",
                "until": "",
                "note": "",
            }
        )
        pick_model.save(routes)

        fake_resp = (
            {
                "answers": {
                    "class": {"type": "choice", "choice": "opus", "confidence": 0.9},
                    "effort": {"type": "choice", "choice": "medium", "confidence": 0.8},
                }
            },
            50,
        )
        with mock.patch.object(pick_model, "call_decision_api", return_value=fake_resp):
            self.run_command("route", "Skip history", "--no-history", "--t3-dir", str(self.t3_dir))
            self.assertFalse(self.route_history_path.exists())

            custom_history = self.root / "custom" / "routes.jsonl"
            self.run_command(
                "route",
                "Custom history",
                "--history-file",
                str(custom_history),
                "--t3-dir",
                str(self.t3_dir),
            )
            self.assertFalse(self.route_history_path.exists())
            entries = [json.loads(line) for line in custom_history.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["task"], "Custom history")

            # Unwritable path (pointing at an existing directory) must not break routing
            bad_path = self.root / "dir-not-file"
            bad_path.mkdir()
            stdout, _ = self.run_command(
                "route",
                "Ignore write error",
                "--history-file",
                str(bad_path),
                "--t3-dir",
                str(self.t3_dir),
            )
            self.assertEqual(json.loads(stdout)["class"], "opus")

    def test_rotation_retains_190_days_and_same_timestamp(self):
        start = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        path = self.route_history_path
        with mock.patch.object(pick_model, "ROUTE_HISTORY_MAX_BYTES", 1):
            for day in (0, 0, 0, 190):
                pick_model.append_route_history(path, {"day": day}, now=start + datetime.timedelta(days=day))
            self.assertEqual(len(list(path.parent.glob("route-history.*.jsonl"))), 3)
            pick_model.append_route_history(path, {"day": 191}, now=start + datetime.timedelta(days=191))
            self.assertEqual(len(list(path.parent.glob("route-history.*.jsonl"))), 2)

    def test_route_context_rotation_and_history_cli(self) -> None:
        routes = pick_model.load()
        routes.append(
            {
                "id": "decision-vertex",
                "class": "decision",
                "provider": "vertex-decision",
                "launch": "api",
                "model": "gemini-decision-2",
                "status": "available",
                "until": "",
                "note": "",
            }
        )
        pick_model.save(routes)

        fake_resp = (
            {
                "answers": {
                    "class": {"type": "choice", "choice": "opus", "confidence": 0.92},
                    "effort": {"type": "choice", "choice": "medium", "confidence": 0.88},
                },
                "usage": {"total_input_tokens": 250},
            },
            120,
        )
        with (
            mock.patch.object(pick_model, "call_decision_api", return_value=fake_resp),
            mock.patch.object(pick_model.socket, "gethostname", return_value="conao-nixos-helios"),
            mock.patch.object(pick_model, "ROUTE_HISTORY_MAX_BYTES", 200),
        ):
            for idx in range(3):
                self.run_command(
                    "route",
                    f"Task {idx}",
                    "--source",
                    "t3code",
                    "--parent-thread-id",
                    f"thr-{idx}",
                    "--title",
                    f"Title {idx}",
                    "--role",
                    "implementation",
                    "--t3-dir",
                    str(self.t3_dir),
                )

            backups = sorted(self.route_history_path.parent.glob("route-history.*.jsonl"))
            self.assertEqual(len(backups), 2)
            records = pick_model.load_route_history(self.route_history_path)
            self.assertEqual(len(records), 3)
            self.assertEqual(
                records[-1]["context"],
                {
                    "host": "conao-nixos-helios",
                    "source": "t3code",
                    "parentThreadId": "thr-2",
                    "title": "Title 2",
                    "role": "implementation",
                },
            )

            peer_record = json.dumps(
                {
                    "timestamp": "2026-12-21T00:00:00+00:00",
                    "context": {"host": "conao-nixos-eos", "source": "agent-board", "title": "board task 7"},
                    "task": "Board task",
                    "decision": {"decisionRoute": "decision-vertex", "classConfidence": 0.85, "fallback": False, "latencyMs": 90, "usage": {"total_input_tokens": 100}},
                    "result": {"ok": True, "class": "sonnet", "effort": "medium", "route": "sonnet-claude", "target": None},
                }
            ) + "\n"
            with mock.patch.object(
                pick_model.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["ssh"], 0, stdout=peer_record, stderr=""),
            ):
                stdout, _ = self.run_command("history", "--all-hosts", "--summary", "--json")
            summary = json.loads(stdout)
            self.assertEqual(summary["total"], 4)
            self.assertEqual(summary["byHost"], {"helios": 3, "eos": 1})
            self.assertEqual(summary["bySource"], {"t3code": 3, "agent-board": 1})
            self.assertEqual(summary["totalInputTokens"], 850)

            # Peer offline falls back to cached peer file cleanly
            with mock.patch.object(
                pick_model.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["ssh"], 255, stdout="", stderr="offline\n"),
            ):
                stdout, stderr = self.run_command("history", "--all-hosts", "--host", "eos")
            self.assertIn("warning: peer history sync (conao-nixos-eos): offline", stderr)
            self.assertIn("board task 7", stdout)
            self.assertNotIn("Title 2", stdout)

    def test_resolve_bb_with_catalog_for_sonnet_opus_and_haiku(self) -> None:
        catalog = self.install_bb_routes(ids=("sonnet-nexus", "sonnet-boundless"))
        stdout, _ = self.run_command(
            "resolve", "sonnet", "--harness", "bb", "--bb-models", str(catalog)
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "sonnet")
        self.assertEqual(payload["route"], "sonnet-nexus")
        self.assertEqual(
            payload["target"],
            {
                "providerId": "acp-opencode",
                "model": "nexus-fireworks/auto",
                "reasoningLevel": "high",
            },
        )
        self.assertEqual(
            payload["fallbacks"],
            [
                {
                    "route": "sonnet-boundless",
                    "target": {
                        "providerId": "acp-opencode",
                        "model": "boundless/deepseek/deepseek-v4.1-flash-1214",
                        "reasoningLevel": "medium",
                    },
                }
            ],
        )

        catalog = self.install_bb_routes(ids=("opus-claude", "opus-codex", "opus-antigravity"))
        stdout, _ = self.run_command(
            "resolve", "opus", "--harness", "bb", "--bb-models", str(catalog)
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "opus")
        self.assertEqual(payload["route"], "opus-claude")
        self.assertEqual(
            payload["target"],
            {
                "providerId": "claude-code",
                "model": "claude-opus-5-6",
                "reasoningLevel": "medium",
            },
        )
        self.assertEqual(
            payload["fallbacks"],
            [
                {
                    "route": "opus-codex",
                    "target": {
                        "providerId": "codex",
                        "model": "gpt-6.2-astra",
                        "reasoningLevel": "medium",
                    },
                },
                {
                    "route": "opus-antigravity",
                    "target": {
                        "providerId": "acp-agy-agent001",
                        "model": "gemini-4-neon",
                        "reasoningLevel": "medium",
                    },
                },
            ],
        )

        catalog = self.install_bb_routes(ids=("haiku-boundless", "haiku-antigravity"))
        stdout, _ = self.run_command(
            "resolve", "haiku", "--harness", "bb", "--bb-models", str(catalog)
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "haiku")
        self.assertEqual(payload["route"], "haiku-boundless")
        self.assertEqual(
            payload["target"],
            {
                "providerId": "acp-opencode",
                "model": "boundless/deepseek/deepseek-v4.1-flash-1214",
                "reasoningLevel": "medium",
            },
        )
        self.assertEqual(payload["fallbacks"][0]["route"], "haiku-antigravity")

    def test_resolve_bb_with_cli_caches_lazily_and_tolerates_provider_failures(self) -> None:
        log_path = self.root / "bb-calls.log"
        stub = self.root / "bb-stub.py"
        stub.write_text(
            f"""#!/usr/bin/env python3
import json
import pathlib
import sys

provider = sys.argv[3]
with pathlib.Path({str(log_path)!r}).open("a", encoding="utf-8") as fp:
    fp.write(provider + "\\n")

if provider == "acp-opencode":
    print(json.dumps([
        {{"id": "nexus-fireworks/auto", "supportedReasoningEfforts": [
            {{"reasoningEffort": "low"}}, {{"reasoningEffort": "medium"}}, {{"reasoningEffort": "high"}}
        ]}},
        {{"id": "boundless/deepseek/deepseek-v4.1-flash-1214", "supportedReasoningEfforts": [
            {{"reasoningEffort": "low"}}, {{"reasoningEffort": "medium"}}, {{"reasoningEffort": "high"}}
        ]}},
    ]))
elif provider == "codex":
    sys.stderr.write("provider offline\\n")
    sys.exit(2)
else:
    print("not json")
""",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        self.install_bb_routes(
            ids=("sonnet-nexus", "sonnet-boundless", "sonnet-codex", "sonnet-antigravity"),
            extra=(
                {
                    "id": "sonnet-skipped",
                    "class": "sonnet",
                    "provider": "opencode_agent001",
                    "bb_provider": "skipped-provider",
                    "launch": "delegate",
                    "model": "nexus-fireworks/auto",
                    "status": "available",
                    "until": "",
                    "note": "",
                },
                {
                    "id": "sonnet-cli",
                    "class": "sonnet",
                    "provider": "opencode_agent001",
                    "bb_provider": "cli-provider",
                    "launch": "cli",
                    "model": "nexus-fireworks/auto",
                    "status": "available",
                    "until": "",
                    "note": "",
                },
                {
                    "id": "sonnet-no-bb",
                    "class": "sonnet",
                    "provider": "opencode_agent001",
                    "launch": "delegate",
                    "model": "nexus-fireworks/auto",
                    "status": "available",
                    "until": "",
                    "note": "",
                },
            ),
        )
        stdout, _ = self.run_command(
            "resolve",
            "sonnet",
            "--harness",
            "bb",
            "--bb",
            str(stub),
            "--skip",
            "sonnet-skipped",
            "--all",
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["route"], "sonnet-nexus")
        self.assertEqual(
            payload["target"],
            {
                "providerId": "acp-opencode",
                "model": "nexus-fireworks/auto",
                "reasoningLevel": "high",
            },
        )
        self.assertEqual([entry["route"] for entry in payload["fallbacks"]], ["sonnet-boundless"])
        evaluated = {entry["route"]: entry for entry in payload["evaluated"]}
        self.assertTrue(evaluated["sonnet-nexus"]["usable"])
        self.assertTrue(evaluated["sonnet-boundless"]["usable"])
        self.assertFalse(evaluated["sonnet-codex"]["usable"])
        self.assertIn("provider offline", evaluated["sonnet-codex"]["reason"])
        self.assertFalse(evaluated["sonnet-antigravity"]["usable"])
        self.assertIn("invalid bb models JSON", evaluated["sonnet-antigravity"]["reason"])
        self.assertEqual(evaluated["sonnet-skipped"]["reason"], "skipped")
        self.assertEqual(evaluated["sonnet-cli"]["reason"], "not a bb delegate route")
        self.assertEqual(evaluated["sonnet-no-bb"]["reason"], "no bb_provider configured")
        self.assertEqual(
            log_path.read_text(encoding="utf-8").splitlines(),
            ["acp-opencode", "codex", "acp-agy-agent001"],
        )

    def test_resolve_bb_fixed_effort_unsupported_and_missing_catalog(self) -> None:
        routes = [dict(r) for r in BB_ROUTES if r["id"] in ("sonnet-nexus", "sonnet-boundless")]
        routes[0]["fixed_effort"] = "xhigh"
        pick_model.save(routes)
        catalog = self.write_bb_catalog()
        stdout, _ = self.run_command(
            "resolve",
            "sonnet",
            "--harness",
            "bb",
            "--bb-models",
            str(catalog),
            "--all",
        )
        payload = json.loads(stdout)
        self.assertEqual(payload["route"], "sonnet-boundless")
        evaluated = {entry["route"]: entry for entry in payload["evaluated"]}
        self.assertFalse(evaluated["sonnet-nexus"]["usable"])
        self.assertEqual(
            evaluated["sonnet-nexus"]["reason"],
            "nexus-fireworks/auto does not support fixed effort 'xhigh'",
        )

        usable_entries, evaluated = pick_model.resolve_bb_routes("sonnet")
        self.assertEqual(usable_entries, [])
        self.assertEqual(evaluated[0]["reason"], "--bb or --bb-models is required")
        with mock.patch.object(pick_model.subprocess, "run") as run_mock:
            usable_entries, evaluated = pick_model.resolve_bb_routes("sonnet", bb_models={})
            self.assertEqual(usable_entries, [])
            self.assertEqual(
                evaluated[0]["reason"], "provider unavailable in bb models catalog"
            )
            run_mock.assert_not_called()
        usable_entries, evaluated = pick_model.resolve_bb_routes(
            "sonnet",
            bb_models={"acp-opencode": [{"id": "other/model", "supportedReasoningEfforts": []}]},
        )
        self.assertEqual(usable_entries, [])
        self.assertEqual(
            evaluated[0]["reason"],
            "no matching model for nexus-fireworks/auto in bb provider acp-opencode",
        )

    def test_route_bb_records_target_schema_fallbacks_and_history(self) -> None:
        decision = {
            "id": "decision-vertex",
            "class": "decision",
            "provider": "vertex-decision",
            "launch": "api",
            "model": "gemini-decision-2",
            "status": "available",
            "until": "",
            "note": "",
        }
        catalog = self.install_bb_routes(
            ids=("sonnet-nexus", "sonnet-boundless"), extra=(decision,)
        )
        fake_resp = (
            {
                "answers": {
                    "class": {
                        "type": "choice",
                        "choice": "sonnet",
                        "confidence": 0.91,
                        "probabilities": {"sonnet": 0.91, "opus": 0.09},
                    },
                    "effort": {
                        "type": "choice",
                        "choice": "high",
                        "confidence": 0.85,
                        "probabilities": {"low": 0.05, "medium": 0.10, "high": 0.85},
                    },
                },
                "usage": {"total_input_tokens": 120, "total_output_tokens": 0},
            },
            142,
        )
        with mock.patch.object(
            pick_model, "call_decision_api", return_value=fake_resp
        ) as call_mock:
            stdout, _ = self.run_command(
                "route",
                "Implement bb routing",
                "--harness",
                "bb",
                "--bb-models",
                str(catalog),
                "--source",
                "bb",
            )
        payload = json.loads(stdout)
        self.assertEqual(payload["class"], "sonnet")
        self.assertEqual(payload["route"], "sonnet-nexus")
        self.assertEqual(
            payload["target"],
            {
                "providerId": "acp-opencode",
                "model": "nexus-fireworks/auto",
                "reasoningLevel": "high",
            },
        )
        self.assertEqual(
            payload["fallbacks"],
            [
                {
                    "route": "sonnet-boundless",
                    "target": {
                        "providerId": "acp-opencode",
                        "model": "boundless/deepseek/deepseek-v4.1-flash-1214",
                        "reasoningLevel": "high",
                    },
                }
            ],
        )
        self.assertEqual(payload["decision"]["decisionRoute"], "decision-vertex")
        self.assertEqual(payload["decision"]["latencyMs"], 142)
        self.assertEqual(call_mock.call_count, 1)

        history_lines = self.route_history_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(history_lines), 1)
        entry = json.loads(history_lines[0])
        self.assertEqual(entry["task"], "Implement bb routing")
        self.assertEqual(entry["context"]["source"], "bb")
        self.assertEqual(entry["request"]["harness"], "bb")
        self.assertEqual(
            entry["result"],
            {
                "ok": True,
                "class": "sonnet",
                "effort": "high",
                "route": "sonnet-nexus",
                "target": payload["target"],
            },
        )

    def test_get_gcp_access_token_uses_valid_cache(self) -> None:
        sa_path = self.root / "sa.json"
        write_json(
            sa_path,
            {
                "client_email": "pick-model@example.iam.gserviceaccount.com",
                "private_key": "unused-when-cached",
                "token_uri": "https://oauth2.googleapis.com/token",
            },
        )
        token_cache = self.root / "state" / "vertex-token.json"
        write_json(
            token_cache,
            {
                "client_email": "pick-model@example.iam.gserviceaccount.com",
                "access_token": "cached-token-123",
                "expires_at": 9999999999,
            },
        )
        with mock.patch.object(pick_model, "VERTEX_TOKEN_CACHE", token_cache):
            self.assertEqual(pick_model._get_gcp_access_token(sa_path), "cached-token-123")

    def test_specialist_classes_present_and_preserved_by_prefer(self) -> None:
        for cls in ("image-gen", "media-inspect", "deep-research", "doc-office"):
            self.assertIn(cls, pick_model.ROUTE_CLASS_CRITERIA)
            self.assertIn(cls, pick_model.CLASS_INFO)

        routes = pick_model.load()
        routes.extend([
            {
                "id": "image-gen-antigravity",
                "class": "image-gen",
                "provider": "antigravity_agent001",
                "launch": "delegate",
                "model": "gemini-4-carbon",
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "image-gen-codex",
                "class": "image-gen",
                "provider": "codex_agent001",
                "launch": "delegate",
                "series": "sol",
                "status": "available",
                "until": "",
                "note": "",
            },
        ])
        pick_model.save(routes)

        self.run_command("prefer", "codex", "--no-sync", "--t3-dir", str(self.t3_dir))
        after = [r["id"] for r in pick_model.load() if r["class"] == "image-gen"]
        self.assertEqual(after, ["image-gen-antigravity", "image-gen-codex"])

    def test_fast_route_validation_rendering_and_option_resolution(self) -> None:
        base = pick_model.load()[0]
        normalized, errors = pick_model.validate_routes([dict(base, fast=True)])
        self.assertEqual(errors, [])
        self.assertTrue(normalized[0]["fast"])
        self.assertIn("fast = true\n", pick_model.render_routes(normalized))

        normalized_false, errors = pick_model.validate_routes([dict(base, fast=False)])
        self.assertEqual(errors, [])
        self.assertNotIn("fast", normalized_false[0])
        self.assertNotIn("fast =", pick_model.render_routes(normalized_false))

        for invalid in ("true", 1, 0, [], None):
            with self.subTest(invalid=invalid):
                self.assertTrue(pick_model.validate_routes([dict(base, fast=invalid)])[1])

        write_json(
            self.t3_dir / "caches" / "codex_agent001.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "gpt-6.3-sol",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "reasoningEffort",
                                    "type": "select",
                                    "options": [{"id": "low"}, {"id": "medium", "isDefault": True}, {"id": "high"}],
                                },
                                {
                                    "id": "serviceTier",
                                    "type": "select",
                                    "options": [
                                        {"id": "default", "label": "Standard", "isDefault": True},
                                        {"id": "priority", "label": "Fast"},
                                    ],
                                },
                            ]
                        },
                    }
                ],
            },
        )
        write_json(
            self.t3_dir / "caches" / "claude_conao3.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "claude-fable-5-2",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "effort",
                                    "type": "select",
                                    "options": [{"id": "medium", "isDefault": True}, {"id": "high"}],
                                },
                                {"id": "fastMode", "label": "Fast Mode", "type": "boolean"},
                            ]
                        },
                    },
                    {
                        "slug": "claude-opus-5-6",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "effort",
                                    "type": "select",
                                    "options": [{"id": "medium", "isDefault": True}, {"id": "high"}],
                                }
                            ]
                        },
                    },
                ],
            },
        )
        write_json(
            self.t3_dir / "caches" / "antigravity_agent001.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "gemini-4-neon",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "thought_level",
                                    "type": "select",
                                    "role": "reasoning",
                                    "options": [{"id": "low"}, {"id": "medium"}, {"id": "high"}],
                                }
                            ]
                        },
                    }
                ],
            },
        )
        write_json(
            self.t3_dir / "caches" / "acp_devin.json",
            {
                "enabled": True,
                "status": "ready",
                "models": [
                    {
                        "slug": "swe-2-1-medium",
                        "capabilities": {
                            "optionDescriptors": [
                                {
                                    "id": "thought_level",
                                    "type": "select",
                                    "role": "reasoning",
                                    "options": [{"id": "medium"}],
                                },
                                {
                                    "id": "speed",
                                    "type": "select",
                                    "options": [
                                        {"id": "standard", "label": "Standard"},
                                        {"id": "ultrafast", "label": "Ultrafast"},
                                    ],
                                },
                            ]
                        },
                    }
                ],
            },
        )

        routes = [
            {
                "id": "fable-claude",
                "class": "fable",
                "provider": "claude_conao3",
                "launch": "agent",
                "series": "fable",
                "fast": True,
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "opus-codex",
                "class": "opus",
                "provider": "codex_agent001",
                "launch": "delegate",
                "series": "sol",
                "fixed_effort": "medium",
                "fast": True,
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "opus-claude",
                "class": "opus",
                "provider": "claude_conao3",
                "launch": "agent",
                "series": "opus",
                "fast": True,
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "opus-antigravity",
                "class": "opus",
                "provider": "antigravity_agent001",
                "launch": "delegate",
                "model": "gemini-4-neon",
                "fast": True,
                "status": "available",
                "until": "",
                "note": "",
            },
            {
                "id": "haiku-devin",
                "class": "haiku",
                "provider": "acp_devin",
                "launch": "delegate",
                "model": "swe-2-1-medium",
                "status": "available",
                "until": "",
                "note": "",
            },
        ]
        pick_model.save(routes)

        fable, ok = pick_model.build_resolve_payload("fable", effort="high", t3_dir=self.t3_dir)
        self.assertTrue(ok)
        self.assertEqual(
            fable["target"],
            {
                "providerInstanceId": "claude_conao3",
                "model": "claude-fable-5-2",
                "options": {"effort": "high", "fastMode": True},
            },
        )

        opus, ok = pick_model.build_resolve_payload("opus", effort="high", t3_dir=self.t3_dir)
        self.assertTrue(ok)
        self.assertEqual(
            opus["target"],
            {
                "providerInstanceId": "codex_agent001",
                "model": "gpt-6.3-sol",
                "options": {"reasoningEffort": "medium", "serviceTier": "priority"},
            },
        )
        self.assertEqual(
            opus["fallbacks"],
            [
                {
                    "route": "opus-claude",
                    "target": {
                        "providerInstanceId": "claude_conao3",
                        "model": "claude-opus-5-6",
                        "options": {"effort": "high"},
                    },
                },
                {
                    "route": "opus-antigravity",
                    "target": {
                        "providerInstanceId": "antigravity_agent001",
                        "model": "gemini-4-neon",
                        "options": {"thought_level": "high"},
                    },
                },
            ],
        )

        haiku, ok = pick_model.build_resolve_payload("haiku", effort="medium", t3_dir=self.t3_dir)
        self.assertTrue(ok)
        self.assertEqual(
            haiku["target"],
            {
                "providerInstanceId": "acp_devin",
                "model": "swe-2-1-medium",
                "options": {"thought_level": "medium"},
            },
        )

        stdout, _ = self.run_command("list")
        self.assertIn("fable (fast)", stdout)
        self.assertIn("sol (medium, fast)", stdout)
        self.assertIn("swe-2-1-medium                   available", stdout)

        caps_path = self.root / "caps.json"
        write_json(
            caps_path,
            {
                "providers": [
                    {
                        "providerInstanceId": "codex_agent001",
                        "canRunChildTask": True,
                        "models": [
                            {
                                "id": "gpt-6.3-sol",
                                "options": [{"id": "serviceTier", "values": ["default", "priority"]}],
                            }
                        ],
                    }
                ]
            },
        )
        stdout, _ = self.run_command("pick", "opus", "--capabilities", str(caps_path))
        self.assertEqual(
            json.loads(stdout)["target"],
            {
                "providerInstanceId": "codex_agent001",
                "model": "gpt-6.3-sol",
                "options": {"reasoningEffort": "medium", "serviceTier": "priority"},
            },
        )

        # Codex models_cache.json fallback preserves serviceTier and fixed_effort validation
        (self.t3_dir / "caches" / "codex_agent001.json").unlink()
        write_json(
            self.home_dir / ".agents" / ".codex.agent001" / "models_cache.json",
            {
                "models": [
                    {
                        "slug": "gpt-6.3-sol",
                        "supported_reasoning_levels": [{"effort": "medium"}],
                        "service_tiers": [{"id": "priority", "name": "Fast"}],
                    }
                ]
            },
        )
        usable, _ = pick_model.resolve_t3_routes("opus", effort="high", t3_dir=self.t3_dir, home_dir=self.home_dir)
        self.assertEqual(
            usable[0]["target"]["options"],
            {"reasoningEffort": "medium", "serviceTier": "priority"},
        )
        routes[1]["fixed_effort"] = "xhigh"
        pick_model.save(routes)
        _, evaluated = pick_model.resolve_t3_routes(
            "opus", effort="high", t3_dir=self.t3_dir, home_dir=self.home_dir
        )
        self.assertFalse(evaluated[0]["usable"])
        self.assertIn("does not support fixed effort 'xhigh'", evaluated[0]["reason"])


if __name__ == "__main__":
    unittest.main()
