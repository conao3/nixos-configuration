import importlib.util
import json
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "hosts/helios/devin-needs-you.py"
SPEC = importlib.util.spec_from_file_location("devin_needs_you", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class DevinNeedsYouWatchTest(unittest.TestCase):
    def test_bot_history_reads_all_cwire_pages(self):
        def run(cmd, **kwargs):
            self.assertEqual(cmd, ["cwire", "devinbot", "list-messages", "--bot-id", "bot-1", "--all"])
            self.assertTrue(kwargs["check"])
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({
                "SessionId": "s", "Messages": [{"EventId": "e", "CreatedAt": 123, "Source": "devin", "Message": "ok"}]
            }))

        self.assertEqual(MOD.bot_history("bot-1", run),
                         ("s", [{"event_id": "e", "created_at": 123, "source": "devin", "message": "ok"}]))

    def test_prompts_include_devinbot_commands(self):
        watch = {"id": "task-1", "bot": "bot-1", "after": "e1"}
        messages = [{"message": "[task-1 done]"}, {"message": "x" * 4000}]
        watch_prompt = MOD.watch_prompt(watch, "done", messages)
        self.assertIn("`cwire devinbot list-messages --bot-id bot-1 --after e1`", watch_prompt)
        self.assertIn("`cwire devinbot list-messages --bot-id bot-1 --all`", watch_prompt)
        self.assertIn(
            f"`cwire devinbot list-messages --bot-id {MOD.BOT} --limit 20`",
            MOD.prompt([("INBOX-46", "Approve PR", "PR is ready")]),
        )

    def test_inbox_link_matches_inbox_and_inbx_prefixes(self):
        text = "Approve [PR 183](inbox:INBOX-46) and [PR 184](inbox:INBX-47) and [PR 185](inbox:INBX-48)"
        found = [(m.group(2), m.group(1)) for m in MOD.LINK.finditer(text)]
        self.assertEqual(found, [("INBOX-46", "PR 183"), ("INBX-47", "PR 184"), ("INBX-48", "PR 185")])

    def test_matches_done_blocked_and_japanese_markers_ignoring_user(self):
        items = [
            {"event_id": "e1", "source": "user", "created_at": 100, "message": "Reply with [task-1 done]"},
            {"event_id": "e2", "source": "devin", "created_at": 101, "message": "Working on it."},
            {"event_id": "e3", "source": "devin", "created_at": 120, "message": "[task-1 done]\nAll checks green."},
            {"event_id": "e4", "source": "devin", "created_at": 125, "message": "Follow-up note."},
        ]
        watch = {"id": "task-1", "bot": MOD.BOT, "session_id": "s1", "after": "e1", "thread_id": "thr-1"}
        status, matched = MOD.match_watch(items, "s1", watch)
        self.assertEqual(status, "done")
        self.assertEqual([m["event_id"] for m in matched], ["e3", "e4"])

        jp_items = [
            {"event_id": "e1", "source": "user", "created_at": 100, "message": "[foo phase 1 完了] で報告"},
            {"event_id": "e2", "source": "devin", "created_at": 110, "message": "[foo phase 1 止まった]\n理由..."},
        ]
        status2, matched2 = MOD.match_watch(jp_items, "s1", {"id": "foo", "session_id": "s1", "after": "e1"})
        self.assertEqual(status2, "止まった")
        self.assertEqual([m["event_id"] for m in matched2], ["e2"])

    def test_ignores_marker_before_cursor(self):
        items = [
            {"event_id": "e0", "source": "devin", "created_at": 90, "message": "[task-1 done] old run"},
            {"event_id": "e1", "source": "user", "created_at": 100, "message": "new run"},
            {"event_id": "e2", "source": "devin", "created_at": 105, "message": "started"},
        ]
        watch = {"id": "task-1", "bot": MOD.BOT, "session_id": "s1", "after": "e1", "thread_id": "thr-1"}
        status, matched = MOD.match_watch(items, "s1", watch)
        self.assertIsNone(status)
        self.assertEqual(matched, [])

    def test_session_recycle_scans_new_session(self):
        items = [
            {"event_id": "n1", "source": "devin", "created_at": 200, "message": "[task-2 blocked]\nNeed secret"},
        ]
        watch = {"id": "task-2", "bot": MOD.BOT, "session_id": "old-session", "after": "e99", "thread_id": "thr-2"}
        status, matched = MOD.match_watch(items, "new-session", watch)
        self.assertEqual(status, "blocked")
        self.assertEqual(len(matched), 1)

    def test_process_watches_delivers_and_keeps_failed_or_pending(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if "thr-fail" in cmd:
                raise subprocess.CalledProcessError(1, cmd, stderr="server busy")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        items = [
            {"event_id": "e1", "source": "user", "created_at": 100, "message": "start"},
            {"event_id": "e2", "source": "devin", "created_at": 110, "message": "[ok-1 done]\nDone!"},
            {"event_id": "e3", "source": "devin", "created_at": 115, "message": "[fail-1 blocked]\nOops"},
        ]
        watches = [
            {"id": "ok-1", "bot": MOD.BOT, "session_id": "s1", "after": "e1", "thread_id": "thr-ok", "environment": "env-eos"},
            {"id": "pending-1", "bot": MOD.BOT, "session_id": "s1", "after": "e1", "thread_id": "thr-pend"},
            {"id": "fail-1", "bot": MOD.BOT, "session_id": "s1", "after": "e1", "thread_id": "thr-fail"},
        ]
        remaining, delivered = MOD.process_watches(watches, lambda _bot: ("s1", items), runner=fake_run)
        self.assertEqual(delivered, [("ok-1", "thr-ok", "done")])
        self.assertEqual([w["id"] for w in remaining], ["pending-1", "fail-1"])
        self.assertEqual(calls[0][:7], ["t3", "thread", "send", "--mode", "queue", "--environment", "env-eos"])
        self.assertEqual(calls[0][7], "thr-ok")
        self.assertIn("[ok-1 done]", calls[0][8])

    def test_atomic_write_and_load_watches(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "watches.json"
            self.assertEqual(MOD.load_watches(path), [])
            payload = [{"id": "w1", "thread_id": "t1"}]
            MOD.atomic_write_json(path, payload)
            self.assertEqual(json.loads(path.read_text()), payload)
            self.assertEqual(MOD.load_watches(path), payload)


if __name__ == "__main__":
    unittest.main()
