import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "agent-board-server.py"
TASK = "9445"
CLAIM = {"actor": "local:user:conao+runner-claudecodeweb"}


def load(root):
    (root / "hosts.json").write_text('["helios"]')
    (root / "slots.json").write_text('{"helios": 5, "claudecodeweb": 20}')
    env = {
        "AGENT_BOARD_HOSTS": str(root / "hosts.json"),
        "AGENT_BOARD_SLOTS": str(root / "slots.json"),
        "AGENT_BOARD_HOST": "helios",
        "AGENT_BOARD_VIEW": "http://127.0.0.1",
        "AGENT_BOARD_BB": "bb",
        "AGENT_BOARD_CLAUDE_CONFIG_DIR": str(root),
        "XDG_STATE_HOME": str(root),
    }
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
            mock.patch.object(self.server, "vb_json", side_effect=reads),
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

    def test_a_canceled_task_frees_its_slot_and_is_not_written_to(self):
        self.server.running[TASK] = ("claudecodeweb", "work/dev")
        self.server.save_task(TASK, "session_1", 10)
        with (
            mock.patch.object(self.server, "vb_json", return_value=shown("canceled")),
            mock.patch.object(self.server, "vb") as vb,
            mock.patch.object(self.server.time, "sleep", side_effect=StillWaiting),
        ):
            self.server.run_task(TASK, "claudecodeweb", "claudecodeweb")
        self.assertEqual(self.server.running, {})
        self.assertFalse(self.server.task_file(TASK).exists())
        vb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
