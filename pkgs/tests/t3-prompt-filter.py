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

tag = "output" if "<raw_agent_output>" in prompt else "input"
print(f"[{tag}:{model}] 変換済みテキスト")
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

    def test_provider_prompt_and_history(self) -> None:
        for direction, tag, timeout in [
            ("input", "raw_user_message", 45000),
            ("output", "raw_agent_output", 60000),
        ]:
            payload = {
                "direction": direction,
                "optionId": "t3-model:example",
                "text": "Draft",
                "context": {"targetModel": "main", "threadTitle": "Test Thread"},
            }
            code, out, err = self.run_cli(["prepare"], stdin_text=json.dumps(payload))
            self.assertEqual(code, 0, err)
            prepared = json.loads(out)
            self.assertIn(f"<{tag}>", prepared["prompt"])
            self.assertIn("Test Thread", prepared["prompt"])
            self.assertIn('"transcription"', prepared["prompt"])
            self.assertEqual(prepared["timeoutMs"], timeout)
            result = dict(payload, filtered="Clean", model="example", elapsedMs=20)
            code, out, err = self.run_cli(["finish"], stdin_text=json.dumps(result))
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out), {"text": "Clean", "changed": True})
            history = self.root / "state" / "t3-prompt-filter" / "history.jsonl"
            record = json.loads(history.read_text().splitlines()[-1])
            self.assertEqual(
                (record["direction"], record["model"], record["targetModel"]),
                (direction, "example", "main"),
            )

    def test_prepare_session_prompt_replaces_only_instructions(self) -> None:
        for direction, default in [
            ("input", tpf.DEFAULT_INPUT_SYSTEM_PROMPT),
            ("output", tpf.DEFAULT_OUTPUT_SYSTEM_PROMPT),
        ]:
            payload = {
                "direction": direction,
                "optionId": "t3-model:example",
                "text": "Draft",
                "context": {"threadTitle": "Thread"},
            }
            code, out, err = self.run_cli(["prepare"], stdin_text=json.dumps(payload))
            self.assertEqual(code, 0, err)
            original = json.loads(out)["prompt"]
            self.assertTrue(original.startswith(default.strip()))
            for override in ["指示1\n指示2", " \n "]:
                payload["systemPrompt"] = override
                code, out, err = self.run_cli(["prepare"], stdin_text=json.dumps(payload))
                self.assertEqual(code, 0, err)
                expected = override.strip() or default.strip()
                self.assertEqual(
                    json.loads(out)["prompt"], expected + original.removeprefix(default.strip())
                )

    def test_apply_session_prompt_takes_precedence_over_option(self) -> None:
        (self.root / "config.toml").write_text(
            """
[output]
system_prompt = "Direction prompt"

[[output.option]]
id = "custom"
label = "Custom"
model = "example"
system_prompt = "Option prompt"
""",
            encoding="utf-8",
        )
        payload = {"direction": "output", "optionId": "custom", "text": "Draft"}
        with mock.patch.object(tpf, "run_agy_filter", return_value="Clean") as run:
            for fields, expected in [
                ({"systemPrompt": "Session prompt"}, "Session prompt"),
                ({"systemPrompt": " \n "}, "Option prompt"),
                ({}, "Option prompt"),
            ]:
                code, _, err = self.run_cli(["apply"], stdin_text=json.dumps(payload | fields))
                self.assertEqual(code, 0, err)
                self.assertEqual(
                    run.call_args.kwargs["prompt"],
                    tpf.build_filter_prompt(expected, "Draft", direction="output"),
                )

    def test_manifest_lists_input_and_output_options(self) -> None:
        code, out, err = self.run_cli(["manifest"])
        self.assertEqual(code, 0, err)
        manifest = json.loads(out)
        self.assertEqual(manifest["name"], "Call Center Filter")
        self.assertTrue(manifest["supportsModelSelection"])
        self.assertEqual(
            [opt["id"] for opt in manifest["inputOptions"]],
            ["hydrogen", "hydrogen-medium", "neon", "neon-medium"],
        )
        self.assertEqual(
            [opt["id"] for opt in manifest["outputOptions"]],
            ["hydrogen", "hydrogen-medium", "neon", "neon-medium", "neon-high"],
        )
        self.assertEqual(manifest["options"], manifest["inputOptions"])

    def test_apply_input_and_output_directions(self) -> None:
        for direction, opt_id, expected_model in [
            ("input", "hydrogen", "gemini-4-hydrogen-low"),
            ("input", "neon-medium", "gemini-4-neon-medium"),
            ("output", "neon-high", "gemini-4-neon-high"),
        ]:
            payload = {
                "direction": direction,
                "optionId": opt_id,
                "text": "テスト用の本文です",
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
            self.assertIn(f"[{direction}:{expected_model}]", result["text"])

        history_file = self.root / "state" / "t3-prompt-filter" / "history.jsonl"
        lines = [json.loads(line) for line in history_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertEqual([row["direction"] for row in lines], ["input", "input", "output"])
        self.assertEqual(lines[2]["optionId"], "neon-high")

    def test_apply_propagates_failure_without_hiding_error(self) -> None:
        payload = {"optionId": "hydrogen", "text": "FAIL_NOW"}
        code, _out, err = self.run_cli(["apply"], stdin_text=json.dumps(payload))
        self.assertEqual(code, 1)
        self.assertIn("simulated upstream error", err)

    def test_custom_config_separates_input_and_output_settings(self) -> None:
        cfg = self.root / "config.toml"
        cfg.write_text(
            """
name = "Custom Dual Filter"
history_path = ""

[input]
system_prompt = "Custom input prompt"

[[input.option]]
id = "fast"
label = "Fast In"
model = "gemini-4-hydrogen-low"

[output]
system_prompt = "Custom output prompt"

[[output.option]]
id = "deep"
label = "Deep Out"
model = "gemini-4-neon-high"
""",
            encoding="utf-8",
        )
        code, out, err = self.run_cli(["manifest"])
        self.assertEqual(code, 0, err)
        manifest = json.loads(out)
        self.assertEqual(manifest["name"], "Custom Dual Filter")
        self.assertEqual(manifest["inputSystemPrompt"], "Custom input prompt")
        self.assertEqual(manifest["outputSystemPrompt"], "Custom output prompt")
        self.assertEqual([o["id"] for o in manifest["inputOptions"]], ["fast"])
        self.assertEqual([o["id"] for o in manifest["outputOptions"]], ["deep"])

        code, out, err = self.run_cli(["--direction", "input", "--model", "fast", "hello"])
        self.assertEqual(code, 0, err)
        self.assertIn("[input:gemini-4-hydrogen-low]", out)

        code, out, err = self.run_cli(["--direction", "output", "--model", "deep", "reply"])
        self.assertEqual(code, 0, err)
        self.assertIn("[output:gemini-4-neon-high]", out)
        self.assertFalse((self.root / "state" / "t3-prompt-filter" / "history.jsonl").exists())

    def test_blank_text_short_circuits(self) -> None:
        payload = {"direction": "output", "optionId": "neon", "text": "   "}
        code, out, err = self.run_cli(["apply"], stdin_text=json.dumps(payload))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"text": "   ", "changed": False})

    def test_default_prompts_have_no_forbidden_symbols(self) -> None:
        for prompt in (tpf.DEFAULT_INPUT_SYSTEM_PROMPT, tpf.DEFAULT_OUTPUT_SYSTEM_PROMPT):
            self.assertNotRegex(prompt, tpf.FORBIDDEN_SYMBOLS)

    def test_check_reply_detects_problems(self) -> None:
        url = "URL in inline code is not clickable"
        for text, expected in [
            ("a\u00b7b", [(1, 2, "forbidden symbol U+00B7")]),
            ("ok\n赤\u30fb青", [(2, 2, "forbidden symbol U+30FB")]),
            ("a \u2014 b", [(1, 3, "forbidden symbol U+2014")]),
            ("[a\u30fbb](https://example.com)", [(1, 3, "forbidden symbol U+30FB")]),
            ("see `https://example.com/a`", [(1, 5, url)]),
            ("``https://example.com``", [(1, 1, url)]),
            (
                "`https://example.com` a\u2014b",
                [(1, 1, url), (1, 24, "forbidden symbol U+2014")],
            ),
            ("```\n\u30fb\n```\n\u30fb", [(4, 1, "forbidden symbol U+30FB")]),
            ("a ` b\n\n\u30fb ` c", [(3, 1, "forbidden symbol U+30FB")]),
            ("\\`\u30fb\\`", [(1, 3, "forbidden symbol U+30FB")]),
        ]:
            with self.subTest(text=text):
                self.assertEqual(tpf.check_reply(text), expected)

    def test_check_reply_accepts_code_and_links(self) -> None:
        for text in [
            "",
            "Plain text, https://example.com and <https://example.com/\u30fb>",
            "`\u30fb` and ``a ` \u2014``",
            "`curl https://example.com`",
            "[`https://example.com`](https://example.com)",
            "[a](https://example.com/\u30fb) and [b](<./x \u00b7 y.md>)",
            "[a](https://example.com/x_(\u30fb))",
            "[a]: https://example.com/\u30fb",
            "```text\n\u30fb `https://example.com`\n```",
            "~~~\n```\n\u2014\n~~~",
            "````\n```\n\u2014\n````",
            "- item\n\n  ```\n  \u30fb\n  ```",
            "> ```\n> \u30fb\n> ```",
            "```\n\u30fb",
        ]:
            with self.subTest(text=text):
                self.assertEqual(tpf.check_reply(text), [])

    def test_check_reply_cli_needs_no_model_or_config(self) -> None:
        (self.root / "config.toml").write_text("invalid", encoding="utf-8")
        code, out, _ = self.run_cli(["--check-reply"], stdin_text="ok\na\u30fbb\n")
        self.assertEqual((code, out), (1, "2:2: forbidden symbol U+30FB\n"))
        code, out, _ = self.run_cli(["--check-reply", "all", "good"])
        self.assertEqual((code, out), (0, ""))


if __name__ == "__main__":
    unittest.main()
