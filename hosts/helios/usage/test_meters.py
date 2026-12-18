import datetime as dt
import unittest
from unittest.mock import patch

from collect import update_browser
from meters import gemini_meter


class GeminiTests(unittest.TestCase):
    now = dt.datetime.fromisoformat("2026-12-31T23:40:00+09:00")

    def test_resets_across_midnight_and_new_year(self):
        short = gemini_meter("1% 使用中\n1:15にリセット", self.now, 5)
        week = gemini_meter("1月3日の15:15にリセットされます\n0% 使用中", self.now, 168)
        self.assertEqual(short["left"], 99)
        self.assertEqual(week["left"], 100)
        self.assertEqual(short["reset"], "2027-01-01T01:15:00+09:00")
        self.assertEqual(week["reset"], "2027-01-03T15:15:00+09:00")

    def test_unknown_reset_and_invalid_readings(self):
        self.assertIsNone(gemini_meter("0% 使用中", self.now, 5)["reset"])
        for text in ("使用量上限", "101% 使用中", "5% 使用中\n16:00にリセット"):
            with self.assertRaises(ValueError):
                gemini_meter(text, self.now, 5)

    def test_retains_separate_history_on_failure_and_recovery(self):
        state = {"items": {"antigravity": {"left": 0.27}}}
        keys = ("geminiFiveHour", "geminiWeek")

        def update(minutes, fail=False):
            now = self.now + dt.timedelta(minutes=minutes)

            def fetch():
                if fail:
                    raise ValueError()
                return {
                    keys[0]: gemini_meter(f"{minutes}% 使用中", now, 5),
                    keys[1]: gemini_meter("0% 使用中", now, 168),
                }

            with patch("time.time", return_value=now.timestamp()):
                update_browser(state, "geminiAttempt", keys, fetch)

        items = state["items"]
        update(0)
        update(3)
        with patch("sys.stderr"):
            update(15, fail=True)
        for key in keys:
            self.assertTrue(items[key]["error"])
            self.assertEqual(len(items[key]["history"]), 1)
        update(30)
        self.assertNotIn("error", items[keys[0]])
        self.assertEqual([v for _, v in items[keys[0]]["history"]], [100, 70])
        self.assertEqual([v for _, v in items[keys[1]]["history"]], [100, 100])
        self.assertEqual(items["antigravity"], {"left": 0.27})
