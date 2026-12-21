import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import collect
from collect import record, update_browser
from meters import (
    cached_gemini_base_path,
    gemini,
    gemini_meter,
    reset_at,
    save_gemini_base_path,
)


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

    def test_each_row_keeps_the_reset_collected_with_it(self):
        items = {}
        day = 86400000
        sample = {"used": 1, "limit": 75, "period": day}
        times = ["2026-12-19T10:00:00+09:00", "2026-12-20T05:00:00+09:00"]
        record(
            items,
            "duetDay",
            {**sample, "time": times[0], "reset": "2026-12-19T20:00:00+09:00"},
        )
        record(items, "duetDay", {**sample, "time": times[1], "reset": None})
        ms = [int(dt.datetime.fromisoformat(t).timestamp() * 1000) for t in times]
        reset = int(
            dt.datetime.fromisoformat("2026-12-19T20:00:00+09:00").timestamp() * 1000
        )
        self.assertEqual(
            items["duetDay"]["usageHistory"], [[ms[0], 1, reset], [ms[1], 1, None]]
        )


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
        self.assertEqual([row[1] for row in items[keys[0]]["history"]], [100, 70])
        self.assertEqual([row[1] for row in items[keys[1]]["history"]], [100, 100])
        self.assertEqual(items["antigravity"], {"left": 0.27})

    def test_uses_cached_base_path_and_falls_back_to_authuser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / ".local/share/cwire/gemini/conao3/profile.json"
            profile.parent.mkdir(parents=True)
            profile.write_text(json.dumps({"Email": "agent@example.com"}))
            cache = root / "gemini-base-path.json"
            tab = root / "tab.json"
            tab.write_text(json.dumps({"Email": "agent@example.com", "BasePath": "/u/1"}))

            self.assertEqual(cached_gemini_base_path("agent@example.com", (cache, tab)), "/u/1")
            self.assertIsNone(cached_gemini_base_path("other@example.com", (cache, tab)))

            calls = []

            def fake_read(url, _script):
                calls.append(url)
                if len(calls) == 1:
                    return {
                        "meters": ["5% 使用中", "10% 使用中"],
                        "basePath": "/u/1",
                        "zone": "Asia/Tokyo",
                    }
                if len(calls) == 2:
                    return None
                return {
                    "meters": ["6% 使用中", "11% 使用中"],
                    "basePath": "/u/2",
                    "zone": "Asia/Tokyo",
                }

            with (
                patch("meters.Path.home", return_value=root),
                patch("meters.GEMINI_BASE_CACHE", cache),
                patch("meters.GEMINI_TAB_CACHE", tab),
                patch("meters.read_meters", side_effect=fake_read),
                patch(
                    "meters.cached_gemini_base_path",
                    side_effect=lambda email: cached_gemini_base_path(email, (cache, tab)),
                ),
                patch(
                    "meters.save_gemini_base_path",
                    side_effect=lambda email, bp: save_gemini_base_path(email, bp, cache),
                ),
            ):
                gemini()
                self.assertEqual(calls, ["https://gemini.google.com/u/1/usage?hl=ja"])
                gemini()
                self.assertEqual(
                    calls[1:],
                    [
                        "https://gemini.google.com/u/1/usage?hl=ja",
                        "https://gemini.google.com/usage?authuser=agent%40example.com&hl=ja",
                    ],
                )
                self.assertEqual(
                    cached_gemini_base_path("agent@example.com", (cache, tab)), "/u/2"
                )


class ApiTests(unittest.TestCase):
    stamp = "2026-12-21T12:00:00+00:00"
    catalog = {"data": [
        {"id": "z-ai/glm-5.3-flash", "inputPerMillionTokens": 1,
         "cachedInputPerMillionTokens": 0.25, "outputPerMillionTokens": 2},
        {"id": "a/shared", "inputPerMillionTokens": 4},
        {"id": "b/shared", "inputPerMillionTokens": 5},
    ]}

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "data.json"
        self.enterContext(patch("collect.now", return_value=self.stamp))
        self.enterContext(patch("collect.api_key", return_value="test"))
        self.api = self.enterContext(patch("collect.api_json"))

    def row(self, seconds, **changes):
        at = dt.datetime.fromisoformat(self.stamp) - dt.timedelta(seconds=seconds)
        return {"created_at": at.isoformat(), "status": "succeeded", "cost": "0",
                "model": "glm-5.3-flash", "input_tokens": 1000000, **changes}

    def test_refill_and_paginated_spend_rate(self):
        self.api.side_effect = [
            {"plan": {"name": "Max Unlimited", "status": "active"}},
            self.catalog,
            {"has_more": True, "data": [
                self.row(300, cached_tokens=1000000, output_tokens=250000,
                         reasoning_tokens=100000),  # $0.75
                self.row(0, cost="0.01"), self.row(0, status="failed"),
                self.row(0, model="unknown"), self.row(0, model="shared"),
            ]},
            {"has_more": False, "data": [
                self.row(900, input_tokens=4000000),  # empty the jar
                self.row(1800),
            ]},
        ]
        data = collect.fetch_boundless(self.output)
        # $0.50 refills between requests, then $0.25 after the second burst.
        common = dict(time=self.stamp, reset=None, period=5 * 3600000, refill=3)
        self.assertEqual(data["boundlessBucket"], dict(
            **common, used=2.75, limit=3, fullAt="2026-12-21T12:55:00+00:00"))
        # Include the $4 burst exactly 15 minutes ago, excluding the earlier $1.
        self.assertEqual(data["boundlessRate"], dict(**common, rate=19, rateWindow=15))
        start = collect.ms(self.stamp) // 1000 - 6 * 3600
        for n in (1, 2):
            url, key = self.api.call_args_list[n + 1].args
            self.assertTrue(url.endswith(f"requests?start={start}&limit=100&page={n}"))
            self.assertEqual(key, "test")
        self.assertEqual(len(self.api.call_args_list[1].args), 1)

    def test_mega_caps_refill_and_uses_cached_catalog(self):
        cache = self.root / "boundless-catalog.json"
        cache.write_text(json.dumps(self.catalog))
        self.api.side_effect = [
            {"plan": {"tier": 500, "status": "active"}},
            {"data": [self.row(7200, model="a/shared", cached_tokens=2000000)]},
        ]
        data = collect.fetch_boundless(self.output)
        bucket = data["boundlessBucket"]
        self.assertEqual((bucket["used"], bucket["limit"], bucket["refill"]), (0, 9, 9))
        self.assertNotIn("fullAt", bucket)
        rate = data["boundlessRate"]
        self.assertEqual((rate["rate"], rate["refill"]), (0, 9))
        self.api.side_effect = OSError()
        with patch("collect.time.time", return_value=cache.stat().st_mtime + 21601):
            self.assertIn("glm-5.3-flash", collect.boundless_rates(cache))
        self.assertEqual(self.api.call_count, 3)

    def test_older_request_only_affects_bucket(self):
        self.api.side_effect = [
            {"plan": {"tier": 200, "status": "active"}},
            self.catalog,
            {"data": [self.row(1200, input_tokens=2000000), self.row(0)]},
        ]
        data = collect.fetch_boundless(self.output)
        self.assertEqual(data["boundlessRate"]["rate"], 4)
        self.assertEqual(data["boundlessBucket"]["used"], 2)

    def test_record_spend_rate(self):
        at = collect.ms(self.stamp)
        period = 5 * 3600000
        first = [at - 2 * period, 3, None]
        items = {"rate": {"rateHistory": [[first[0] - 1, 5, None], first]}}
        for rate in (7, 2.3456):
            record(items, "rate", dict(time=self.stamp, period=period, rate=rate, reset=None))
        self.assertEqual(items["rate"]["rateHistory"], [first, [at, 2.3456, None]])

    def test_reject_inactive_or_unsupported_plan(self):
        for plan in [{"status": "ended", "tier": 200}, {"status": "active", "tier": 1}]:
            self.api.return_value = {"plan": plan}
            with self.assertRaises(ValueError):
                collect.fetch_boundless(self.output)

    def nexus(self, rolling, plans, start="2026-12-20T00:00:00Z"):
        self.api.side_effect = [
            {"accounts": [{"name": "accounts/a"}]},
            {"users": [{"name": "accounts/a/users/u"}]},
            {"monthly": {"startTime": start, "endTime": "2026-12-28T00:00:00Z",
                         "usedPercent": 0.03729467}, "rollingWindow": rolling},
            {"nexusPlans": plans},
        ]
        return collect.fetch_nexus()["nexus"]

    def test_nexus_windows_and_cancellation(self):
        active = self.nexus(None, [{"state": "ACTIVE", "endTime": None}])
        self.assertEqual(active, dict(time=self.stamp, left=99.96, period=8 * 86400000,
                                      reset="2026-12-28T00:00:00Z"))
        cancel = self.nexus({"usedPercent": 12.34, "endTime": self.stamp}, [
            {"state": "ENDED"}, {"state": "PENDING"},
            {"state": "CANCELING", "endTime": self.stamp},
        ])
        self.assertEqual(cancel["short"], 87.66)
        self.assertEqual(cancel["shortReset"], self.stamp)
        self.assertEqual(cancel["end"], self.stamp)
        partial = self.nexus({"usedPercent": 102}, [], start=None)
        self.assertEqual(partial["short"], 0)
        self.assertNotIn("shortReset", partial)
        self.assertEqual(partial["period"], 30 * 86400000)
        self.assertNotIn("short", self.nexus({"usedPercent": float("nan")}, []))

    def test_failed_fetch_preserves_previous_samples(self):
        widget = self.root / "widget"
        widget.write_text(" ".join(
            f"gist.githubusercontent.com/conao3/abc/raw/{name}-usage.json"
            for name in ("claude", "codex", "devin", "muse", "antigravity")
        ))
        keys = ("boundlessRate", "boundlessBucket", "nexus")
        self.output.write_text(json.dumps({"items": {k: {"time": self.stamp} for k in keys}}))
        self.api.side_effect = OSError()
        with (patch("collect.read", return_value=dict(time=self.stamp, period=1, left=50)),
              patch("collect.update_browser"), patch("collect.update_duet"),
              patch("collect.sys.stderr")):
            collect.update(widget, self.output, None)
        items = json.loads(self.output.read_text())["items"]
        for key in keys:
            self.assertEqual(items[key], {"time": self.stamp, "error": True})
