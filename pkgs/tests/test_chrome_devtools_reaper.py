import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "chrome-devtools-reaper.py"
SPEC = importlib.util.spec_from_file_location("chrome_devtools_reaper", MODULE_PATH)
assert SPEC and SPEC.loader
reaper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reaper)

LIMIT = 1200


def ready(profile, pid=10, **changes):
    return {"Profile": profile, "Daemon": "ready", "Pid": pid, "Sessions": 0, "ActiveSessions": 0,
            "McpRequestsInFlight": 0, **changes}


def stopped(profile):
    return {"Profile": profile, "Daemon": "stopped", "Pid": None}


class ReaperTest(unittest.TestCase):
    def setUp(self):
        self.daemons = []
        self.chrome = {}
        self.refused = set()
        self.stops = []
        self.enterContext(patch.object(reaper, "cli", self.cli))
        self.out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def cli(self, group, command, *args):
        if command == "get-daemon-status":
            return json.dumps({"Daemons": self.daemons})
        self.assertEqual(args[0], "--profile")
        self.assertEqual(len(args), 2, "stop commands must not use --force")
        profile = args[1]
        if command == "get-profile-status":
            port, display = self.chrome.get(profile, (None, None))
            return json.dumps({"Status": "ready" if port else "stopped", "Port": port, "Display": display})
        if command in self.refused:
            raise subprocess.CalledProcessError(1, command, stderr="sessions exist")
        self.stops.append((command, profile))
        return ""

    def reap(self, state, now):
        return reaper.reap(state, {"conao3", "agent001"}, LIMIT, now)

    def test_stops_daemon_then_chrome_after_continuous_idle(self):
        self.daemons = [ready("[REDACTED]")]
        self.chrome = {"[REDACTED]": (9000, "sellaite")}
        state = self.reap({}, 1000)
        self.assertEqual(state, {"[REDACTED]": {"instance": "daemon:10", "idle_since": 1000}})
        state = self.reap(state, 1000 + LIMIT - 1)
        self.assertEqual(state["[REDACTED]"]["idle_since"], 1000)
        self.assertEqual(self.stops, [])
        self.assertEqual(self.reap(state, 1000 + LIMIT), {})
        self.assertEqual(self.stops, [("stop-daemon", "[REDACTED]"), ("stop-profile", "[REDACTED]")])

    def test_kept_profiles_are_never_touched(self):
        self.daemons = [ready("conao3"), stopped("agent001")]
        self.chrome = {"conao3": (9000, "sellaite"), "agent001": (9001, "sellaite")}
        old = {name: {"instance": "daemon:10", "idle_since": 0} for name in ("conao3", "agent001")}
        self.assertEqual(self.reap(old, 10 * LIMIT), {})
        self.assertEqual(self.stops, [])

    def test_any_use_clears_the_idle_time(self):
        old = {"[REDACTED]": {"instance": "daemon:10", "idle_since": 0}}
        for changes in ({"Sessions": 1}, {"ActiveSessions": 1}, {"McpRequestsInFlight": 2}, {"Sessions": None}):
            with self.subTest(changes=changes):
                self.daemons = [ready("[REDACTED]", **changes)]
                self.assertEqual(self.reap(old, 10 * LIMIT), {})
        self.daemons = [stopped("[REDACTED]")]
        self.assertEqual(self.reap(old, 10 * LIMIT), {})
        self.assertEqual(self.stops, [])

    def test_restarted_daemon_starts_a_new_idle_time(self):
        self.daemons = [ready("[REDACTED]", pid=11)]
        state = self.reap({"[REDACTED]": {"instance": "daemon:10", "idle_since": 0}}, 10 * LIMIT)
        self.assertEqual(state["[REDACTED]"], {"instance": "daemon:11", "idle_since": 10 * LIMIT})
        self.assertEqual(self.stops, [])

    def test_chrome_without_daemon_is_stopped_alone(self):
        self.daemons = [stopped("[REDACTED]")]
        self.chrome = {"[REDACTED]": (9000, "sellaite")}
        state = self.reap({}, 0)
        self.assertEqual(state["[REDACTED]"]["instance"], "chrome:9000")
        self.assertEqual(self.reap(state, LIMIT), {})
        self.assertEqual(self.stops, [("stop-profile", "[REDACTED]")])

    def test_host_display_is_left_running(self):
        self.daemons = [ready("[REDACTED]")]
        self.chrome = {"[REDACTED]": (9000, "host")}
        state = self.reap({}, 0)
        self.assertEqual(self.reap(state, LIMIT), state)
        self.assertEqual(self.stops, [])

    def test_refused_stop_leaves_chrome_and_other_profiles_continue(self):
        self.daemons = [ready("[REDACTED]"), stopped("[REDACTED]")]
        self.chrome = {"[REDACTED]": (9000, "sellaite"), "[REDACTED]": (9001, "sellaite")}
        self.refused = {"stop-daemon"}
        state = self.reap({}, 0)
        self.assertEqual(self.reap(state, LIMIT), {})
        self.assertEqual(self.stops, [("stop-profile", "[REDACTED]")])
        self.assertIn("[REDACTED]: left running: sessions exist", self.err.getvalue())

    def test_main_survives_a_damaged_state_file(self):
        self.daemons = [ready("[REDACTED]")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            for text in (None, "{", "[]", '{"[REDACTED]": 1}', '{"[REDACTED]": {"instance": "daemon:10"}}'):
                with self.subTest(text=text), patch.object(reaper.time, "time", return_value=50):
                    if text is not None:
                        path.write_text(text)
                    reaper.main(["--state", str(path)])
                    self.assertIsInstance(json.loads(path.read_text()), dict)
        self.assertEqual(self.stops, [])


if __name__ == "__main__":
    unittest.main()
