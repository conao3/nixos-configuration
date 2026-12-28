#!/usr/bin/env python3
"""Unit tests for agent-effective.py."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "agent-effective.py"
SPEC = importlib.util.spec_from_file_location("agent_effective", TOOL_PATH)
assert SPEC is not None and SPEC.loader is not None
ae = importlib.util.module_from_spec(SPEC)
sys.modules["agent_effective"] = ae
with mock.patch.dict(os.environ, AGENT_EFFECTIVE_TOKEN_DIRS="examplememory"):
    SPEC.loader.exec_module(ae)

SECRET = "planted-secret-token-123"
GENERAL = "general-token-value-456"
THREAD = "thread-1"
NATIVE = "01aa-native"


class Fixture:
    def __init__(self, root: pathlib.Path, driver: str = "codex", rollout: bool = True, worktree=None, shared: bool = False):
        self.root = root
        self.session_id = "provider-session:x:shared" if shared else "ps1"
        self.home = root / "home"
        self.t3 = self.home / ".t3"
        self.cwd = self.home / "agent-hub"
        (self.cwd / ".git").mkdir(parents=True)
        self.session_cwd = self.home / "elsewhere" if shared else self.cwd
        for service, scope, value in (
            ("examplememory", "full", SECRET),
            ("examplememory", "general", GENERAL),
        ):
            d = self.home / ".config" / service
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{scope}-token").write_text(value + "\n")

        self.codex_home = self.home / ".agents" / ".codex.agent001"
        self.codex_home.mkdir(parents=True)
        (self.codex_home / "config.toml").write_text(
            'model_reasoning_effort = "medium"\n'
            f'[projects."{self.cwd}"]\ntrust_level = "trusted"\n'
            "[mcp_servers.examplememory]\n"
            'url = "https://user:pw@examplememory.example/mcp?token=abc"\n'
            f'http_headers = {{ Authorization = "Bearer {GENERAL}" }}\n'
        )
        (self.cwd / ".codex").mkdir()
        (self.cwd / ".codex" / "config.toml").write_text(
            "[mcp_servers.examplememory]\n"
            'url = "https://examplememory.example/mcp"\n'
            f'http_headers = {{ Authorization = "Bearer {SECRET}" }}\n'
        )
        if rollout:
            day = self.codex_home / "sessions" / "2026" / "12" / "11"
            day.mkdir(parents=True)
            lines = [
                {"type": "session_meta", "payload": {"cwd": str(self.cwd)}},
                {"timestamp": "t1", "type": "turn_context", "payload": {"model": "m-old", "effort": "low", "cwd": str(self.cwd)}},
                {"timestamp": "t2", "type": "turn_context", "payload": {"model": "gpt-x", "effort": "high", "cwd": str(self.cwd)}},
            ]
            (day / f"rollout-2026-12-11T00-00-00-{NATIVE}.jsonl").write_text("\n".join(json.dumps(l) for l in lines) + "\n")

        self.claude_home = self.home / ".agents" / ".claude.conao3"
        (self.claude_home / "projects" / "-agent-hub").mkdir(parents=True)
        (self.claude_home / "settings.json").write_text(json.dumps({"model": "opus"}))
        (self.claude_home / "projects" / "-agent-hub" / f"{NATIVE}.jsonl").write_text(
            json.dumps({"type": "assistant", "cwd": str(self.cwd), "message": {"model": "claude-x"}}) + "\n"
        )

        userdata = self.t3 / "userdata"
        userdata.mkdir(parents=True)
        instance = "codex_agent001" if driver == "codex" else "claude_conao3"
        home_path = self.codex_home if driver == "codex" else self.claude_home
        (userdata / "settings.json").write_text(
            json.dumps(
                {
                    "providerInstances": {
                        instance: {
                            "driver": driver,
                            "config": {"homePath": str(home_path)},
                            "environment": [{"name": "API_KEY", "value": SECRET}],
                        }
                    }
                }
            )
        )
        option = "reasoningEffort" if driver == "codex" else "effort"
        conn = sqlite3.connect(userdata / "statev2.sqlite")
        conn.executescript(
            "create table orchestration_v2_projection_threads (thread_id text, payload_json text);"
            "create table orchestration_v2_projection_runs (thread_id text, ordinal int, provider_instance_id text, payload_json text);"
            "create table orchestration_v2_projection_provider_threads (thread_id text, last_run_ordinal int, payload_json text);"
            "create table orchestration_v2_projection_provider_sessions (provider_session_id text, payload_json text);"
        )
        for ordinal, effort in ((1, "low"), (2, "high")):
            conn.execute(
                "insert into orchestration_v2_projection_runs values (?, ?, ?, ?)",
                (THREAD, ordinal, instance, json.dumps({"modelSelection": {"model": "gpt-x", "options": [{"id": option, "value": effort}]}, "secret": SECRET})),
            )
        conn.execute(
            "insert into orchestration_v2_projection_provider_threads values (?, ?, ?)",
            (THREAD, 2, json.dumps({"providerSessionId": self.session_id, "nativeThreadRef": {"nativeId": NATIVE}})),
        )
        conn.execute(
            "insert into orchestration_v2_projection_provider_sessions values (?, ?)",
            (self.session_id, json.dumps({"cwd": str(self.session_cwd)})),
        )
        conn.execute(
            "insert into orchestration_v2_projection_threads values (?, ?)",
            (THREAD, json.dumps({"worktreePath": worktree})),
        )
        conn.commit()
        conn.close()


class AgentEffectiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, fx: Fixture, *argv: str, env: dict | None = None) -> str:
        buf = io.StringIO()
        with mock.patch.object(ae, "HOME", fx.home), mock.patch.dict(os.environ, env or {}, clear=False), redirect_stdout(buf):
            ae.main(["--t3-dir", str(fx.t3), *argv])
        return buf.getvalue()

    def test_codex_thread_layers(self):
        fx = Fixture(self.root)
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["config"]["effort"], "medium")
        self.assertIn("未設定", rep["config"]["model"])
        self.assertEqual((rep["requested"]["model"], rep["requested"]["effort"]), ("gpt-x", "high"))
        self.assertEqual((rep["applied"]["model"], rep["applied"]["effort"]), ("gpt-x", "high"))
        self.assertEqual(rep["cwd"], str(fx.cwd))
        self.assertTrue(rep["config"]["trust"].startswith("trusted"))
        mcp = {m["name"]: m for m in rep["config"]["mcp"]}
        self.assertEqual(mcp["examplememory"]["auth"], "examplememory:full")
        self.assertIn("project", mcp["examplememory"]["source"])
        self.assertIn("examplememory:general", mcp["examplememory"]["shadows"][0])

    def test_missing_rollout_is_unknown(self):
        fx = Fixture(self.root, rollout=False)
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["applied"]["model"], "未確認")
        self.assertEqual(rep["applied"]["effort"], "未確認")
        self.assertEqual(rep["requested"]["effort"], "high")

    def test_claude_effort_only_for_calling_session(self):
        fx = Fixture(self.root, driver="claudeAgent")
        other = json.loads(self.run_tool(fx, "--json", "thread", THREAD, env={"T3CODE_THREAD_ID": "other", "CLAUDE_EFFORT": "max"}))
        self.assertEqual(other["applied"]["model"], "claude-x")
        self.assertEqual(other["applied"]["effort"], "未確認")
        self.assertEqual(other["config"]["model"], "opus")
        same = json.loads(
            self.run_tool(
                fx,
                "--json",
                "thread",
                env={"T3CODE_THREAD_ID": THREAD, "CLAUDE_EFFORT": "max", "CLAUDE_CONFIG_DIR": str(fx.claude_home)},
            )
        )
        self.assertEqual(same["applied"]["effort"], "max")

    def test_codex_profile_and_outside_git_root(self):
        fx = Fixture(self.root)
        (fx.home / ".codex").mkdir()
        (fx.home / ".codex" / "config.toml").write_text('model = "outside"\n')
        (fx.codex_home / "fugu.config.toml").write_text('model = "fugu"\nmodel_reasoning_effort = "high"\n')
        rep = json.loads(self.run_tool(fx, "--json", "codex", "--home", str(fx.codex_home), "--cwd", str(fx.cwd), "-p", "fugu"))
        self.assertEqual((rep["config"]["model"], rep["config"]["effort"]), ("fugu", "high"))
        self.assertIn("profile fugu", rep["config"]["model_source"])
        self.assertFalse(any("outside" in json.dumps(l) or l["path"].startswith("~/.codex") for l in rep["config"]["layers"]))
        self.assertEqual(rep["applied"]["effort"], "未確認")

    def test_trusted_subdirectory_overrides_profile(self):
        fx = Fixture(self.root)
        subdir = fx.cwd / "sub"
        (subdir / ".codex").mkdir(parents=True)
        (subdir / ".codex/config.toml").write_text('model = "project"')
        (fx.codex_home / "probe.config.toml").write_text('model = "profile"')
        rep = json.loads(self.run_tool(fx, "--json", "codex", "--home", str(fx.codex_home), "--cwd", str(subdir), "-p", "probe"))
        self.assertEqual(rep["config"]["model"], "project")
        self.assertIn("project:", rep["config"]["model_source"])

    def test_untrusted_project_layer_not_loaded(self):
        fx = Fixture(self.root)
        cfg = (fx.codex_home / "config.toml").read_text().replace('trust_level = "trusted"', 'trust_level = "untrusted"')
        (fx.codex_home / "config.toml").write_text(cfg)
        rep = json.loads(self.run_tool(fx, "--json", "codex", "--home", str(fx.codex_home), "--cwd", str(fx.cwd)))
        mcp = {m["name"]: m for m in rep["config"]["mcp"]}
        self.assertEqual(mcp["examplememory"]["auth"], "examplememory:general")

    def test_cwd_prefers_applied_over_shared_session(self):
        fx = Fixture(self.root, shared=True)
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["cwd"], str(fx.cwd))
        self.assertEqual(rep["cwd_source"], "applied (provider record)")

    def test_shared_session_cwd_not_used_without_applied(self):
        fx = Fixture(self.root, rollout=False, shared=True)
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["cwd"], "未確認")
        self.assertEqual(rep["config"]["trust"], "未確認")

    def test_worktree_path_used_without_applied(self):
        wt = self.root / "wt"
        fx = Fixture(self.root, rollout=False, worktree=str(wt), shared=True)
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual((rep["cwd"], rep["cwd_source"]), (str(wt), "T3 thread worktreePath"))

    def test_unknown_effort_option_is_unknown(self):
        self.assertTrue(ae.selection_values({"model": "m", "options": [{"id": "customOpt", "value": "x"}]})[1].startswith("未確認"))
        self.assertEqual(ae.selection_values({"model": "m", "options": []}), ("m", "未設定", "未設定"))
        self.assertEqual(
            ae.selection_values({"model": "m", "options": [{"id": "fastMode", "value": True}]}),
            ("m", "未設定", "fast"),
        )
        self.assertEqual(
            ae.selection_values(
                {"model": "m", "options": [{"id": "variant", "value": "high"}, {"id": "serviceTier", "value": "priority"}]}
            ),
            ("m", "high", "priority"),
        )

    def test_archived_codex_rollout_and_speed_layers(self):
        fx = Fixture(self.root, rollout=False)
        cfg = (fx.codex_home / "config.toml").read_text()
        (fx.codex_home / "config.toml").write_text('service_tier = "default"\n' + cfg)
        archived = fx.codex_home / "archived_sessions"
        archived.mkdir(parents=True)
        lines = [
            {
                "timestamp": "t1",
                "type": "event_msg",
                "payload": {
                    "type": "thread_settings_applied",
                    "thread_settings": {
                        "model": "gpt-x",
                        "reasoning_effort": "high",
                        "service_tier": "priority",
                        "cwd": str(fx.cwd),
                    },
                },
            },
            {
                "timestamp": "t2",
                "type": "turn_context",
                "payload": {"model": "gpt-x", "effort": "high", "cwd": str(fx.cwd)},
            },
        ]
        (archived / f"rollout-2026-12-28T09-35-30-{NATIVE}.jsonl").write_text(
            "\n".join(json.dumps(line) for line in lines) + "\n"
        )
        conn = sqlite3.connect(fx.t3 / "userdata" / "statev2.sqlite")
        conn.execute(
            "update orchestration_v2_projection_runs set payload_json = ? where ordinal = 2",
            (
                json.dumps(
                    {
                        "modelSelection": {
                            "model": "gpt-x",
                            "options": [
                                {"id": "reasoningEffort", "value": "high"},
                                {"id": "serviceTier", "value": "priority"},
                            ],
                        }
                    }
                ),
            ),
        )
        conn.commit()
        conn.close()
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["config"]["speed"], "default")
        self.assertEqual(rep["requested"]["speed"], "priority")
        self.assertEqual(rep["applied"]["speed"], "priority")
        self.assertEqual(rep["applied"]["model"], "gpt-x")
        self.assertIn("archived_sessions", rep["applied"]["source"])

    def test_claude_fast_mode_requested_vs_applied_speed(self):
        fx = Fixture(self.root, driver="claudeAgent")
        (fx.claude_home / "settings.json").write_text(json.dumps({"model": "opus", "fastMode": False}))
        (fx.claude_home / "projects" / "-agent-hub" / f"{NATIVE}.jsonl").write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "cwd": str(fx.cwd),
                    "message": {"model": "claude-x", "usage": {"speed": "standard"}},
                }
            )
            + "\n"
        )
        conn = sqlite3.connect(fx.t3 / "userdata" / "statev2.sqlite")
        conn.execute(
            "update orchestration_v2_projection_runs set payload_json = ? where ordinal = 2",
            (
                json.dumps(
                    {
                        "modelSelection": {
                            "model": "claude-x",
                            "options": [
                                {"id": "effort", "value": "high"},
                                {"id": "fastMode", "value": True},
                            ],
                        }
                    }
                ),
            ),
        )
        conn.commit()
        conn.close()
        rep = json.loads(self.run_tool(fx, "--json", "thread", THREAD))
        self.assertEqual(rep["config"]["speed"], "standard")
        self.assertEqual(rep["requested"]["speed"], "fast")
        self.assertEqual(rep["applied"]["speed"], "standard")

    def test_no_secret_in_output(self):
        for driver in ("codex", "claudeAgent"):
            with self.subTest(driver=driver):
                root = self.root / driver
                root.mkdir()
                fx = Fixture(root, driver=driver)
                for argv in (("thread", THREAD), ("--json", "thread", THREAD)):
                    out = self.run_tool(fx, *argv)
                    self.assertNotIn(SECRET, out)
                    self.assertNotIn(GENERAL, out)
                    self.assertNotIn("user:pw", out)
                    self.assertNotIn("token=abc", out)


if __name__ == "__main__":
    unittest.main()
