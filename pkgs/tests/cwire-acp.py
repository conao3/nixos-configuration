"""Offline tests for the ACP wire and private delivery adapters."""

import asyncio
import base64
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

SOURCE = Path(__file__).resolve().parents[1] / "cwire-acp"
sys.path.insert(0, str(SOURCE))
import agent


RULES = {
    "path": "personal/AGENTS.md",
    "truncated": False,
    "content": (
        "1: private\n2: <!-- delegated-begin -->\n3: use your VM\n"
        "4: <!-- delegated-end -->\n5: more private text\n"
    ),
}

PNG = base64.b64encode(b"\x89PNG fake").decode()
JPEG = base64.b64encode(b"\xff\xd8 fake").decode()
GEMINI_REPLY = {
    "Sent": True,
    "ChatId": "x",
    "Mode": "task",
    "Model": "neon",
    "TurnId": "t",
    "Status": "Completed",
    "Reply": "ok",
}


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": root}))
        self.emit = self.enterContext(patch.object(agent, "emit"))

    def test_wire_catalog(self):
        messages = [
            {"id": 1, "method": "initialize"},
            {"id": 2, "method": "session/new"},
        ]
        for name, catalog in agent.MODELS.items():
            result = subprocess.run(
                [sys.executable, "-I", str(SOURCE / "agent.py"), name],
                input="".join(json.dumps(m) + "\n" for m in messages),
                text=True,
                capture_output=True,
                check=True,
                timeout=5,
            )
            init, new = [
                json.loads(row)["result"] for row in result.stdout.splitlines()
            ]
            self.assertEqual(init["protocolVersion"], 1)
            self.assertEqual(
                [m["modelId"] for m in new["models"]["availableModels"]], list(catalog)
            )

    def test_session_new_persists_cwd(self):
        messages = [
            {"id": 1, "method": "initialize"},
            {"id": 2, "method": "session/new", "params": {"cwd": "/home/conao/agent-hub"}},
        ]
        result = subprocess.run(
            [sys.executable, "-I", str(SOURCE / "agent.py"), "gemini"],
            input="".join(json.dumps(m) + "\n" for m in messages),
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        )
        sid = json.loads(result.stdout.splitlines()[1])["result"]["sessionId"]
        resumed = agent.Session("gemini", sid)
        self.assertEqual(resumed.state.get("cwd"), "/home/conao/agent-hub")

    def test_wire_config_options(self):
        proc = subprocess.Popen(
            [sys.executable, "-I", str(SOURCE / "agent.py"), "gemini"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

        def roundtrip(message):
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        try:
            roundtrip({"id": 1, "method": "initialize"})
            new = roundtrip({"id": 2, "method": "session/new"})["result"]
            sid = new["sessionId"]
            options = {o["id"]: o for o in new["configOptions"]}
            self.assertEqual(options["mode"]["currentValue"], "task")
            self.assertEqual(
                [o["value"] for o in options["mode"]["options"]], ["chat", "task"]
            )
            self.assertEqual(options["thinking"]["currentValue"], "high")
            self.assertEqual(
                [o["value"] for o in options["thinking"]["options"]],
                ["low", "medium", "high"],
            )
            for config_id, value in (("thinking", "low"), ("mode", "chat")):
                result = roundtrip(
                    {
                        "id": 3,
                        "method": "session/set_config_option",
                        "params": {
                            "sessionId": sid,
                            "configId": config_id,
                            "value": value,
                        },
                    }
                )["result"]
                current = {o["id"]: o for o in result["configOptions"]}
                self.assertEqual(current[config_id]["currentValue"], value)
            for config_id, value, message in (
                ("thinking", "bogus", "Invalid thinking level"),
                ("mode", "bogus", "Invalid mode"),
                ("unknown", "high", "Unknown config option"),
            ):
                error = roundtrip(
                    {
                        "id": 4,
                        "method": "session/set_config_option",
                        "params": {
                            "sessionId": sid,
                            "configId": config_id,
                            "value": value,
                        },
                    }
                )
                self.assertIn(message, error["error"]["message"])
            resumed = agent.Session("gemini", sid)
            self.assertEqual(resumed.state["mode"], "chat")
            self.assertEqual(resumed.state["thinking"], "low")
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)

    async def test_config_option_validation(self):
        s = agent.Session("gemini")
        for level in ("low", "medium", "high"):
            s.set_config_option("thinking", level)
            self.assertEqual(s.state["thinking"], level)
        with self.assertRaises(ValueError):
            s.set_config_option("thinking", "bogus")
        with self.assertRaises(ValueError):
            s.set_config_option("mode", "bogus")
        with self.assertRaises(ValueError):
            s.set_config_option("unknown", "high")
        s.set_config_option("mode", "chat")
        self.assertEqual(s.state["mode"], "chat")
        s.state["chat"] = "existing"
        with self.assertRaises(ValueError):
            s.set_config_option("mode", "task")
        with self.assertRaises(ValueError):
            agent.Session("muse").set_config_option("thinking", "low")

    async def test_gemini_chat_mode_sends_thinking(self):
        reply = {
            "Sent": True,
            "ChatId": "c",
            "Mode": "chat",
            "Model": "neon",
            "Status": "Completed",
            "Reply": "ok",
            "Url": "https://gemini.example/c",
        }
        s = agent.Session("gemini")
        s.set_config_option("mode", "chat")
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("test"), "ok")
        self.assertEqual(
            s.call.call_args.args,
            (
                "send-message",
                "--profile",
                "conao3",
                "--mode",
                "chat",
                "--thinking",
                "high",
                "--model",
                "neon",
                "--wait-seconds",
                str(agent.LIMIT),
            ),
        )
        self.assertEqual(s.call.call_args.kwargs["timeout"], agent.LIMIT)
        s = agent.Session("gemini", s.id)
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("again"), "ok")
        args = s.call.call_args.args
        self.assertNotIn("--mode", args)
        self.assertEqual(args[args.index("--chat-id") + 1], "c")
        self.assertEqual(args[args.index("--thinking") + 1], "high")
        s = agent.Session("gemini")
        s.set_config_option("mode", "chat")
        s.set_config_option("thinking", "low")
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("test"), "ok")
        self.assertEqual(
            s.call.call_args.args[s.call.call_args.args.index("--thinking") + 1], "low"
        )
        for status in ("Failed", "Sent"):
            s = agent.Session("gemini")
            s.set_config_option("mode", "chat")
            s.call = AsyncMock(return_value=dict(reply, Status=status))
            with self.assertRaises(RuntimeError):
                await s.gemini("test")

    async def test_gemini_task_mode_never_sends_thinking(self):
        reply = {
            "Sent": True,
            "ChatId": "t",
            "TurnId": "y",
            "Mode": "task",
            "Model": "neon",
            "Status": "Completed",
            "Reply": "42",
        }
        s = agent.Session("gemini")
        s.set_config_option("thinking", "low")
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("test"), "42")
        args = s.call.call_args.args
        self.assertNotIn("--thinking", args)
        self.assertEqual(args[args.index("--mode") + 1], "task")
        self.assertEqual(args[args.index("--wait-seconds") + 1], "10")
        s = agent.Session("gemini", s.id)
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("again"), "42")
        args = s.call.call_args.args
        self.assertNotIn("--thinking", args)
        self.assertEqual(args[args.index("--chat-id") + 1], "t")

    async def test_gemini_task_chat_from_old_state_stays_task(self):
        reply = {
            "Sent": True,
            "ChatId": "old",
            "TurnId": "y",
            "Mode": "task",
            "Model": "neon",
            "Status": "Completed",
            "Reply": "42",
        }
        root = os.environ["XDG_STATE_HOME"]
        path = Path(root) / "cwire-acp" / "gemini" / ("a" * 32 + ".json")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": "neon", "chat": "old"}))
        s = agent.Session("gemini", "a" * 32)
        self.assertEqual(s.state["mode"], "task")
        s.set_config_option("thinking", "high")
        s.call = AsyncMock(return_value=reply)
        self.assertEqual(await s.gemini("test"), "42")
        self.assertNotIn("--thinking", s.call.call_args.args)

    def test_plan_and_non_text(self):
        state = {}
        text = "<t3_code_instructions>\ninteraction mode: Plan\n</t3_code_instructions>\n\n<user_request>\nhello\n</user_request>"
        self.assertEqual(
            agent.request_text([{"type": "text", "text": text}], state), "hello"
        )
        self.assertTrue(state["plan"])
        with self.assertRaises(ValueError):
            agent.request_text([{"type": "image"}], state)
        with self.assertRaises(ValueError):
            agent.Session("gemini", "../other")

    def test_initialize_prompt_capabilities(self):
        for name, supports_images in (
            ("gemini", True),
            ("dots", False),
            ("duet", False),
            ("muse", False),
        ):
            result = subprocess.run(
                [sys.executable, "-I", str(SOURCE / "agent.py"), name],
                input=json.dumps({"id": 1, "method": "initialize"}) + "\n",
                text=True,
                capture_output=True,
                check=True,
                timeout=5,
            )
            caps = json.loads(result.stdout)["result"]["agentCapabilities"]
            self.assertEqual(caps["sessionCapabilities"], {"resume": {}})
            if supports_images:
                self.assertEqual(caps["promptCapabilities"], {"image": True})
            else:
                self.assertNotIn("promptCapabilities", caps)

    def test_extract_request_text_and_images(self):
        state = {}
        wrapped = (
            "<t3_code_instructions>\ninteraction mode: Plan\n</t3_code_instructions>\n\n"
            "<user_request>\nhello\n</user_request>"
        )
        blocks = [
            {"type": "text", "text": wrapped},
            {"type": "image", "data": PNG, "mimeType": "image/png"},
            {"type": "text", "text": "local runtime instructions"},
        ]
        self.assertEqual(
            agent.extract_request(blocks, state, "gemini"),
            ("hello", [(".png", b"\x89PNG fake")]),
        )
        self.assertTrue(state["plan"])
        for mime, ext in agent.IMAGE_EXTENSIONS.items():
            _, images = agent.extract_request(
                [
                    {"type": "text", "text": "look"},
                    {"type": "image", "data": JPEG, "mimeType": mime},
                ],
                {},
                "gemini",
            )
            self.assertEqual(images, [(ext, b"\xff\xd8 fake")])

    def test_attachment_rejections(self):
        image = {"type": "image", "data": PNG, "mimeType": "image/png"}
        for service in ("dots", "duet", "muse", None):
            with self.assertRaises(ValueError):
                agent.extract_request(
                    [{"type": "text", "text": "hi"}, image], {}, service
                )
        for bad in (
            {"type": "image", "data": "not base64!", "mimeType": "image/png"},
            {"type": "image", "data": "", "mimeType": "image/png"},
            {"type": "image", "data": None, "mimeType": "image/png"},
            {"type": "image", "data": PNG, "mimeType": "application/pdf"},
            {"type": "image", "data": PNG, "mimeType": "image/unknown"},
            {"type": "image", "data": PNG, "mimeType": None},
            {"type": "image"},
            {"type": "audio", "data": "x", "mimeType": "audio/wav"},
        ):
            with self.assertRaises(ValueError):
                agent.extract_request(
                    [{"type": "text", "text": "hi"}, bad], {}, "gemini"
                )
        with self.assertRaises(ValueError):
            agent.extract_request(
                [{"type": "text", "text": "hi"}] + [dict(image)] * 11, {}, "gemini"
            )
        # request_text keeps rejecting attachments even on gemini.
        with self.assertRaises(ValueError):
            agent.request_text([{"type": "text", "text": "hi"}, image], {}, "gemini")

    async def test_gemini_prompt_attachments(self):
        s = agent.Session("gemini")
        seen = {}

        async def fake_call(op, *args, text=None, timeout=120):
            if op == "send-message":
                paths = args[args.index("--files") + 1 : args.index("--wait-seconds")]
                seen["dir"] = str(Path(paths[0]).parent)
                seen["paths"] = list(paths)
                seen["files"] = [
                    (os.stat(p).st_mode & 0o777, Path(p).read_bytes()) for p in paths
                ]
                seen["dir_mode"] = os.stat(seen["dir"]).st_mode & 0o777
            return dict(GEMINI_REPLY)

        s.call = AsyncMock(side_effect=fake_call)
        await s.prompt(
            1,
            [
                {"type": "text", "text": "Compare these screenshots."},
                {"type": "image", "data": PNG, "mimeType": "image/png"},
                {"type": "image", "data": JPEG, "mimeType": "image/jpeg"},
                {"type": "text", "text": "local runtime instructions"},
            ],
        )
        self.assertEqual(
            seen["paths"],
            [
                str(Path(seen["dir"]) / "image-01.png"),
                str(Path(seen["dir"]) / "image-02.jpg"),
            ],
        )
        self.assertEqual(
            seen["files"], [(0o600, b"\x89PNG fake"), (0o600, b"\xff\xd8 fake")]
        )
        self.assertEqual(seen["dir_mode"], 0o700)
        self.assertIn("Compare these screenshots.", s.call.call_args.kwargs["text"])
        self.assertNotIn("runtime instructions", s.call.call_args.kwargs["text"])
        args = s.call.call_args.args
        self.assertEqual(
            args[args.index("--files") + 1 : args.index("--wait-seconds")],
            tuple(seen["paths"]),
        )
        self.assertFalse(Path(seen["dir"]).exists())
        self.emit.assert_called_with(id=1, result={"stopReason": "end_turn"})

    async def test_gemini_image_only_prompt(self):
        s = agent.Session("gemini")
        s.call = AsyncMock(return_value=dict(GEMINI_REPLY))
        await s.prompt(1, [{"type": "image", "data": PNG, "mimeType": "image/png"}])
        self.assertIn(agent.IMAGE_PROMPT, s.call.call_args.kwargs["text"])
        self.assertIn("--files", s.call.call_args.args)
        s.call = AsyncMock(return_value=dict(GEMINI_REPLY))
        await s.prompt(
            2,
            [
                {"type": "text", "text": "   "},
                {"type": "image", "data": JPEG, "mimeType": "image/jpeg"},
            ],
        )
        self.assertIn(agent.IMAGE_PROMPT, s.call.call_args.kwargs["text"])
        self.emit.assert_called_with(id=2, result={"stopReason": "end_turn"})

    async def test_gemini_attachment_cleanup_after_failure(self):
        s = agent.Session("gemini")
        seen = {}

        async def fail_call(op, *args, text=None, timeout=120):
            if op == "send-message":
                seen["dir"] = str(Path(args[args.index("--files") + 1]).parent)
            raise RuntimeError("delivery failed")

        s.call = AsyncMock(side_effect=fail_call)
        await s.prompt(
            1,
            [
                {"type": "text", "text": "hello"},
                {"type": "image", "data": PNG, "mimeType": "image/png"},
            ],
        )
        self.assertFalse(Path(seen["dir"]).exists())
        self.assertIn("error", self.emit.call_args.kwargs)

    async def test_gemini_attachment_cleanup_after_cancel(self):
        s = agent.Session("gemini")
        seen = {}

        async def hang(op, *args, text=None, timeout=120):
            if op == "send-message":
                seen["dir"] = str(Path(args[args.index("--files") + 1]).parent)
            await asyncio.sleep(60)

        s.call = AsyncMock(side_effect=hang)
        task = asyncio.create_task(
            s.prompt(
                7,
                [
                    {"type": "text", "text": "hello"},
                    {"type": "image", "data": PNG, "mimeType": "image/png"},
                ],
            )
        )
        await asyncio.sleep(0.05)
        self.assertIn("dir", seen)
        task.cancel()
        await task
        self.assertFalse(Path(seen["dir"]).exists())
        self.emit.assert_called_with(id=7, result={"stopReason": "cancelled"})

    async def test_gemini_files_flag(self):
        files = ("/tmp/opencode/a.png", "/tmp/opencode/b.jpg")
        s = agent.Session("gemini")
        s.set_config_option("mode", "chat")
        s.call = AsyncMock(
            return_value=dict(
                GEMINI_REPLY, Mode="chat", Status="Completed", Url="https://x"
            )
        )
        self.assertEqual(await s.gemini("look", files=files), "ok")
        args = s.call.call_args.args
        self.assertEqual(
            args[args.index("--files") + 1 : args.index("--wait-seconds")], files
        )
        s = agent.Session("gemini", s.id)
        s.call = AsyncMock(
            return_value=dict(
                GEMINI_REPLY, Mode="chat", Status="Completed", Url="https://x"
            )
        )
        self.assertEqual(await s.gemini("again", files=files), "ok")
        args = s.call.call_args.args
        self.assertEqual(args[args.index("--chat-id") + 1], "x")
        self.assertEqual(
            args[args.index("--files") + 1 : args.index("--wait-seconds")], files
        )
        s = agent.Session("gemini")
        s.state["model"] = "neon-orchestrator"
        s.call = AsyncMock(return_value=dict(GEMINI_REPLY))
        self.assertEqual(await s.gemini("do it", files=files), "ok")
        args = s.call.call_args.args
        self.assertEqual(args[args.index("--mode") + 1], "task")
        self.assertEqual(
            args[args.index("--files") + 1 : args.index("--wait-seconds")], files
        )
        self.assertTrue(
            s.call.call_args.kwargs["text"].startswith(agent.ORCHESTRATE)
        )

    async def test_non_gemini_prompt_rejects_images(self):
        for service in ("dots", "duet", "muse"):
            s = agent.Session(service)
            handler = AsyncMock(return_value="ok")
            setattr(s, service, handler)
            await s.prompt(
                1,
                [
                    {"type": "text", "text": "hello"},
                    {"type": "image", "data": PNG, "mimeType": "image/png"},
                ],
            )
            handler.assert_not_awaited()
            self.assertIn("error", self.emit.call_args.kwargs)

    async def test_same_task_after_restart(self):
        s = agent.Session("gemini")
        r = {
            "Sent": True,
            "ChatId": "x",
            "TurnId": "y",
            "Status": "Completed",
            "Reply": "42",
            "Model": "neon",
            "Mode": "task",
        }
        s.call = AsyncMock(return_value=r)
        self.assertEqual(await s.gemini("test"), "42")
        s = agent.Session("gemini", s.id)
        s.call = AsyncMock(return_value=r)
        self.assertEqual(await s.gemini("again"), "42")
        self.assertIn("--chat-id", s.call.call_args.args)
        self.assertIn("x", s.call.call_args.args)
        s.call = AsyncMock(return_value=dict(r, Model="carbon"))
        with self.assertRaises(RuntimeError):
            await s.gemini("wrong model")

    async def test_abort_changed_turn_without_resending(self):
        s = agent.Session("gemini")
        s.call = AsyncMock(
            side_effect=[
                {
                    "Sent": True,
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": "a",
                    "Status": "Running",
                },
                {"TurnId": "b", "Reply": "unrelated"},
            ]
        )
        with (
            patch.object(asyncio, "sleep", AsyncMock()),
            self.assertRaises(RuntimeError),
        ):
            await s.gemini("test")
        self.assertEqual(
            [c.args[0] for c in s.call.call_args_list], ["send-message", "get-task"]
        )

    async def test_gemini_poll_backoff(self):
        s = agent.Session("gemini")
        running = {
            "Sent": True,
            "ChatId": "x",
            "Mode": "task",
            "Model": "neon",
            "TurnId": "a",
            "Status": "Running",
        }
        done = dict(running, Status="Completed", Reply="ok")
        s.call = AsyncMock(side_effect=[running, running, running, running, running, done])
        sleep = AsyncMock()
        with (
            patch.object(asyncio, "sleep", sleep),
            patch.object(agent.random, "uniform", return_value=1.0),
        ):
            self.assertEqual(await s.gemini("test"), "ok")
        self.assertEqual(
            [c.args[0] for c in sleep.call_args_list], [10.0, 15.0, 20.0, 30.0, 30.0]
        )

    async def test_gemini_prompt_list_escape_match(self):
        s = agent.Session("gemini")
        prompt = "Intro\n- item 1\n* heading\n1. first"
        escaped = "Intro\n\u200b- item 1\n\u200b* heading\n\u200b1. first"
        s.call = AsyncMock(
            side_effect=[
                {
                    "Sent": True,
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": None,
                    "Status": "Sent",
                },
                {
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": "t1",
                    "Status": "Completed",
                    "Prompt": escaped,
                    "Reply": "done",
                },
            ]
        )
        with patch.object(asyncio, "sleep", AsyncMock()):
            self.assertEqual(await s.gemini(prompt), "done")

    async def test_gemini_task_retries_chat_not_found_before_first_turn(self):
        s = agent.Session("gemini")
        s.call = AsyncMock(
            side_effect=[
                {
                    "Sent": True,
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": None,
                    "Status": "Sent",
                },
                RuntimeError("cwire: ChatNotFound no chat x (delivery: unknown)"),
                RuntimeError("cwire: ChatNotFound no chat x (delivery: unknown)"),
                {
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": "t1",
                    "Status": "Completed",
                    "Prompt": "hello",
                    "Reply": "done",
                },
            ]
        )
        with patch.object(asyncio, "sleep", AsyncMock()):
            self.assertEqual(await s.gemini("hello"), "done")
        self.assertEqual(
            [c.args[0] for c in s.call.call_args_list],
            ["send-message", "get-task", "get-task", "get-task"],
        )

    async def test_gemini_task_stops_retrying_chat_not_found_after_limit(self):
        s = agent.Session("gemini")
        not_found = RuntimeError("cwire: ChatNotFound no chat x (delivery: unknown)")
        s.call = AsyncMock(
            side_effect=[
                {
                    "Sent": True,
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": None,
                    "Status": "Sent",
                },
                *([not_found] * (agent.GEMINI_CHAT_NOT_FOUND_RETRIES + 1)),
            ]
        )
        with (
            patch.object(asyncio, "sleep", AsyncMock()),
            self.assertRaisesRegex(RuntimeError, r"cwire: ChatNotFound no chat x"),
        ):
            await s.gemini("hello")
        self.assertEqual(
            [c.args[0] for c in s.call.call_args_list],
            ["send-message"] + ["get-task"] * (agent.GEMINI_CHAT_NOT_FOUND_RETRIES + 1),
        )

    async def test_gemini_task_does_not_retry_chat_not_found_once_turn_known(self):
        s = agent.Session("gemini")
        s.call = AsyncMock(
            side_effect=[
                {
                    "Sent": True,
                    "ChatId": "x",
                    "Mode": "task",
                    "Model": "neon",
                    "TurnId": "t1",
                    "Status": "Running",
                },
                RuntimeError("cwire: ChatNotFound no chat x (delivery: unknown)"),
            ]
        )
        with (
            patch.object(asyncio, "sleep", AsyncMock()),
            self.assertRaisesRegex(RuntimeError, r"cwire: ChatNotFound no chat x"),
        ):
            await s.gemini("hello")
        self.assertEqual(
            [c.args[0] for c in s.call.call_args_list],
            ["send-message", "get-task"],
        )

    async def test_run_reports_not_sent_when_sent_is_false(self):
        class FakeProc:
            returncode = 254

            async def communicate(self, _data):
                return (
                    json.dumps(
                        {
                            "Sent": False,
                            "Error": {"Code": "SendRejected", "Message": "mismatch"},
                        }
                    ).encode(),
                    b"",
                )

        with patch.object(
            asyncio, "create_subprocess_exec", AsyncMock(return_value=FakeProc())
        ):
            with self.assertRaisesRegex(
                RuntimeError, r"cwire: SendRejected mismatch \(delivery: not sent\)"
            ):
                await agent.run("cwire", "gemini", "send-message")

    async def test_native_delegation(self):
        s = agent.Session("gemini")
        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[
                    {
                        "structuredContent": {
                            "providers": [
                                {
                                    "providerInstanceId": "cwire_duet",
                                    "canRunChildTask": True,
                                }
                            ]
                        }
                    },
                    {"structuredContent": {"taskId": "test-1"}},
                ]
            ),
        ) as call:
            reply = await s.delegate(
                '{"delegate_task":[{"provider":"duet","task":"test"}]}'
            )
            self.assertIn("test-1", reply)
            self.assertEqual(
                [c.args[2] for c in call.call_args_list],
                ["orchestrator_capabilities", "delegate_task"],
            )
            target = json.loads(call.call_args.kwargs["data"])["target"]
            self.assertEqual(
                target, {"providerInstanceId": "cwire_duet", "model": "duet"}
            )
            for invalid in (
                '{"delegate_task":[{"provider":"bad provider","task":"ls"}]}',
                '{"delegate_task":[{"task":"x","role":"unknown"}]}',
                '{"delegate_task":[{"task":"x","isolation":"branch"}]}',
                '{"delegate_task":[{"task":"x","class":"unknown"}]}',
                '{"delegate_task":[{"task":"x","effort":"high"}]}',
                '{"delegate_task":[{"task":"x","class":"fable","model":"m"}]}',
                '{"delegate_task":[{"provider":"dots","class":"fable","task":"x"}]}',
                '{"delegate_task":[{"task":"x","options":{"effort":1}}]}',
                '{"delegate_task":[{"task":"x","extra":1}]}',
            ):
                with self.assertRaises(ValueError):
                    await s.delegate(invalid)
            self.assertEqual(call.await_count, 2)

    async def test_explicit_class_provider_and_model_delegation(self):
        s = agent.Session("gemini")
        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[
                    {
                        "target": {
                            "providerInstanceId": "claude_conao3",
                            "model": "claude-fable-5-2",
                            "options": {"effort": "high"},
                        }
                    },
                    {"structuredContent": {"taskId": "fable-1"}},
                ]
            ),
        ) as call:
            reply = await s.delegate(
                json.dumps(
                    {
                        "delegate_task": [
                            {
                                "class": "fable",
                                "effort": "high",
                                "role": "review",
                                "task": "Review design",
                            }
                        ]
                    }
                )
            )
            self.assertEqual(reply, "fable: fable-1")
            self.assertEqual(
                call.call_args_list[0].args,
                ("pick-model", "resolve", "fable", "--effort", "high"),
            )
            payload = json.loads(call.call_args_list[1].kwargs["data"])
            self.assertEqual(
                payload["target"],
                {
                    "providerInstanceId": "claude_conao3",
                    "model": "claude-fable-5-2",
                    "options": {"effort": "high"},
                },
            )

        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[
                    {
                        "structuredContent": {
                            "providers": [
                                {
                                    "providerInstanceId": "codex_agent001",
                                    "canRunChildTask": True,
                                    "models": [{"id": "gpt-6.3-astra"}],
                                }
                            ]
                        }
                    },
                    {
                        "evaluated": [
                            {
                                "provider": "claude_conao3",
                                "usable": True,
                                "target": {
                                    "providerInstanceId": "claude_conao3",
                                    "model": "claude-opus-5-6",
                                },
                            },
                            {
                                "provider": "codex_agent001",
                                "usable": True,
                                "target": {
                                    "providerInstanceId": "codex_agent001",
                                    "model": "gpt-6.3-astra",
                                    "options": {"reasoningEffort": "medium"},
                                },
                            },
                        ]
                    },
                    {"structuredContent": {"taskId": "codex-1"}},
                ]
            ),
        ) as call:
            reply = await s.delegate(
                json.dumps(
                    {
                        "delegate_task": [
                            {"provider": "codex_agent001", "task": "Implement fix"},
                            {"provider": "shell", "task": "ls"},
                        ]
                    }
                )
            )
            self.assertEqual(reply, "codex_agent001: codex-1\nshell unavailable")
            self.assertEqual(call.await_count, 3)
            payload = json.loads(call.call_args_list[2].kwargs["data"])
            self.assertEqual(
                payload["target"],
                {
                    "providerInstanceId": "codex_agent001",
                    "model": "gpt-6.3-astra",
                    "options": {"reasoningEffort": "medium"},
                },
            )

        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[
                    {
                        "structuredContent": {
                            "providers": [
                                {
                                    "providerInstanceId": "codex_agent001",
                                    "canRunChildTask": True,
                                    "models": [{"id": "gpt-6.3-astra"}],
                                }
                            ]
                        }
                    },
                    {"structuredContent": {"taskId": "model-1"}},
                ]
            ),
        ) as call:
            reply = await s.delegate(
                json.dumps(
                    {
                        "delegate_task": [
                            {
                                "model": "gpt-6.3-astra",
                                "options": {"reasoningEffort": "high"},
                                "task": "Check edge cases",
                            }
                        ]
                    }
                )
            )
            self.assertEqual(reply, "gpt-6.3-astra: model-1")
            self.assertEqual(
                json.loads(call.call_args_list[0].kwargs["data"]),
                {"search": "gpt-6.3-astra"},
            )
            payload = json.loads(call.call_args_list[1].kwargs["data"])
            self.assertEqual(
                payload["target"],
                {
                    "providerInstanceId": "codex_agent001",
                    "model": "gpt-6.3-astra",
                    "options": {"reasoningEffort": "high"},
                },
            )

    async def test_auto_routed_delegation_omits_target_and_capabilities(self):
        s = agent.Session("gemini")
        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[
                    {"structuredContent": {"taskId": "auto-1", "link": "[Fix](t3://1)"}},
                    {"structuredContent": {"taskId": "auto-2"}},
                ]
            ),
        ) as call:
            reply = await s.delegate(
                json.dumps(
                    {
                        "delegate_task": [
                            {
                                "task": "Implement feature X",
                                "title": "Feature X",
                                "role": "implementation",
                                "isolation": "worktree",
                            },
                            {
                                "provider": "auto",
                                "task": "Review changes",
                                "role": "review",
                            },
                        ]
                    }
                )
            )
            self.assertIn("Feature X: [Fix](t3://1)", reply)
            self.assertIn("auto: auto-2", reply)
            self.assertEqual(
                [c.args[2] for c in call.call_args_list],
                ["delegate_task", "delegate_task"],
            )
            first_payload = json.loads(call.call_args_list[0].kwargs["data"])
            second_payload = json.loads(call.call_args_list[1].kwargs["data"])
            self.assertNotIn("target", first_payload)
            self.assertEqual(first_payload["title"], "Feature X")
            self.assertEqual(first_payload["role"], "implementation")
            self.assertEqual(first_payload["isolation"], "worktree")
            self.assertNotIn("target", second_payload)
            self.assertEqual(second_payload["role"], "review")

    async def test_gemini_receives_large_result_and_can_recover_last_notice(self):
        s = agent.Session("gemini")
        s.state.update(model="neon-orchestrator", chat="same")
        s.save()
        task = "node:delegated-task:command%3Amcp%3Atest"
        child = "thread:delegated-task:command%3Amcp%3Atest"
        notice = (
            f"Delegated task {task} in child thread {child} [completed]. "
            f"Use task_status with taskId {task} to read the result."
        )
        summary = "実測" * 4500 + "末尾"
        result = {
            "taskId": task,
            "childThreadId": child,
            "providerInstanceId": "cwire_duet",
            "status": "completed",
            "summary": summary,
            "other": "private",
        }
        for request in (notice, "委任結果を再取得"):
            s = agent.Session("gemini", s.id)
            s.call = AsyncMock(
                return_value={
                    "Prompt": agent.ORCHESTRATE + "\n\n" + notice,
                    "Status": "Completed",
                }
            )
            s.gemini = AsyncMock(return_value="done")
            with patch.object(
                agent, "run", AsyncMock(return_value={"structuredContent": result})
            ) as call:
                await s.prompt(1, [{"type": "text", "text": request}])
                call.assert_awaited_once()
                self.assertEqual(
                    call.call_args.args, ("t3", "acp-mcp-call", "task_status", "-")
                )
                self.assertEqual(
                    json.loads(call.call_args.kwargs["data"]), {"taskId": task}
                )
                self.assertTrue(call.call_args.kwargs["mcp"])
            self.assertEqual(s.call.await_count, int(request != notice))
            sent = s.gemini.call_args.args[0]
            self.assertIn(summary, sent)
            self.assertNotIn("private", sent)
            self.assertNotIn("Use task_status", sent)
            self.assertNotIn(summary, s.path.read_text())

    async def test_completion_batch_and_ordinary_text(self):
        a, b = "node:delegated-task:a", "node:delegated-task:b"
        notice = f"Delegated task {a} (title) in child thread t [completed]. Use task_status with taskId {a} to read the result."
        batch = f"Delegated tasks {a}, {b} reached terminal states. Use task_status with each taskId to read the results."
        s = agent.Session("gemini")
        s.state.update(model="neon-orchestrator", chat="same")
        s.gemini = AsyncMock(return_value="done")

        async def send(text):
            await s.prompt(1, [{"type": "text", "text": text}])

        with patch.object(agent, "run", AsyncMock()) as call:
            for text in (
                "Explain: " + notice,
                notice.replace("taskId " + a, "taskId " + b),
                f"Delegated task {a} [completed]:\ninline",
            ):
                await send(text)
                self.assertTrue(s.gemini.call_args.args[0].endswith(text))
            call.assert_not_awaited()
            call.side_effect = [
                {
                    "taskId": a,
                    "providerInstanceId": "claude_conao3",
                    "model": "claude-opus-5-6",
                    "status": "completed",
                    "summary": "answer " + a,
                },
                {
                    "taskId": b,
                    "providerInstanceId": "cwire_dots",
                    "status": "completed",
                    "summary": "answer " + b,
                },
            ]
            await send(batch)
            self.assertEqual(call.await_count, 2)
            sent_batch = s.gemini.call_args.args[0]
            self.assertIn("claude_conao3", sent_batch)
            self.assertIn("claude-opus-5-6", sent_batch)
            for t in (a, b):
                self.assertIn("answer " + t, sent_batch)
            s.gemini.reset_mock()
            call.side_effect = RuntimeError("failed")
            await send(notice)
            s.gemini.assert_not_awaited()
            self.assertIn("error", self.emit.call_args.kwargs)

    async def test_recovery_requires_a_completed_notification(self):
        s = agent.Session("gemini")
        s.state.update(model="neon-orchestrator", chat="same")
        s.call = AsyncMock(
            side_effect=[
                {"Status": "Running"},
                {"Status": "Completed", "Prompt": "unrelated"},
            ]
        )
        with patch.object(agent, "run", AsyncMock()) as call:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    await s.orchestration_request("委任結果を再取得")
            call.assert_not_awaited()
        self.assertEqual([c.args[0] for c in s.call.call_args_list], ["get-task"] * 2)

    async def test_cancel(self):
        s = agent.Session("muse")
        s.muse = lambda text: asyncio.sleep(60)
        s.active = asyncio.create_task(s.prompt(8, [{"type": "text", "text": "test"}]))
        await asyncio.sleep(0)
        s.active.cancel()
        await s.active
        self.emit.assert_called_with(id=8, result={"stopReason": "cancelled"})

    async def test_duet_waits_for_marker(self):
        s = agent.Session("duet")
        s.job = "example"
        s.call = AsyncMock(
            side_effect=[
                {"ChannelId": "chan", "MessageId": "msg", "Status": "Sent"},
                {"Status": "Completed", "Reply": "42\nDONE:example"},
            ]
        )
        with patch.object(agent, "check_credit"):
            self.assertEqual(await s.duet("test"), "42")
        self.assertIn("msg", s.call.call_args.args)

    async def test_eos_duet_balance(self):
        meter = {"used": 1, "limit": 3}
        data = {"items": {"duetDay": meter}}
        with (
            patch.object(agent, "HOST", "eos"),
            patch.object(agent, "run", AsyncMock(return_value=data)) as run,
        ):
            for age, used, error in [
                (0, 1, None),
                (1801, 1, None),
                (0, 3, None),
                (0, 1, "failed"),
            ]:
                meter.update(
                    time=datetime.datetime.fromtimestamp(
                        time.time() - age, datetime.UTC
                    ).isoformat(),
                    used=used,
                    error=error,
                )
                if age or used == 3 or error:
                    with self.assertRaises(RuntimeError):
                        await agent.check_credit()
                else:
                    await agent.check_credit()
            self.assertIn("conao-nixos-helios.", run.call_args.args[-1])

    async def test_muse(self):
        s = agent.Session("muse")
        result = {
            "ThreadId": "example",
            "Status": "Completed",
            "Replies": [{"Text": "ok"}],
        }
        for host in ("eos", "helios"):
            with (
                patch.object(agent, "HOST", host),
                patch.object(agent, "run", AsyncMock(return_value=result)) as run,
            ):
                self.assertEqual(await s.muse("test"), "ok")
                self.assertEqual(s.state["chat"], "example")
                self.assertEqual(
                    run.call_args.args[:3], ("cwire", "muse", "send-message")
                )
                self.assertEqual(run.call_args.kwargs["data"], f"[{host}] test")

    def test_dots_sender_note_boundaries(self):
        def request(text, service="dots"):
            return agent.request_text([{"type": "text", "text": text}], {}, service)

        note = agent.T3_TOOL_NOTE
        for text in (
            "plain",
            "quote: " + note,
            note + " inline",
            "[T3 Code: other]\n\nask",
        ):
            self.assertEqual(request(text), text)
        self.assertEqual(request(note + "\n\nask", "gemini"), note + "\n\nask")
        with self.assertRaises(ValueError):
            request(note)

    async def test_startup_and_followup(self):
        for service in ("gemini", "muse"):
            s = agent.Session(service)
            handler = AsyncMock(
                return_value={
                    "gemini": dict(
                        Sent=True,
                        ChatId="g",
                        Status="Completed",
                        Reply="ok",
                        Model="neon",
                        Mode="task",
                    ),
                    "muse": dict(
                        ThreadId="m", Status="Completed", Replies=[{"Text": "ok"}]
                    ),
                }[service]
            )
            s.call = handler
            for i in range(2):
                await s.prompt(i, [{"type": "text", "text": "こんにちは"}])
            first, second = [
                call.kwargs.get("text", call.args[0]) for call in handler.call_args_list
            ]
            self.assertIn('memory_read(path="personal/AGENTS.md")', first)
            self.assertNotIn("MEMORY-personal.md", first)
            self.assertNotIn("personal/AGENTS.md", second)
            self.assertTrue(agent.Session(service, s.id).startup)
        for text in ("記憶を読んで", "覚えて", "@Sanmemory", "memory_read"):
            prompt = await agent.provider_request("gemini", text, False)
            self.assertEqual(prompt.count("@Sanmemory"), 1)
            self.assertNotIn(agent.CONTEXTFORGE, prompt)
            self.assertTrue(prompt.endswith(text))
        prompt = await agent.provider_request(
            "gemini", "こんにちは", True, cwd="/home/conao/agent-hub"
        )
        self.assertIn(agent.CONTEXTFORGE, prompt)
        self.assertIn(f"host {agent.HOST}, cwd /home/conao/agent-hub", prompt)
        self.assertIn("shell-helios", prompt)
        self.assertIn("sellaite-helios", prompt)
        self.assertIn("t3code-helios", prompt)
        self.assertIn(agent.CONTEXTFORGE, agent.ORCHESTRATE)
        self.assertIn("Proactively delegate", agent.ORCHESTRATE)
        self.assertIn("Omit routing\noverrides by default", agent.ORCHESTRATE)
        self.assertIn('{"delegate_task":[', agent.ORCHESTRATE)

    async def test_delegation_scope(self):
        with patch.object(agent, "run", AsyncMock(return_value=RULES)):
            for service in ("dots", "duet"):
                prompt = await agent.provider_request(service, "hi", True)
                self.assertEqual(prompt, "use your VM\n\nhi")
        for invalid in (
            {"truncated": True},
            {"path": "other"},
            {"content": RULES["content"] * 2},
            {"content": RULES["content"].replace("use your VM", "x\nprivate")},
            {"content": "private"},
        ):
            with self.assertRaises(ValueError):
                agent.delegation_rules(RULES | invalid)

    async def test_dots(self):
        s = agent.Session("dots")
        s.job = "example"
        s.call = AsyncMock(
            side_effect=[{"JobId": "test"}, {"Status": "Completed", "Reply": "ok"}]
        )
        with patch.object(
            agent,
            "run",
            AsyncMock(
                side_effect=[RULES, {"model": "test", "reasoning_effort": "test"}]
            ),
        ):
            text = (
                "<t3_code_instructions>\ninteraction mode: Plan\n</t3_code_instructions>\n\n"
                "<user_request>\n[T3 Code: this message came through T3 Code's tools, "
                "not from the user typing in this chat.]\n\n18 + 24\n</user_request>"
            )
            await s.prompt(1, [{"type": "text", "text": text}])
        sent = s.call.call_args_list[0].kwargs["text"]
        self.assertIn("委任元エージェント", sent)
        self.assertNotIn("T3 Code", sent)
        self.assertIn("use your VM", sent)
        self.assertTrue(sent.endswith("Plan only. Do not modify anything.\n18 + 24"))
        self.assertIn("test", s.call.call_args.args)
        self.emit.assert_called_with(id=1, result={"stopReason": "end_turn"})


if __name__ == "__main__":
    unittest.main()
