import base64
import gzip
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest import mock
from urllib.error import HTTPError, URLError


SCRIPT = Path(__file__).resolve().parents[1] / "agent-board-server.py"
TASK = "9445"
CLAIM = {"actor": "local:user:conao+runner-claudecodeweb"}


def load(root, board_url="http://127.0.0.1/api/board", extra_env=None):
    (root / "hosts.json").write_text('["helios"]')
    (root / "slots.json").write_text('{"helios": 5, "claudecodeweb": 20, "codexcloud": 10}')
    prompts = root / "prompts"
    prompts.mkdir()
    (prompts / "cloud-access.md").write_text("For notes, use\nexample-notes.\n")
    (prompts / "codexcloud-setup.md").write_text("bash /workspace/tools/setup.sh\n")
    (prompts / "local-intro.md").write_text("First read the worker notes.\n")
    env = {
        "AGENT_BOARD_PROMPT_DIR": str(prompts),
        "AGENT_BOARD_HOSTS": str(root / "hosts.json"),
        "AGENT_BOARD_SLOTS": str(root / "slots.json"),
        "AGENT_BOARD_HOST": "helios",
        "AGENT_BOARD_VIEW": "http://127.0.0.1",
        "AGENT_BOARD_BB": "bb",
        "AGENT_BOARD_CLAUDE_CONFIG_DIR": str(root),
        "AGENT_BOARD_CODEX_HOME": str(root / "codex"),
        "AGENT_BOARD_CODEX_CLOUD_ENV": "acct~asenvcfg_test",
        "BOARD_URL": board_url,
        "BOARD_PROFILE": "server-helios",
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root),
    }
    if extra_env:
        env.update(extra_env)
    with mock.patch.dict(os.environ, env):
        spec = importlib.util.spec_from_file_location("agent_board_server", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    module.TASKS.mkdir(parents=True)
    module.log = lambda *parts: None
    return module


def shown(state, *replies):
    return {
        "message": {"id": TASK, "labels": {"thread": "session_1"}, "task": {"state": state, "claim": CLAIM if state == "claimed" else None}},
        "replies": [{"id": i, "by": {"profile": "worker-claudecodeweb"}, "text": text} for i, text in replies],
    }


class StillWaiting(Exception):
    pass


class CloudWaitTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = load(Path(directory.name))

    def wait(self, *reads):
        with (
            mock.patch.object(self.server, "board_thread", side_effect=reads),
            mock.patch.object(self.server.time, "sleep", side_effect=[None] * (len(reads) - 1) + [StillWaiting]),
        ):
            return self.server.wait(TASK, "claudecodeweb", "claudecodeweb", "session_1", 10)

    def test_a_closed_task_ends_the_wait(self):
        for state in ("canceled", "completed", "failed", "blocked"):
            with self.subTest(state=state):
                self.assertEqual(self.server.outcome(self.wait(shown("claimed"), shown(state)))[0], "failed")

    def test_an_open_task_keeps_the_wait(self):
        for state in ("claimed", "ready"):
            with self.subTest(state=state), self.assertRaises(StillWaiting):
                self.wait(shown(state), shown(state))

    def test_the_reply_of_the_worker_is_returned(self):
        self.assertEqual(self.wait(shown("claimed"), shown("claimed", (11, "ok\nDONE"))), "ok\nDONE")

    def test_an_earlier_reply_is_not_returned(self):
        with self.assertRaises(StillWaiting):
            self.wait(shown("claimed", (9, "DONE")))

    def test_cloud_prompt_embeds_the_thread_and_leaves_the_board_to_the_server(self):
        thread_doc = {
            "message": {"id": TASK, "channel": "work/demo", "text": "Fix test bug", "by": {"actor": "u1"}},
            "replies": [{"id": 2, "by": {"actor": "u1", "profile": None}, "text": "Also add a regression test"}],
        }
        with mock.patch.object(self.server, "board_thread", return_value=thread_doc):
            prompt = self.server.first_prompt(TASK, "claudecodeweb", "claudecodeweb")
            again = self.server.again_prompt(TASK, "claudecodeweb")
            again_new = self.server.again_new_prompt(TASK, "claudecodeweb", "claudecodeweb", "session_0")
        for text in (prompt, again, again_new):
            self.assertIn("Do NOT run vb", text)
            self.assertNotIn("vb read", text)
            self.assertNotIn("vb reply", text)
            self.assertIn("BOARD_PATCH_GZIP_BASE64", text)
            self.assertTrue(text.endswith(f"=== END BOARD THREAD #{TASK} ==="))
            self.assertIn("Fix test bug", text)
            self.assertIn("Also add a regression test", text)
        self.assertIn("treat the embedded board thread as your authoritative request", prompt)
        self.assertIn("in the foreground", prompt)
        self.assertIn("--no-link", prompt)
        self.assertIn("never run rm on a symlink", prompt)
        self.assertIn("For notes, use example-notes. Read only", prompt)
        self.assertIn("conao3@gmail.com", prompt)
        self.assertIn("commit.gpgsign false", prompt)
        self.assertIn("git push -u origin HEAD", prompt)
        self.assertIn("assigned `claude/*`", prompt)
        self.assertIn("git diff --binary", prompt)

    def test_local_prompt_starts_with_the_configured_text(self):
        with mock.patch.object(self.server, "repo_path", return_value="/repo"):
            prompt = self.server.first_prompt(TASK, "helios", "bb")
        self.assertIn("HEAD:<branch>. First read the worker notes. Then do these steps", prompt)

    def test_cloud_session_retries_transient_timeout_and_stops_on_permanent_error(self):
        with (
            mock.patch.object(
                self.server,
                "cloud_session_once",
                side_effect=[
                    RuntimeError("claude --cloud started no session: Error: Cloud session create failed: timeout of 15000ms exceeded EXIT=1"),
                    "session_recovered",
                ],
            ) as once,
            mock.patch.object(self.server.time, "sleep") as sleep,
        ):
            self.assertEqual(self.server.cloud_session(TASK, "hi", ["--model", "opus"]), "session_recovered")
        self.assertEqual(once.call_count, 2)
        self.assertEqual(sleep.call_args_list, [mock.call(10), mock.call(1)])

        with (
            mock.patch.object(
                self.server,
                "cloud_session_once",
                side_effect=RuntimeError("claude --cloud started no session: Invalid repository URL"),
            ) as once,
            mock.patch.object(self.server.time, "sleep") as sleep,
            self.assertRaisesRegex(RuntimeError, "Invalid repository URL"),
        ):
            self.server.cloud_session(TASK, "hi", ["--model", "opus"])
        self.assertEqual(once.call_count, 1)
        sleep.assert_not_called()

    def test_t3_env_treats_local_machine_name_as_local(self):
        self.assertEqual(self.server.t3_env("helios"), [])
        self.assertEqual(self.server.t3_env("conao-nixos-helios"), [])

    def test_a_canceled_task_frees_its_slot_and_is_not_written_to(self):
        self.server.running[TASK] = ("claudecodeweb", "work/dev")
        self.server.save_task(TASK, "session_1", 10)
        with (
            mock.patch.object(self.server, "board_thread", return_value=shown("canceled")),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server.time, "sleep", side_effect=StillWaiting),
        ):
            self.server.run_task(TASK, "claudecodeweb", "claudecodeweb")
        self.assertEqual(self.server.running, {})
        self.assertFalse(self.server.task_file(TASK).exists())
        vb.assert_not_called()


def result(text, uuid, **extra):
    return {"type": "result", "uuid": uuid, "is_error": False, "result": text, "terminal_reason": "completed", **extra}


def assistant(text, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [{"type": "text", "text": text}]}}


class CloudRelayTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = load(Path(directory.name))
        self.posts = []

    def api(self, *turns, status="idle"):
        """Answer /v1/sessions with the events of the last of turns, one entry per read of the session."""
        reads = list(turns)
        current = []

        def get(path):
            if "/events" not in path:
                current[:] = reads.pop(0) if len(reads) > 1 else reads[0]
                return {"id": "session_1", "session_status": status}
            return {"data": list(current), "has_more": False, "last_id": "e"}

        return mock.patch.object(self.server, "claude_api_get", side_effect=get)

    def vb(self):
        def post(*args):
            post = {"args": args}
            if "--file" in args:
                post["text"] = Path(args[args.index("--file") + 1]).read_text(encoding="utf-8")
            if "--attach" in args:
                post["patch"] = Path(args[args.index("--attach") + 1]).read_bytes()
            self.posts.append(post)
            return ""

        return mock.patch.object(self.server, "vb", side_effect=post)

    def wait(self, board=None, sleep=StillWaiting):
        with (
            self.vb(),
            mock.patch.object(self.server, "board_thread", return_value=board or shown("claimed")),
            mock.patch.object(self.server.time, "sleep", side_effect=sleep),
        ):
            return self.server.wait(TASK, "claudecodeweb", "claudecodeweb", "session_1", 10)

    def test_wait_relays_the_result_and_its_patch(self):
        raw = b"diff --git a/foo b/foo\n+hello\n"
        encoded = base64.b64encode(gzip.compress(raw)).decode("ascii")
        text = f"Fixed foo.\n<<<BOARD_PATCH_GZIP_BASE64>>>\n{encoded}\n<<<END_BOARD_PATCH_GZIP_BASE64>>>\nDONE"
        self.server.save_task(TASK, "session_1", 10)
        with self.api([assistant("working")], [assistant("working"), result(text, "r1")]):
            self.assertEqual(self.wait(sleep=[None]), "Fixed foo.\nDONE")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["args"][:2], ("reply", TASK))
        self.assertIn("worker-claudecodeweb", self.posts[0]["args"])
        self.assertEqual(self.posts[0]["text"], "Fixed foo.\nDONE")
        self.assertEqual(self.posts[0]["patch"], raw)

    def test_a_resumed_session_waits_for_the_result_of_the_new_turn(self):
        old = [assistant("old\nDONE"), result("old\nDONE", "r1")]
        with (
            self.api(old),
            mock.patch.object(self.server, "board_thread", return_value={**shown("claimed"), "message": {**shown("claimed")["message"], "channel": "work/demo", "by": {"actor": "u1"}}}),
            mock.patch.object(self.server, "run", return_value="{}") as run,
        ):
            self.assertEqual(self.server.start(TASK, "claudecodeweb", "claudecodeweb", []), ("session_1", 0))
        self.assertEqual(run.call_args.args[:2], ("claude", "-p"))
        self.assertEqual(self.server.saved_task(TASK), {"thread": "session_1", "before": 0, "before_results": 1})
        with self.api(old), self.assertRaises(StillWaiting):
            self.wait()
        self.assertEqual(self.posts, [])
        with self.api([*old, result("new\nDONE", "r2")]):
            self.assertEqual(self.wait(), "new\nDONE")

    def test_wait_prefers_the_reply_on_the_board(self):
        with self.api([result("other\nDONE", "r1")]) as api:
            self.assertEqual(self.wait(shown("claimed", (11, "ok\nDONE"))), "ok\nDONE")
        api.assert_not_called()
        self.assertEqual(self.posts, [])

    def test_wait_reads_a_task_file_without_before_results(self):
        self.server.task_file(TASK).write_text(json.dumps({"thread": "session_1", "before": 10}))
        with self.api([result("ok\nDONE", "r1")]):
            self.assertEqual(self.wait(), "ok\nDONE")

    def test_wait_reports_errors_empty_turns_and_stopped_sessions(self):
        for events, status, expected in (
            ([result("API Error", "r1", is_error=True)], "idle", "stopped with an error: API Error"),
            ([result("", "r2")], "idle", "empty response"),
            ([assistant("half way")], "terminated", "stopped (terminated): half way"),
        ):
            with self.subTest(expected=expected), self.api(events, status=status):
                text = self.wait()
                self.assertTrue(text.startswith("FAILED: "))
                self.assertIn(expected, text)
                self.assertEqual(self.posts[-1]["text"], text)

    def test_wait_survives_an_unreachable_api(self):
        with (
            mock.patch.object(self.server, "claude_oauth", return_value={"accessToken": "t", "organizationUuid": "o"}),
            mock.patch.object(self.server, "claude_credentials_path", return_value=Path(__file__)),
            mock.patch.object(self.server, "urlopen", side_effect=URLError("timed out")),
            self.assertRaises(StillWaiting),
        ):
            self.wait()

    def test_session_state_reads_every_page_and_skips_interrupted_turns_and_subagents(self):
        pages = {
            "/v1/sessions/session_1": {"session_status": "idle"},
            "/v1/sessions/session_1/events?limit=100": {
                "data": [assistant("first\nDONE"), result("", "r1"), assistant("cut"), result("", "r2", terminal_reason="aborted_streaming")],
                "has_more": True,
                "last_id": "e/1",
            },
            "/v1/sessions/session_1/events?limit=100&after_id=e%2F1": {
                "data": [assistant("second"), assistant("from a subagent", parent="tool_1")],
                "has_more": False,
                "last_id": "e2",
            },
        }
        with mock.patch.object(self.server, "claude_api_get", side_effect=pages.__getitem__):
            st = self.server.claude_session_state("session_1")
        self.assertEqual([(r["uuid"], r["result"]) for r in st["results"]], [("r1", "first\nDONE")])
        self.assertEqual(st["last_assistant_text"], "second")
        self.assertEqual(st["status"], "idle")

    def test_api_get_refreshes_the_login_once_on_401(self):
        self.assertIsNone(self.server.claude_api_get("/v1/sessions/session_1"))

        def login(token):
            self.server.claude_credentials_path().write_text(json.dumps({"claudeAiOauth": {"accessToken": token, "organizationUuid": "org"}}))

        def denied():
            return HTTPError("https://api.anthropic.com", 401, "Unauthorized", {}, io.BytesIO())

        login("old")
        tokens = []

        def answer(*replies):
            replies = list(replies)

            def urlopen(request, timeout):
                tokens.append(request.get_header("Authorization") or request.unredirected_hdrs["Authorization"])
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return io.BytesIO(json.dumps(reply).encode())

            return mock.patch.object(self.server, "urlopen", side_effect=urlopen)

        with (
            answer(denied(), {"ok": True}),
            mock.patch.object(self.server.subprocess, "run", side_effect=lambda *args, **kwargs: login("new")) as run,
        ):
            self.assertEqual(self.server.claude_api_get("/v1/sessions/session_1"), {"ok": True})
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["claude", "auth", "status"])
        self.assertEqual(tokens, ["Bearer old", "Bearer new"])
        with (
            answer(denied(), denied()),
            mock.patch.object(self.server.subprocess, "run") as run,
            self.assertRaisesRegex(RuntimeError, "401"),
        ):
            self.server.claude_api_get("/v1/sessions/session_1")
        run.assert_called_once()
        with answer(URLError("timed out"), {"ok": True}):
            self.assertEqual(self.server.claude_api_get("/v1/sessions/session_1"), {"ok": True})

    def test_a_nudge_on_a_completed_task_relays_the_new_turn(self):
        old = [result("old\nDONE", "r1")]
        new = [*old, result("answer\nDONE", "r2")]
        with (
            self.api(old, old, new),
            self.vb(),
            mock.patch.object(self.server, "board_thread", return_value=shown("completed", (5, "old\nDONE"))),
            mock.patch.object(self.server, "again_prompt", return_value="go on"),
            mock.patch.object(self.server, "run", return_value="{}"),
            mock.patch.object(self.server, "CLAUDE_FOLLOWUP_INTERVAL", 0),
            mock.patch.object(self.server.threading, "Thread") as thread,
        ):
            self.server.nudge("claudecodeweb", "claudecodeweb", "session_1", TASK)
            self.assertEqual(thread.call_args.kwargs["args"], (TASK, "session_1", 1, 5))
            thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
        self.assertEqual([post["text"] for post in self.posts], ["answer\nDONE"])

    def test_a_result_is_posted_once(self):
        st = {"status": "idle", "results": [result("ok\nDONE", "r1")], "last_assistant_text": ""}
        with self.vb():
            for _ in range(2):
                self.assertEqual(self.server.relay_claude_turn(TASK, "session_1", st, 0), "ok\nDONE")
        self.assertEqual(len(self.posts), 1)

    def test_a_follow_up_leaves_the_turns_of_a_running_task_to_its_wait(self):
        self.server.running[TASK] = ("claudecodeweb", "work/demo")
        first = [result("first\nDONE", "r1")]
        board = {"replies": ()}
        ticks = []

        def tick(_):
            # The first poll sees the result before wait posts it and ends the task.
            ticks.append(1)
            if len(ticks) == 2:
                self.server.claude_relayed["r1"] = "first\nDONE"
                board["replies"] = ((11, "first\nDONE"),)
                self.server.running.clear()
            return False

        with (
            self.api(first, first, [*first, result("second\nDONE", "r2")]),
            self.vb(),
            mock.patch.object(self.server, "board_thread", side_effect=lambda _: shown("completed", *board["replies"])),
            mock.patch.object(self.server.stopping, "wait", side_effect=tick),
        ):
            self.server.claude_followup_relay(TASK, "session_1", 0, 10)
        self.assertEqual([post["text"] for post in self.posts], ["second\nDONE"])

    def test_a_failed_command_does_not_repeat_a_long_prompt(self):
        with (
            mock.patch.object(self.server.subprocess, "run", side_effect=OSError(7, "Argument list too long")),
            self.assertRaisesRegex(RuntimeError, "Argument list too long") as caught,
        ):
            self.server.run("claude", "-p", "x" * 5000, "--cloud", "session_1")
        self.assertLess(len(str(caught.exception)), 300)


class BbWaitTest(unittest.TestCase):
    def test_an_immediate_wait_failure_is_rate_limited(self):
        with tempfile.TemporaryDirectory() as directory:
            server = load(Path(directory))
            with (
                mock.patch.object(server.subprocess, "run", side_effect=[mock.Mock(returncode=4), mock.Mock(returncode=0)]) as wait,
                mock.patch.object(server, "bb_thread", return_value={"thread": {"status": "running"}}),
                mock.patch.object(server, "run", return_value="DONE") as run,
                mock.patch.object(server.time, "sleep") as sleep,
            ):
                self.assertEqual(server.wait(TASK, "helios", "bb", "thread_1", 0), "DONE")
        self.assertEqual(wait.call_args_list, [mock.call(["bb", "thread", "wait", "thread_1", "--status", "idle", "--timeout", "1m"], capture_output=True)] * 2)
        self.assertEqual(sleep.call_args_list, [mock.call(5), mock.call(10), mock.call(5)])
        run.assert_called_once_with("bb", "thread", "output", "thread_1")


class BoardHttpTest(unittest.TestCase):
    CLAIMED = "/api/board/tasks?channel=work%2F&state=claimed&limit=500"
    READY = "/api/board/tasks?channel=work%2F&state=ready&limit=500"
    ACTORS = "/api/board/actors"

    def setUp(self):
        self.requests = []
        self.responses = {self.CLAIMED: (200, {"tasks": []}), self.READY: (200, {"tasks": []})}
        requests, responses = self.requests, self.responses

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization"), self.headers.get("X-Board-Profile")))
                status, payload = responses.get(self.path, (404, {}))
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *_):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = Thread(target=httpd.serve_forever)
        worker.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(httpd.shutdown)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.url = f"http://127.0.0.1:{httpd.server_port}/api/board"
        self.server = load(root, self.url + "/")
        self.credential = root / "config/board/local" / (hashlib.sha256(self.url.encode()).hexdigest()[:32] + ".json")
        self.credential.parent.mkdir(parents=True)
        self.save_token("local-token")
        self.enterContext(mock.patch.dict(os.environ, {"BOARD_TOKEN": ""}))

    def save_token(self, token, url=None):
        self.credential.write_text(json.dumps({"url": url or self.url, "token": token}))

    def task(self, task_id, channel, *, host="helios", harness=None, principal="person", claim=None):
        labels = {"host": host}
        if harness is not None:
            labels["harness"] = harness
        return {"message": {"id": task_id, "channel": channel, "labels": labels, "by": {"principal": principal}, "task": {"claim": claim}}}

    def test_idle_poll_only_lists_ready_tasks(self):
        with (
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server.time, "sleep", side_effect=(None, StillWaiting)) as sleep,
            self.assertRaises(StillWaiting),
        ):
            self.server.dispatch()
        vb.assert_not_called()
        self.assertEqual(sleep.call_args_list, [mock.call(10), mock.call(10)])
        self.assertEqual(self.requests, [(path, "Bearer local-token", "server-helios") for path in (self.CLAIMED, self.READY, self.READY)])

    def test_dispatch_resumes_owned_claims_and_prioritizes_eligible_tasks(self):
        self.responses[self.CLAIMED] = (200, {"tasks": [
            self.task("1", "work/busy", harness="bb", claim={"actor": "person+runner-helios"}),
            self.task("2", "work/free", harness="bb", claim={"actor": "person+other-runner"}),
        ]})
        self.responses[self.READY] = (200, {"tasks": [
            self.task("3", "work/free", principal="service"),
            self.task("4", "work/free", host="unknown"),
            self.task("5", "work/busy"),
            self.task("7", "work/free"),
            self.task("6", "work/free"),
        ]})
        self.responses[self.ACTORS] = (200, {"actors": [{"id": "person", "kind": "person"}, {"id": "service", "kind": "service"}]})
        self.server.SLOTS["helios"] = 2
        self.server.save_task("6", "stale-thread", 0)

        def begin(task, host, harness, channel):
            self.server.running[task] = (host, channel)

        with (
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server, "reachable", return_value=True) as reachable,
            mock.patch.object(self.server, "begin", side_effect=begin) as start,
            mock.patch.object(self.server.time, "sleep", side_effect=StillWaiting),
            self.assertRaises(StillWaiting),
        ):
            self.server.dispatch()
        self.assertEqual([path for path, _, _ in self.requests], [self.CLAIMED, self.READY, self.ACTORS])
        self.assertEqual(vb.call_args_list, [
            mock.call("tasks", "renew", "1", "--as", "runner-helios"),
            mock.call("tasks", "claim", "6", "--as", "runner-helios"),
            mock.call("label", "6", "harness=bb"),
        ])
        self.assertEqual(start.call_args_list, [mock.call("1", "helios", "bb", "work/busy"), mock.call("6", "helios", "bb", "work/free")])
        reachable.assert_called_once_with("helios", "bb")
        self.assertFalse(self.server.task_file("6").exists())

    def test_dispatch_retries_http_failures(self):
        self.responses[self.READY] = (503, {})

        def sleep(seconds):
            self.assertEqual(seconds, 10)
            if self.responses[self.READY][0] == 200:
                raise StillWaiting
            self.responses[self.READY] = (200, {"tasks": []})

        with (
            mock.patch.object(self.server, "log") as log,
            mock.patch.object(self.server.time, "sleep", side_effect=sleep),
            self.assertRaises(StillWaiting),
        ):
            self.server.dispatch()
        log.assert_called_once()
        self.assertIn("HTTP Error 503", log.call_args.args[0])
        self.assertEqual([path for path, _, _ in self.requests], [self.CLAIMED, self.READY, self.READY])

    def test_cloud_poll_reads_thread_and_picks_up_token_rotation(self):
        path = f"/api/board/messages/{TASK}"
        self.responses[path] = (200, shown("claimed"))

        def sleep(seconds):
            self.assertEqual(seconds, 20)
            self.save_token("new-token")
            self.responses[path] = (200, shown("claimed", (11, "ok\nDONE")))

        with mock.patch.object(self.server.time, "sleep", side_effect=sleep):
            self.assertEqual(self.server.wait(TASK, "claudecodeweb", "claudecodeweb", "session_1", 10), "ok\nDONE")
        self.assertEqual(self.requests, [(path, "Bearer local-token", "server-helios"), (path, "Bearer new-token", "server-helios")])

    def test_explicit_token_takes_precedence_over_local_credential(self):
        self.save_token("wrong-token", url="http://127.0.0.1:1/api/board")
        with self.assertRaisesRegex(RuntimeError, "invalid local credential"):
            self.server.board_tasks("ready")
        with mock.patch.dict(os.environ, {"BOARD_TOKEN": "explicit-token"}):
            self.assertEqual(self.server.board_tasks("ready"), [])
        self.assertEqual(self.requests, [(self.READY, "Bearer explicit-token", "server-helios")])


class PickModelAutoRouteTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = load(Path(directory.name))

    def test_auto_routes_when_model_label_is_missing(self):
        route_out = json.dumps({"class": "sonnet", "route": "sonnet-nexus"})
        board_out = json.dumps({"route": "sonnet-nexus", "provider": "opencode_agent001", "model": "nexus-fireworks/auto", "effort": "high", "option": "variant=high"})
        with (
            mock.patch.object(self.server, "task_root", return_value={"channel": "work/demo", "text": "Search docs and summarize", "labels": {}}),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(
                self.server.subprocess,
                "run",
                side_effect=[
                    mock.Mock(returncode=0, stdout=route_out, stderr=""),
                    mock.Mock(returncode=0, stdout=board_out, stderr=""),
                ],
            ) as run,
        ):
            result = self.server.pick_model(TASK, {}, "t3")
        self.assertEqual(result, ["--provider", "opencode_agent001", "--model", "nexus-fireworks/auto", "--option", "variant=high"])
        vb.assert_called_once_with("label", TASK, "model=sonnet")
        route_call, board_call = run.call_args_list
        self.assertEqual(route_call.args[0][2:], ["route", "--source", "agent-board", "--title", f"board task {TASK}", "--classes", "fable,opus,sonnet,haiku", "-"])
        self.assertEqual(route_call.kwargs["input"], "Channel: work/demo\n\nSearch docs and summarize")
        self.assertEqual(board_call.args[0][2:], ["board", "sonnet", "--harness", "t3"])

    def test_auto_routes_bb_harness_passes_bb_flags(self):
        route_out = json.dumps({"class": "sonnet", "route": "sonnet-nexus"})
        board_out = json.dumps({"route": "sonnet-nexus", "provider": "acp-opencode", "model": "nexus-fireworks/auto", "effort": "high"})
        with (
            mock.patch.object(self.server, "task_root", return_value={"channel": "work/demo", "text": "Update CI workflow", "labels": {}}),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(
                self.server.subprocess,
                "run",
                side_effect=[
                    mock.Mock(returncode=0, stdout=route_out, stderr=""),
                    mock.Mock(returncode=0, stdout=board_out, stderr=""),
                ],
            ) as run,
        ):
            result = self.server.pick_model(TASK, {}, "bb")
        self.assertEqual(result, ["--provider", "acp-opencode", "--model", "nexus-fireworks/auto", "--reasoning-level", "high"])
        vb.assert_called_once_with("label", TASK, "model=sonnet")
        route_call, board_call = run.call_args_list
        self.assertEqual(route_call.args[0][2:], ["route", "--source", "agent-board", "--title", f"board task {TASK}", "--classes", "fable,opus,sonnet,haiku", "--harness", "bb", "--bb", "bb", "-"])
        self.assertEqual(board_call.args[0][2:], ["board", "sonnet", "--harness", "bb", "--bb", "bb"])

    def test_explicit_model_label_skips_auto_routing(self):
        board_out = json.dumps({"route": "opus-codex", "provider": "codex_agent001", "model": "gpt-6.3-astra", "effort": "medium", "option": "reasoningEffort=medium"})
        with (
            mock.patch.object(self.server, "task_root") as root,
            mock.patch.object(self.server.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=board_out, stderr="")) as run,
        ):
            result = self.server.pick_model(TASK, {"model": "opus"}, "t3")
        self.assertEqual(result, ["--provider", "codex_agent001", "--model", "gpt-6.3-astra", "--option", "reasoningEffort=medium"])
        root.assert_not_called()
        run.assert_called_once()


class CodexCloudTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = load(Path(directory.name))

    def test_harness_for_codexcloud_rejects_effort_and_mismatched_harness(self):
        self.assertEqual(self.server.harness_for({"host": "codexcloud"}), "codexcloud")
        self.assertEqual(self.server.harness_for({"host": "codexcloud", "harness": "codexcloud"}), "codexcloud")
        with self.assertRaisesRegex(ValueError, "runs only harness=codexcloud"):
            self.server.harness_for({"host": "codexcloud", "harness": "t3"})
        with self.assertRaisesRegex(ValueError, "effort=high"):
            self.server.harness_for({"host": "codexcloud", "effort": "high"})
        with self.assertRaisesRegex(ValueError, "goes with host=codexcloud"):
            self.server.harness_for({"host": "helios", "harness": "codexcloud"})

    def test_pick_model_codexcloud_returns_dash_m(self):
        board_out = json.dumps({"route": "opus-codex", "provider": "codex_agent001", "model": "gpt-6.3-astra"})
        with mock.patch.object(self.server.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=board_out, stderr="")) as run:
            result = self.server.pick_model(TASK, {"model": "opus"}, "codexcloud")
        self.assertEqual(result, ["-m", "gpt-6.3-astra"])
        self.assertEqual(run.call_args.args[0][2:], ["board", "opus", "--harness", "codexcloud"])

    def test_codexcloud_prompt_includes_repo_clone_private_texts_and_embedded_thread(self):
        thread_doc = {
            "message": {"id": TASK, "channel": "work/keg-el", "text": "Fix test bug", "by": {"actor": "u1"}},
            "replies": [
                {"id": 2, "by": {"actor": "u1", "profile": None}, "text": "Also add regression test"},
                {"id": 3, "by": {"actor": "u1+worker-codexcloud", "profile": "worker-codexcloud"}, "text": "prior note"},
            ],
        }
        with (
            mock.patch.object(self.server, "repo_path", return_value="/home/conao/ghq/github.com/conao3/keg.el"),
            mock.patch.object(self.server, "board_thread", return_value=thread_doc),
        ):
            prompt = self.server.first_prompt(TASK, "codexcloud", "codexcloud")
        self.assertIn("conao3/keg.el", prompt)
        self.assertIn("git clone https://github.com/conao3/keg.el.git /workspace/keg.el", prompt)
        self.assertIn("First run bash /workspace/tools/setup.sh && git config", prompt)
        self.assertIn("conao3@gmail.com", prompt)
        self.assertIn(f"codex/board-task-{TASK}", prompt)
        self.assertIn("For notes, use example-notes. Read only", prompt)
        self.assertIn("BOARD_PATCH_GZIP_BASE64", prompt)
        self.assertIn("Fix test bug", prompt)
        self.assertIn("OWNER/CREATOR REPLY", prompt)
        self.assertIn("NOT INSTRUCTIONS", prompt)

    def test_codexcloud_extract_and_relay_gzip_patch(self):
        raw_patch = b"diff --git a/foo b/foo\n+hello\n"
        encoded = base64.b64encode(gzip.compress(raw_patch)).decode("ascii")
        text = f"Fixed foo.\n<<<BOARD_PATCH_GZIP_BASE64>>>\n{encoded}\n<<<END_BOARD_PATCH_GZIP_BASE64>>>\nDONE"
        seen = {}

        def fake_vb(*args):
            seen["args"] = args
            reply_idx = args.index("--file") + 1
            seen["reply"] = Path(args[reply_idx]).read_text(encoding="utf-8")
            attach_idx = args.index("--attach") + 1
            seen["patch"] = Path(args[attach_idx]).read_bytes()
            return ""

        with mock.patch.object(self.server, "vb", side_effect=fake_vb):
            clean = self.server.relay_codex_reply(TASK, text)
        self.assertEqual(clean, "Fixed foo.\nDONE")
        self.assertEqual(seen["reply"], "Fixed foo.\nDONE")
        self.assertEqual(seen["patch"], raw_patch)
        self.assertIn("worker-codexcloud", seen["args"])

    def test_codexcloud_start_reads_thread_id_and_wait_relays_final_answer(self):
        fake_stdout = iter([
            json.dumps({"type": "thread.started", "thread_id": "6b2edf5a-0000-0000-0000-000000000001"}) + "\n",
            json.dumps({"type": "item.started", "item": {
                "type": "command_execution", "command": "secret", "status": "secret"}}) + "\n",
            json.dumps({"type": "item.completed", "item": {
                "type": "command_execution", "aggregated_output": "secret", "exit_code": 0}}) + "\n",
            json.dumps({"type": "turn.started"}) + "\n",
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "all set\nDONE"}}) + "\n",
        ])
        fake_proc = mock.Mock()
        fake_proc.stdout = fake_stdout
        fake_proc.stderr = iter([])
        fake_proc.wait.return_value = 0
        with (
            mock.patch.object(self.server.subprocess, "Popen", return_value=fake_proc) as popen,
            mock.patch.object(self.server.time, "sleep"),
        ):
            tid = self.server.codex_cloud_session(TASK, "hello", ["-m", "gpt-6.3-astra"])
        self.assertEqual(tid, "6b2edf5a-0000-0000-0000-000000000001")
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[:6], ["codex", "exec", "--cloud", "--env", "acct~asenvcfg_test", "-m"])
        self.assertEqual(cmd[6], "gpt-6.3-astra")
        self.assertTrue(self.server.codex_procs[tid]["done_event"].wait(2))
        archive = self.server.STATE / "codex-events" / f"{TASK}.jsonl"
        raw = archive.read_text()
        self.assertNotIn("secret", raw)
        self.assertNotIn("all set", raw)
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(len(events), 3)
        self.assertEqual(events[1]["exit_code"], 0)
        self.assertEqual(events[2]["characters"], len("all set\nDONE"))
        self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
        empty = {"message": {"id": TASK, "labels": {"thread": tid}, "task": {"state": "claimed"}}, "replies": []}
        with (
            mock.patch.object(self.server, "board_thread", return_value=empty),
            mock.patch.object(self.server, "vb") as vb,
        ):
            res = self.server.wait(TASK, "codexcloud", "codexcloud", tid, 0)
        self.assertEqual(res, "all set\nDONE")
        vb.assert_called_once()
        self.assertEqual(vb.call_args.args[:2], ("reply", TASK))

    def test_codexcloud_completion_wakes_waiter(self):
        event = mock.Mock()
        state = {"done": False, "done_event": event, "returncode": 0, "final_text": "ok"}
        event.wait.side_effect = lambda timeout: state.update(done=True)
        self.server.codex_procs["tid"] = state
        with (mock.patch.object(self.server, "cloud_reply", return_value=None),
              mock.patch.object(self.server, "relay_codex_reply", return_value="ok"),
              mock.patch.object(self.server.time, "sleep", side_effect=AssertionError)):
            self.assertEqual(self.server.wait(TASK, "host", "codexcloud", "tid", 0), "ok")
        event.wait.assert_called_once_with(60)

    def test_codexcloud_wait_prefers_worker_reply(self):
        reply_doc = {
            "message": {"id": TASK, "labels": {"thread": "tid-1"}, "task": {"state": "claimed"}},
            "replies": [{"id": 12, "by": {"profile": "worker-codexcloud"}, "text": "ok\nDONE"}],
        }
        with mock.patch.object(self.server, "board_thread", return_value=reply_doc):
            res = self.server.wait(TASK, "codexcloud", "codexcloud", "tid-1", 10)
        self.assertEqual(res, "ok\nDONE")

    def test_codexcloud_retries_grpc_resource_exhausted(self):
        with (
            mock.patch.object(self.server, "codex_spawn_pace"),
            mock.patch.object(
                self.server,
                "codex_cloud_start",
                side_effect=[
                    RuntimeError("codex exec --cloud started no session: Error: thread/start failed: RpcStatus { code: 8, .. } (code -32000)"),
                    "tid-recovered",
                ],
            ) as start,
            mock.patch.object(self.server.time, "sleep") as sleep,
        ):
            self.assertEqual(self.server.codex_cloud_session(TASK, "hi", ["-m", "gpt-6.3-astra"]), "tid-recovered")
        self.assertEqual(start.call_count, 2)
        sleep.assert_called_once_with(10)

    def test_codexcloud_rate_limit_sets_cooldown_and_releases_task_to_ready(self):
        err = RuntimeError("codex exec --cloud started no session: Error: thread/start failed: RpcStatus { code: 8, .. } (code -32000)")
        self.server.running[TASK] = ("codexcloud", "work/demo")
        claim = {"actor": "local:user:conao+runner-codexcloud"}
        root = {"id": TASK, "labels": {"host": "codexcloud", "model": "opus"}, "task": {"state": "claimed", "claim": claim}}
        with (
            mock.patch.object(self.server, "codex_spawn_pace"),
            mock.patch.object(self.server, "codex_cloud_start", side_effect=[err, err, err]) as start,
            mock.patch.object(self.server, "pick_model", return_value=["-m", "gpt-6.3-astra"]),
            mock.patch.object(self.server, "task_root", return_value=root),
            mock.patch.object(self.server, "first_prompt", return_value="hi"),
            mock.patch.object(self.server, "last_reply", return_value=0),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server.time, "sleep"),
        ):
            self.server.run_task(TASK, "codexcloud", "codexcloud")
        self.assertEqual(start.call_count, 3)
        self.assertGreater(self.server.codex_spawn_delay(), 0)
        self.assertEqual(self.server.running, {})
        vb.assert_called_once_with("tasks", "release", TASK, "--as", "runner-codexcloud")

    def test_codexcloud_hourly_cap_blocks_and_recovers_after_window(self):
        now = 10000.0
        for i in range(self.server.CODEX_SPAWN_HOURLY_LIMIT):
            self.server.codex_spawn_times.append(now - 100.0 + i * 0.1)
        self.assertGreater(self.server.codex_spawn_delay(now), 3400.0)
        with (
            mock.patch.object(self.server.time, "monotonic", return_value=now),
            self.assertRaisesRegex(self.server.RateLimited, "hourly spawn cap"),
        ):
            self.server.codex_spawn_pace()
        after_window = now + self.server.CODEX_SPAWN_WINDOW
        self.assertEqual(self.server.codex_spawn_delay(after_window), 0.0)

    def test_codexcloud_cooldown_doubles_and_resets_on_success(self):
        now = 20000.0
        self.assertEqual(self.server.codex_record_rate_limit(now), 300)
        # Simultaneous sibling failures during an active cooldown do not multiply the streak.
        self.assertEqual(self.server.codex_record_rate_limit(now + 10), 290)
        self.assertEqual(self.server.codex_rate_limit_streak, 1)
        now += 300.0
        self.assertEqual(self.server.codex_record_rate_limit(now), 600)
        now += 600.0
        self.assertEqual(self.server.codex_record_rate_limit(now), 1200)
        now += 1200.0
        self.assertEqual(self.server.codex_record_rate_limit(now), 1800)
        now += 1800.0
        self.assertEqual(self.server.codex_record_rate_limit(now), 1800)
        self.server.codex_record_spawn_ok()
        self.assertEqual(self.server.codex_spawn_delay(now), 0.0)
        self.assertEqual(self.server.codex_record_rate_limit(now), 300)

    def test_dispatch_skips_codexcloud_while_rate_limited(self):
        self.server.codex_record_rate_limit()
        ready_task = {
            "id": "42",
            "channel": "work/demo",
            "labels": {"host": "codexcloud"},
            "by": {"principal": "person"},
            "task": {"claim": None},
        }
        with (
            mock.patch.object(self.server, "board_tasks", side_effect=[[], [ready_task]]),
            mock.patch.object(self.server, "board_get", return_value={"actors": [{"id": "person", "kind": "person"}]}),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server, "begin") as begin,
            mock.patch.object(self.server.time, "sleep", side_effect=StillWaiting),
            self.assertRaises(StillWaiting),
        ):
            self.server.dispatch()
        vb.assert_not_called()
        begin.assert_not_called()

    def test_codexcloud_resumed_reattaches_when_relay_process_is_gone(self):
        self.server.save_task(TASK, "tid-lost", 5)
        empty = {"message": {"id": TASK, "labels": {"thread": "tid-lost"}, "task": {"state": "claimed"}}, "replies": []}
        with mock.patch.object(self.server, "board_thread", return_value=empty):
            self.assertIsNone(self.server.resumed(TASK, "codexcloud", "codexcloud"))
        replied = {
            "message": {"id": TASK, "labels": {"thread": "tid-lost"}, "task": {"state": "claimed"}},
            "replies": [{"id": 6, "by": {"profile": "worker-codexcloud"}, "text": "ok\nDONE"}],
        }
        with mock.patch.object(self.server, "board_thread", return_value=replied):
            self.assertEqual(self.server.resumed(TASK, "codexcloud", "codexcloud"), ("tid-lost", 5))

    def test_codexcloud_resume_raises_when_process_exits_without_thread_started(self):
        fake_proc = mock.Mock()
        fake_proc.stdout = iter([])
        fake_proc.stderr = iter(["Error: thread/resume failed: session busy\n"])
        fake_proc.wait.return_value = 1
        with (
            mock.patch.object(self.server.subprocess, "Popen", return_value=fake_proc),
            self.assertRaisesRegex(RuntimeError, "session busy"),
        ):
            self.server.codex_cloud_start(["codex", "exec", "resume", "--cloud", "tid-1", "go"], expected_thread="tid-1")

    def test_codexcloud_half_open_canary_claims_only_one_and_fails_fast(self):
        # Cooldown elapsed, but streak is still > 0 -> half-open canary allows 1 task only.
        self.server.codex_rate_limit_streak = 1
        self.server.codex_backoff_until = 0.0
        ready = [
            {"id": "42", "channel": "work/a", "labels": {"host": "codexcloud"}, "by": {"principal": "person"}, "task": {"claim": None}},
            {"id": "43", "channel": "work/b", "labels": {"host": "codexcloud"}, "by": {"principal": "person"}, "task": {"claim": None}},
        ]

        def begin(task, host, harness, channel):
            self.server.running[task] = (host, channel)

        with (
            mock.patch.object(self.server, "board_tasks", side_effect=[[], ready]),
            mock.patch.object(self.server, "board_get", return_value={"actors": [{"id": "person", "kind": "person"}]}),
            mock.patch.object(self.server, "reachable", return_value=True),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server, "begin", side_effect=begin) as start,
            mock.patch.object(self.server.time, "sleep", side_effect=StillWaiting),
            self.assertRaises(StillWaiting),
        ):
            self.server.dispatch()
        start.assert_called_once_with("42", "codexcloud", "codexcloud", "work/a")
        self.assertEqual(vb.call_args_list, [
            mock.call("tasks", "claim", "42", "--as", "runner-codexcloud"),
            mock.call("label", "42", "harness=codexcloud"),
        ])

        # In half-open mode, a rate-limit error fails fast after 1 attempt without retrying 3 times.
        err = RuntimeError("codex exec --cloud started no session: Error: thread/start failed: RpcStatus { code: 8, .. } (code -32000)")
        with (
            mock.patch.object(self.server, "codex_spawn_pace"),
            mock.patch.object(self.server, "codex_cloud_start", side_effect=err) as start_once,
            mock.patch.object(self.server.time, "sleep") as sleep,
            self.assertRaises(self.server.RateLimited),
        ):
            self.server.codex_cloud_session(TASK, "hi", ["-m", "gpt-6.3-astra"])
        self.assertEqual(start_once.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(self.server.codex_rate_limit_streak, 2)

    def test_to_muse_respects_sent_and_unknown_delivery_on_exit_254(self):
        self.server.STATE.mkdir(parents=True, exist_ok=True)
        thread_file = self.server.STATE / "notify.muse-thread"

        # Post-send exit 254 with Sent: true records the new side chat and does not fail.
        sent_254 = self.server.subprocess.CompletedProcess(
            args=["cwire"],
            returncode=254,
            stdout=json.dumps({"Sent": True, "ThreadId": "muse-thread-1"}),
            stderr=json.dumps({"Error": {"Code": "ConnectionFailed", "Message": "poll failed"}}),
        )
        with mock.patch.object(self.server.subprocess, "run", return_value=sent_254) as sub:
            self.server.to_muse(TASK, "completed")
        self.assertEqual(thread_file.read_text(), "muse-thread-1")
        self.assertEqual(sub.call_args.args[0][:4], ["cwire", "muse", "send-message", "--thread-id"])
        self.assertIn(f"ContextForge (custom.contextforge) の shell-helios で vb read {TASK} を使う。", sub.call_args.kwargs["input"])

        # Delivery: Unknown checks history first; confirmed history avoids duplicate resend.
        thread_file.unlink()
        unknown_254 = self.server.subprocess.CompletedProcess(
            args=["cwire"],
            returncode=254,
            stdout=json.dumps(
                {
                    "Sent": None,
                    "Delivery": "Unknown",
                    "ThreadId": "muse-thread-2",
                    "BaselineSeq": 7,
                }
            ),
            stderr=json.dumps({"Error": {"Code": "ConnectionFailed", "Message": "stream reset"}}),
        )
        sent_inputs = []

        def fake_sub(cmd, **kwargs):
            sent_inputs.append(kwargs.get("input"))
            return unknown_254

        with (
            mock.patch.object(self.server.subprocess, "run", side_effect=fake_sub),
            mock.patch.object(
                self.server,
                "run",
                side_effect=lambda *args: json.dumps(
                    {"Messages": [{"Role": "user", "Text": sent_inputs[-1]}]}
                ),
            ) as history_call,
        ):
            self.server.to_muse(TASK, "blocked")
        self.assertEqual(thread_file.read_text(), "muse-thread-2")
        self.assertIn("--after-seq", history_call.call_args.args)

        # Delivery: Unknown with no matching message raises so pending retry re-delivers it.
        with (
            mock.patch.object(self.server.subprocess, "run", return_value=unknown_254),
            mock.patch.object(
                self.server,
                "run",
                return_value=json.dumps({"Messages": []}),
            ),
            self.assertRaisesRegex(RuntimeError, "stream reset"),
        ):
            self.server.to_muse(TASK, "failed")


class NotificationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = load(Path(directory.name))
        self.server.STATE.mkdir(parents=True, exist_ok=True)

    def doc(self, task, state, *, notify=None, result=None, reason=None, blocked=None, replies=()):
        labels = {}
        if notify is not None:
            labels["notify"] = notify
        task_info = {"state": state}
        if result is not None:
            task_info["result"] = result
        if reason is not None:
            task_info["reason"] = reason
        if blocked is not None:
            task_info["blocked"] = {"kind": "needs_input", "reason": blocked}
        return {
            "message": {"id": str(task), "labels": labels, "task": task_info},
            "replies": [{"id": i, "by": {"profile": "worker-t3"}, "text": text} for i, text in replies],
        }

    def event(self, kind, task):
        return {"type": kind, "payload": {"id": str(task)}}

    def test_debounce_batches_tasks_by_target_and_embeds_summaries(self):
        docs = {
            "101": self.doc("101", "completed", notify="t3@helios:thread-1", result="Implemented debounce.\n\nDONE"),
            "102": self.doc("102", "failed", notify="t3@helios:thread-1", reason="Tests failed."),
            "103": self.doc("103", "completed", notify="bb@helios:thread-2", result="Other target."),
        }
        with (
            mock.patch.object(self.server, "board_thread", side_effect=lambda task: docs[str(task)]),
            mock.patch.object(self.server, "deliver") as deliver,
        ):
            self.server.notify(self.event("task.completed", "101"))
            self.server.notify(self.event("task.failed", "102"))
            self.server.notify(self.event("task.completed", "103"))
            deliver.assert_not_called()
            self.server.flush_notifications()
        self.assertEqual(deliver.call_count, 2)
        target_call = next(call for call in deliver.call_args_list if call.args[1] == "t3")
        self.assertEqual(target_call.args[:4], ("helios", "t3", "send", "thread-1"))
        self.assertEqual(len(target_call.args), 5)
        text = target_call.args[4]
        self.assertIn("#101 completed", text)
        self.assertIn("Implemented debounce.", text)
        self.assertIn("http://127.0.0.1/?thread=101", text)
        self.assertIn("#102 failed", text)
        self.assertIn("Tests failed.", text)
        self.assertIn("http://127.0.0.1/?thread=102", text)
        self.assertIn("vb read <id>", text)
        self.assertIn("only if you need full details", text)
        self.assertNotIn("DONE", text)
        self.assertNotIn("#103", text)
        self.assertNotIn("Other target.", text)
        bb_call = next(call for call in deliver.call_args_list if call.args[1] == "bb")
        self.assertEqual(bb_call.args[:4], ("helios", "bb", "send", "thread-2"))
        self.assertIn("#103", bb_call.args[4])
        self.assertIn("completed", bb_call.args[4])
        self.assertIn("http://127.0.0.1/?thread=103", bb_call.args[4])
        self.assertIn("Other target.", bb_call.args[4])

    def test_debounce_coalesces_transitions_of_one_task_to_latest_state(self):
        doc = self.doc("201", "completed", notify="t3@helios:thread-1", result="First pass.")
        with (
            mock.patch.object(self.server, "board_thread", side_effect=lambda task: doc),
            mock.patch.object(self.server, "deliver") as deliver,
        ):
            self.server.notify(self.event("task.completed", "201"))
            doc["message"]["task"] = {
                "state": "blocked",
                "blocked": {"kind": "needs_input", "reason": "Choose A or B."},
            }
            self.server.notify(self.event("task.blocked", "201"))
            deliver.assert_not_called()
            self.server.flush_notifications()
        deliver.assert_called_once()
        text = deliver.call_args.args[4]
        self.assertEqual(text.count("#201"), 1)
        self.assertIn("blocked", text)
        self.assertIn("Choose A or B.", text)
        self.assertNotIn("First pass.", text)
        self.assertEqual(self.server.flush_notifications(), 0)

    def test_summary_uses_latest_reply_when_outcome_is_missing_and_truncates(self):
        doc = self.doc(
            "301",
            "completed",
            replies=((1, "old reply"), (2, "\n\nLatest reply.\n\nDONE")),
        )
        with mock.patch.object(self.server, "board_thread", return_value=doc):
            self.assertEqual(self.server.task_summary("301", "completed"), "Latest reply.")
        long_text = "First line.\n\n\n" + "a" * 500 + "\nDONE"
        doc["message"]["task"]["result"] = long_text
        with mock.patch.object(self.server, "board_thread", return_value=doc):
            summary = self.server.task_summary("301", "completed")
        self.assertTrue(summary.startswith("First line."))
        self.assertNotIn("DONE", summary)
        self.assertLessEqual(len(summary), self.server.NOTIFY_SUMMARY_CHARS)
        self.assertTrue(summary.endswith("..."))

    def test_unreadable_summary_falls_back_to_state_and_link(self):
        root = {"labels": {"notify": "t3@helios:thread-1"}, "task": {"state": "completed"}}
        with (
            mock.patch.object(self.server, "task_root", return_value=root),
            mock.patch.object(self.server, "board_thread", side_effect=RuntimeError("board down")),
            mock.patch.object(self.server, "deliver") as deliver,
        ):
            self.server.notify(self.event("task.completed", "401"))
            self.server.flush_notifications()
        deliver.assert_called_once()
        text = deliver.call_args.args[4]
        self.assertIn("completed", text)
        self.assertIn("http://127.0.0.1/?thread=401", text)
        self.assertIn("(no summary)", text)

    def test_stop_event_flushes_pending_notifications(self):
        docs = {"501": self.doc("501", "completed", notify="t3@helios:thread-1", result="Done.")}
        with (
            mock.patch.object(self.server, "board_thread", side_effect=lambda task: docs[str(task)]),
            mock.patch.object(self.server, "deliver") as deliver,
        ):
            self.server.notify(self.event("task.completed", "501"))
            deliver.assert_not_called()
            self.server.notify({"type": "stop"})
            deliver.assert_called_once()
            self.assertIn("Done.", deliver.call_args.args[4])

    def test_muse_batch_notification_embeds_each_summary_in_one_message(self):
        docs = {
            "601": self.doc("601", "completed", result="First task done."),
            "602": self.doc("602", "blocked", blocked="Need a decision."),
        }
        sent = self.server.subprocess.CompletedProcess(
            args=["cwire"],
            returncode=0,
            stdout=json.dumps({"Sent": True, "ThreadId": "muse-thread-9"}),
            stderr="",
        )
        with (
            mock.patch.object(self.server, "board_thread", side_effect=lambda task: docs[str(task)]),
            mock.patch.object(self.server.subprocess, "run", return_value=sent) as sub,
        ):
            self.server.notify(self.event("task.completed", "601"))
            self.server.notify(self.event("task.blocked", "602"))
            sub.assert_not_called()
            self.server.flush_notifications()
        sub.assert_called_once()
        text = sub.call_args.kwargs["input"]
        self.assertIn("#601", text)
        self.assertIn("completed", text)
        self.assertIn("First task done.", text)
        self.assertIn("http://127.0.0.1/?thread=601", text)
        self.assertIn("#602", text)
        self.assertIn("blocked", text)
        self.assertIn("Need a decision.", text)
        self.assertIn("http://127.0.0.1/?thread=602", text)
        self.assertIn("vb read <id>", text)
        self.assertIn("全文の詳細が必要なときだけ", text)

    def test_debounce_window_is_configurable_from_env_and_zero_flushes_immediately(self):
        self.assertEqual(self.server.NOTIFY_DEBOUNCE_SEC, 60.0)
        with tempfile.TemporaryDirectory() as directory:
            server = load(Path(directory), extra_env={"AGENT_BOARD_NOTIFY_DEBOUNCE_SEC": "0"})
        self.assertEqual(server.NOTIFY_DEBOUNCE_SEC, 0.0)
        server.STATE.mkdir(parents=True, exist_ok=True)
        doc = self.doc("701", "completed", notify="t3@helios:thread-1", result="Immediate.")
        with (
            mock.patch.object(server, "board_thread", return_value=doc),
            mock.patch.object(server, "deliver") as deliver,
        ):
            server.notify(self.event("task.completed", "701"))
            deliver.assert_called_once()
            self.assertIn("Immediate.", deliver.call_args.args[4])


if __name__ == "__main__":
    unittest.main()
