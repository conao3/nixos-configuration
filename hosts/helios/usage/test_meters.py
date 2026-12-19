import datetime as dt
import unittest
from unittest.mock import patch

from collect import record, update_browser
from meters import gemini_meter, reset_at


class DuetTests(unittest.TestCase):
    now = dt.datetime.fromisoformat("2026-12-20T05:10:00+09:00")

    def test_reads_weekday_and_dated_resets(self):
        self.assertEqual(
            reset_at("Resets Sat 5:00 AM", self.now), "2026-12-26T05:00:00+09:00"
        )
        self.assertEqual(
            reset_at("Resets Dec 27, 5:00 AM", self.now), "2026-12-27T05:00:00+09:00"
        )
        self.assertEqual(
            reset_at("Resets Jan 3, 4:30 PM", self.now), "2027-01-03T16:30:00+09:00"
        )
        self.assertIsNone(reset_at("Starts when you use Claude Duet", self.now))

    def test_keeps_collected_resets_after_the_reset_disappears(self):
        items = {}
        day = 86400000
        sample = {"used": 1, "limit": 75, "period": day}
        record(
            items,
            "duetDay",
            {
                **sample,
                "time": "2026-12-19T10:00:00+09:00",
                "reset": "2026-12-19T20:00:00+09:00",
            },
        )
        record(
            items,
            "duetDay",
            {**sample, "time": "2026-12-20T05:00:00+09:00", "reset": None},
        )
        reset = int(
            dt.datetime.fromisoformat("2026-12-19T20:00:00+09:00").timestamp() * 1000
        )
        self.assertEqual(items["duetDay"]["resets"], [reset])
        record(
            items,
            "duetDay",
            {**sample, "time": "2026-12-23T05:00:00+09:00", "reset": None},
        )
        self.assertEqual(items["duetDay"]["resets"], [])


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
