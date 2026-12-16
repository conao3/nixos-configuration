#!/usr/bin/env python3
"""Unit tests for pkgs/t3-prompt-filter/t3-prompt-filter.py."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "t3-prompt-filter" / "t3-prompt-filter.py"


def load_module():
    spec = importlib.util.spec_from_file_location("t3_prompt_filter", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tpf = load_module()


class TestT3PromptFilter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmpdir.name)
        self.token = self.root / "antigravity-oauth-token"
        self.token.write_text('{"access_token":"dummy"}', encoding="utf-8")

        self.fake_agy = self.root / "fake-agy"
        self.fake_agy.write_text(
            """#!/usr/bin/env python3
import os, pathlib, sys

args = sys.argv[1:]
gdir = next((a.split("=", 1)[1] for a in args if a.startswith("--gemini_dir=")), "")
model = args[args.index("--model") + 1]
prompt = args[args.index("-p") + 1]

token_path = pathlib.Path(gdir) / "antigravity-cli" / "antigravity-oauth-token"
assert token_path.exists(), f"missing token in {gdir}"
assert not (pathlib.Path(gdir) / "AGENTS.md").exists(), "AGENTS.md must not exist"
assert os.environ.get("SSH_CONNECTION"), "SSH_CONNECTION must be set"

if "FAIL_NOW" in prompt:
    print("simulated upstream error", file=sys.stderr)
    sys.exit(7)

print(f"[{model}] 丁寧な表現に変換しました。")
""",
            encoding="utf-8",
        )
        self.fake_agy.chmod(self.fake_agy.stat().st_mode | stat.S_IXUSR)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def run_cli(
        self,
        args: list[str],
        *,
        stdin_text: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        env = {
            "T3_PROMPT_FILTER_AGY_BIN": str(self.fake_agy),
            "T3_PROMPT_FILTER_TOKEN_FILE": str(self.token),
            "T3_PROMPT_FILTER_CONFIG": str(self.root / "config.toml"),
            "XDG_STATE_HOME": str(self.root / "state"),
        }
        if extra_env:
            env.update(extra_env)

        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch.object(tpf.sys, "stdin", io.StringIO(stdin_text)),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = tpf.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_manifest_lists_hydrogen_and_neon(self) -> None:
        code, out, err = self.run_cli(["manifest"])
        self.assertEqual(code, 0, err)
        manifest = json.loads(out)
        self.assertEqual(manifest["name"], "Call Center Filter")
        ids = [opt["id"] for opt in manifest["options"]]
        self.assertEqual(ids, ["hydrogen", "neon"])

    def test_apply_selects_hydrogen_and_neon_models(self) -> None:
        for opt_id, expected_model in [
            ("hydrogen", "gemini-4-hydrogen-low"),
            ("neon", "gemini-4-neon-low"),
        ]:
            payload = {
                "optionId": opt_id,
                "text": "また手抜きしてるじゃん、直して",
                "context": {
                    "targetModel": "gpt-6.3-astra",
                    "threadTitle": "Fix null check",
                    "recentMessages": [
                        {"role": "assistant", "text": "Done."},
                    ],
                },
            }
            code, out, err = self.run_cli(["apply"], stdin_text=json.dumps(payload))
            self.assertEqual(code, 0, err)
            result = json.loads(out)
            self.assertTrue(result["changed"])
            self.assertIn(f"[{expected_model}]", result["text"])

        history_file = self.root / "state" / "t3-prompt-filter" / "history.jsonl"
        lines = history_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        first = json.loads(lines[0])
        self.assertEqual(first["optionId"], "hydrogen")
        self.assertEqual(first["targetModel"], "gpt-6.3-astra")

    def test_apply_propagates_failure_without_hiding_error(self) -> None:
        payload = {"optionId": "hydrogen", "text": "FAIL_NOW"}
        code, _out, err = self.run_cli(["apply"], stdin_text=json.dumps(payload))
        self.assertEqual(code, 1)
        self.assertIn("simulated upstream error", err)

    def test_custom_config_overrides_options_and_prompt(self) -> None:
        cfg = self.root / "config.toml"
        cfg.write_text(
            """
name = "Custom Filter"
history_path = ""
system_prompt = "Custom system prompt"

[[option]]
id = "neon-med"
label = "Neon Medium"
model = "gemini-4-neon-medium"
description = "Medium thinking"
""",
            encoding="utf-8",
        )
        code, out, err = self.run_cli(["manifest"])
        self.assertEqual(code, 0, err)
        manifest = json.loads(out)
        self.assertEqual(manifest["name"], "Custom Filter")
        self.assertEqual(manifest["options"][0]["id"], "neon-med")

        code, out, err = self.run_cli(["--model", "neon-med", "hello"])
        self.assertEqual(code, 0, err)
        self.assertIn("[gemini-4-neon-medium]", out)
        self.assertFalse((self.root / "state" / "t3-prompt-filter" / "history.jsonl").exists())

    def test_blank_text_short_circuits(self) -> None:
        payload = {"optionId": "neon", "text": "   "}
        code, out, err = self.run_cli(["apply"], stdin_text=json.dumps(payload))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"text": "   ", "changed": False})


if __name__ == "__main__":
    unittest.main()
