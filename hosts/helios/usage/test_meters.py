import base64
import hashlib
import datetime as dt
import gzip
import http.client
import threading
import json
import tempfile
import unittest
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch

import collect
import meters
import serve
from collect import record, update_browser
from meters import (
    ai_credits,
    ai_credits_meter,
    cached_gemini_base_path,
    colab,
    colab_meter,
    fetch_exa,
    gemini,
    gemini_meter,
    notebook,
    notebook_meter,
    notebook_meters,
    reset_at,
    save_gemini_base_path,
)


class BrowserTests(unittest.TestCase):
    @patch("meters.browser")
    def test_batch_shares_session_across_failure(self, browser):
        def read(key):
            return lambda: {key: meters.read_meters(key, "script")}

        def response(n):
            return {"Steps": [{"Result": {"content": [{"text": f"```json{n}```"}]}}]}

        browser.side_effect = [{"SessionId": "tab"}, response(1), TimeoutError(), response(2), {}]
        with patch.dict(meters.FETCHERS, {k: read(k) for k in ("one", "two", "three")}):
            result = meters.run_batch(["one", "two", "three", "one"])
        self.assertEqual(result, {"items": {"one": 1, "three": 2}, "errors": {"two": "TimeoutError"}})
        calls = browser.call_args_list
        self.assertEqual([c.args[1] for c in calls], ["create-session"] + ["run-batch"] * 3 + ["close-session"])
        for call in calls[1:]:
            self.assertEqual(call.args[2:4], ("--session-id", "tab"))

    @patch("meters.browser")
    def test_session_ownership(self, browser):
        browser.side_effect = [{"Steps": []}, {"SessionId": "owned"}, {"Steps": []}, {}]
        with self.assertRaises(IndexError):
            meters.read_meters("url", "script", session="borrowed")
        with self.assertRaises(IndexError):
            meters.read_meters("url", "script")
        self.assertEqual([c.args[1] for c in browser.call_args_list],
                         ["run-batch", "create-session", "run-batch", "close-session"])
        self.assertEqual(browser.call_args.args[-1], "owned")

    @patch("collect.sys.stderr")
    @patch("collect.time.time", return_value=10000)
    @patch("collect.get")
    def test_due_groups_and_batch_failure(self, get, clock, stderr):
        sample = dict(time="2026-12-21T12:00:00Z", left=40, period=10000)
        state = {"items": {}, "colabAttempt": 9999}
        expected = {}
        for _, target, keys in collect.BROWSER_GROUPS:
            for key in keys:
                record(state["items"], key, sample.copy())
                if target not in ("notebook", "colab"):
                    expected[key] = {**sample, "left": 30}
        get.return_value = {"items": expected, "errors": {"notebook": "TimeoutError"}}
        collect.update_browsers(state, "meters.py")
        collect.update_browsers(state, "meters.py")
        get.assert_called_once_with(collect.sys.executable, "meters.py", "batch", "gemini",
                                    "notebook", "ai-credits", "exa", "duet", timeout=90)
        for key, item in state["items"].items():
            self.assertEqual(item.get("error", False), key.startswith("notebook"))
            self.assertEqual(item["history"][0][1], 30 if key in expected else 40)
        clock.return_value += 14 * 60 - 1
        get.side_effect = OSError()
        collect.update_browsers(state, "meters.py")
        self.assertEqual(get.call_args.args[3:], ("colab",))
        self.assertTrue(state["items"]["colab"]["error"])
        self.assertNotIn("error", state["items"]["exa"])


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


class NotebookTests(unittest.TestCase):
    now = dt.datetime.fromisoformat("2026-12-21T15:07:00+09:00")

    def test_provisional_resets(self):
        result = notebook_meters(
            "現在の Gemini Notebook AI 使用量\n0% 使用済み\n8:07 PM にリセット\n"
            "1 週間の上限\n0% 使用済み\nDec 28 3:07 PM にリセット",
            self.now,
        )
        for key, hours in [("notebookFiveHour", 5), ("notebookWeek", 168)]:
            self.assertEqual(result[key], {
                "time": self.now.isoformat(),
                "reset": (self.now + dt.timedelta(hours=hours)).isoformat(),
                "period": hours * 3600000,
                "left": 100,
            })

    def test_24_hour_clock_and_year_rollover(self):
        now = self.now.replace(day=31, hour=23)
        result = notebook_meters(
            "15.25% 使用中\n0:07 にリセット\n1週間の上限\n100% 使用済み\n1月6日 15:07 にリセット",
            now,
        )
        self.assertEqual(result["notebookFiveHour"]["left"], 84.75)
        self.assertEqual(result["notebookFiveHour"]["reset"], "2027-01-01T00:07:00+09:00")
        self.assertEqual(result["notebookWeek"]["left"], 0)
        self.assertEqual(result["notebookWeek"]["reset"], "2027-01-06T15:07:00+09:00")
        english = notebook_meters(
            "1% used\nResets 12:07 AM\nWeekly limit\n2% used\nResets Jan 6 12:07 PM", now
        )
        self.assertEqual(english["notebookFiveHour"]["reset"], "2027-01-01T00:07:00+09:00")
        self.assertEqual(english["notebookWeek"]["reset"], "2027-01-06T12:07:00+09:00")

    def test_missing_and_skewed_resets(self):
        for hours, clock in [(5, "20:12"), (168, "Dec 28 3:12 PM")]:
            self.assertIsNone(notebook_meter("0% used", self.now, hours)["reset"])
            reset = notebook_meter(f"0% used\n{clock} にリセット", self.now, hours)["reset"]
            self.assertEqual(dt.datetime.fromisoformat(reset), self.now + dt.timedelta(hours=hours, minutes=5))
            with self.assertRaises(ValueError):
                notebook_meter("0% used\n" + clock.replace(":12", ":13"), self.now, hours)

    def test_invalid_readings(self):
        for text, hours in [
            ("", 5), ("-1% used", 5), ("101% 使用済み", 5), ("1% used 13:12 PM", 5),
            ("0% used 15:00", 168), ("0% used Feb 30 3:00 PM", 168),
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                notebook_meter(text, self.now, hours)
        with self.assertRaises(ValueError):
            notebook_meters("0% 使用中", self.now)

    @patch("meters.google_email", return_value="agent@example.com")
    @patch("meters.read_meters", return_value=None)
    def test_only_featured_notebook_even_on_failure(self, read, email):
        with self.assertRaises(ValueError):
            notebook()
        read.assert_called_once()
        url, script = read.call_args.args
        self.assertEqual(url, "https://notebook.google.com/notebook/6a7bc7f9-1185-4372-9975-08091cc80cd2"
                         "?authuser=agent%40example.com&hl=ja")
        self.assertIn(email.return_value, script)


class AiCreditsTests(unittest.TestCase):
    now = dt.datetime.fromisoformat("2026-12-21T15:07:00+09:00")

    def test_daily_bonus_preserved(self):
        result = ai_credits_meter(
            "movie_filter_auto\n25,050 Google Flow クレジット\n12月30日の0:24にリセットされます",
            self.now,
        )
        self.assertEqual(result["googleAiCredits"], {
            "time": self.now.isoformat(), "reset": "2026-12-30T00:24:00+09:00",
            "period": 30 * 86400000, "remaining": 25050, "limit": 25000, "left": 100,
        })

    def test_partial_and_zero(self):
        for text, left in [("12,500 Google Flow Credits", 50), ("0 クレジット", 0)]:
            data = ai_credits_meter(text, self.now)["googleAiCredits"]
            self.assertEqual(data["left"], left)
            self.assertIsNone(data["reset"])
            self.assertEqual(data["period"], 30 * 86400000)

    def test_calendar_month(self):
        for now, date, expected in [
            (self.now, "1月10日", "2027-01-10"),
            (self.now.replace(month=3), "3月31日", "2026-03-31"),
            (self.now.replace(month=3), "3月22日", "2026-03-22"),
        ]:
            data = ai_credits_meter(f"10 credits\n{date}の0:24にリセット", now)["googleAiCredits"]
            self.assertEqual(data["reset"], expected + "T00:24:00+09:00")
            self.assertEqual(data["period"], collect.monthly_period(data["reset"]))

    def test_invalid_readings(self):
        for text in ["", "-5 credits", "3,50 credits", "1 credits\n2月1日の0:24にリセット",
                     "1 credits\n12月20日の0:24にリセット", "1 credits\n12月32日の0:24にリセット"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                ai_credits_meter(text, self.now)

    @patch("meters.google_email", return_value="agent@example.com")
    @patch("meters.cached_gemini_base_path", return_value="/u/1")
    @patch("meters.save_gemini_base_path")
    @patch("meters.read_meters")
    def test_flow_retries_by_email_and_caches_verified_path(self, read, save, cache, email):
        read.side_effect = [None, {"zone": "Asia/Tokyo", "basePath": "/u/2", "text": "20 credits"}]
        self.assertEqual(ai_credits()["googleAiCredits"]["remaining"], 20)
        self.assertEqual([call.args[0] for call in read.call_args_list], [
            "https://flow.google.com/u/1/?hl=ja",
            "https://flow.google.com/?authuser=agent%40example.com&hl=ja",
        ])
        cache.assert_called_once_with(email.return_value)
        save.assert_called_once_with(email.return_value, "/u/2")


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

    @patch("collect.gcp_access_token", return_value="token")
    def test_gcp_pending_only_for_missing_table(self, token):
        self.api.side_effect = HTTPError("url", 404, "missing", {}, None)
        self.assertEqual(collect.fetch_gcp()["gcp"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            spent=0.0, budget=5.0, credit=0.0, net=0.0, pending=True))
        self.api.assert_called_once()
        self.assertTrue(self.api.call_args.args[0].endswith("/tables/" + collect.GCP_TABLE))
        self.api.side_effect = HTTPError("url", 403, "denied", {}, None)
        with self.assertRaises(HTTPError):
            collect.fetch_gcp()

    @patch("collect.gcp_access_token", return_value="token")
    def test_gcp_query(self, token):
        row = {"f": [{"v": "123.456"}, {"v": "-23.45"}]}
        self.api.side_effect = [{}, {"jobComplete": True, "rows": [row]}]
        self.assertEqual(collect.fetch_gcp()["gcp"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            spent=123.46, budget=5.0, credit=23.45, net=100.01))
        body = self.api.call_args.kwargs["body"]
        self.assertEqual(body["location"], "asia-northeast1")
        self.assertFalse(body["useLegacySql"])
        self.assertTrue(body["useQueryCache"])
        self.assertIn("invoice.month = FORMAT_TIMESTAMP('%Y%m', CURRENT_TIMESTAMP(), 'UTC')", body["query"])
        self.assertEqual(body["query"].count("IF(currency = 'USD', 1.0, NULLIF(currency_conversion_rate, 0))"), 2)
        for gross, credits in (("NaN", "0"), ("1", "-inf")):
            invalid = {"f": [{"v": gross}, {"v": credits}]}
            self.api.side_effect = [{}, {"jobComplete": True, "rows": [invalid]}]
            with self.assertRaises(ValueError):
                collect.fetch_gcp()
        for response in ({"jobComplete": False, "rows": [row]}, {"jobComplete": True}):
            self.api.side_effect = [{}, response]
            with self.assertRaises(ValueError):
                collect.fetch_gcp()

    def test_gcp_history(self):
        at = collect.ms(self.stamp)
        reset, period = collect.calendar_month(self.stamp)
        items = {"gcp": {"costHistory": [[at - 1, 9]]}}
        record(items, "gcp", dict(time=self.stamp, period=period, reset=reset, spent=4.56, budget=5.0))
        self.assertEqual(items["gcp"]["spentHistory"], [[at, 4.56, collect.ms(reset)]])
        self.assertNotIn("costHistory", items["gcp"])

    def test_elevenlabs_credits(self):
        key = self.root / "key"
        key.write_text(" test\n")
        reset = "2028-03-10T12:00:00+00:00"
        self.api.return_value = dict(character_count=1234, character_limit=10000, tier="payg",
                                     next_character_count_reset_unix=collect.ms(reset) // 1000)
        sample = collect.fetch_elevenlabs(key)["elevenLabs"]
        self.api.assert_called_once_with("https://api.elevenlabs.io/v1/user/subscription",
                                         headers={"xi-api-key": "test"})
        self.assertEqual(sample, dict(time=self.stamp, reset=reset, period=29 * 86400000,
                                      left=87.66, remaining=8766, limit=10000, tier="payg"))
        record({}, "elevenLabs", sample)
        self.assertEqual(sample["history"], [[collect.ms(self.stamp), 87.66, collect.ms(reset)]])
        self.api.return_value = dict(character_count=101, character_limit=100)
        self.assertEqual(collect.fetch_elevenlabs(key)["elevenLabs"]["left"], 0)
        for count, limit in [(-1, 100), (0, 0)]:
            self.api.return_value = dict(character_count=count, character_limit=limit)
            with self.assertRaises(ValueError):
                collect.fetch_elevenlabs(key)

    def test_fish_audio_credits(self):
        key = self.root / "key"
        key.write_text(" test\n")
        pkg = dict(total=8000, balance=1500, extra_balance=123, type="free",
                   current_period_end=None, finished_at="2026-12-03T18:42:27.552000+00:00")
        self.api.return_value = pkg
        sample = collect.fetch_fish_audio(key)["fishAudio"]
        self.api.assert_called_once_with("https://api.fish.audio/wallet/self/package", "test")
        self.assertEqual(sample, dict(time=self.stamp, reset=None, period=30 * 86400000,
                                      left=18.75, balance=1500, total=8000, extraBalance=123, plan="free"))
        record({}, "fishAudio", sample)
        self.assertEqual(sample["history"], [[collect.ms(self.stamp), 18.75, None]])
        future = "2027-01-01T12:00:00+00:00"
        pkg.update(type="paid", current_period_end=future, balance=9000)
        paid = collect.fetch_fish_audio(key)["fishAudio"]
        self.assertEqual(paid["reset"], future)
        self.assertEqual(paid["period"], 31 * 86400000)
        self.assertEqual(paid["left"], 100)
        pkg.update(current_period_end=self.stamp, finished_at=future)
        self.assertIsNone(collect.fetch_fish_audio(key)["fishAudio"]["reset"])
        pkg.pop("current_period_end")
        self.assertEqual(collect.fetch_fish_audio(key)["fishAudio"]["reset"], future)
        for balance, total in [(-1, 100), (0, 0)]:
            self.api.return_value = dict(balance=balance, total=total)
            with self.assertRaises(ValueError):
                collect.fetch_fish_audio(key)

    @patch("collect.subprocess.check_output")
    def test_board_live_and_anchor(self, command):
        path = self.root / "history.json"
        points = [dict(at=f"2026-12-{day}T12:00:00Z", o=day, r=2) for day in (19, 18, 17, 20)]
        points.append(dict(points[0], r=3))
        path.write_text(json.dumps(dict(points=points)))
        command.side_effect = [json.dumps(dict(tasks=[{}] * n)) for n in (1, 3, 1, 2)]
        board = collect.fetch_board(path, path)["board"]
        self.assertEqual([call.args[0][4] for call in command.call_args_list],
                         ["waiting", "ready", "claimed", "blocked"])
        self.assertEqual(command.call_args.kwargs["env"]["BOARD_URL"], collect.BOARD_URL)
        self.assertEqual(board["time"], self.stamp)
        self.assertEqual((board["open"], board["running"], board["blocked"]), (4, 1, 2))
        self.assertEqual(board["boardHistory"], [
            [collect.ms(points[i]["at"]), points[i]["o"], points[i]["r"]] for i in (1, 4, 3)
        ] + [[collect.ms(self.stamp), 4, 1]])

    @patch("collect.subprocess.check_output", side_effect=OSError())
    def test_board_live_failure(self, command):
        point = dict(at=self.stamp, o=7, r=0, b=3)
        self.output.write_text(json.dumps(dict(points=[point])))
        board = collect.fetch_board(self.output, self.output)["board"]
        command.assert_called_once()
        self.assertEqual(board["blocked"], 3)
        self.assertEqual(board["boardHistory"], [[collect.ms(self.stamp), 7, 0]])

    @patch("collect.get")
    def test_board_gist(self, get):
        get.return_value = dict(history=[dict(at=self.stamp, o=0, r=1)])
        board = collect.fetch_board(self.output, None)["board"]
        get.assert_called_once_with("gh", "gist", "view", collect.BOARD_GIST_ID,
                                    "--raw", "--filename", "board-history.json")
        self.assertEqual(board["blocked"], 0)
        self.assertEqual(board["boardHistory"], [[collect.ms(self.stamp), 0, 1]])

    def test_board_invalid(self):
        point = dict(at=self.stamp, o=1, r=2)
        for changes in (dict(at="bad"), dict(o=-1), dict(r=True), dict(b=1.5), dict(o="2")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.output.write_text(json.dumps(dict(points=[{**point, **changes}])))
                collect.fetch_board(self.output, None)
        self.output.write_text('{"points":[]}')
        with self.assertRaisesRegex(ValueError, "Empty board history"):
            collect.fetch_board(self.output, None)

    def test_board_compaction(self):
        rows = [[10, 4, 1], [11, 4, 1], [12, 4, 1], [13, 4, 2], [14, 3, 2]]
        self.assertEqual(collect.compact_history(rows, 0, paired=True), rows[:1] + rows[2:])
        self.assertEqual(collect.compact_history(rows, 0), rows)

    def test_sysmon_local_history(self):
        path = self.root / "latest.json"
        host = dict(online=True, mem=42.38, cpu=80, mem_hist=list(range(62)), cpu_hist=[0, 80])
        path.write_text(json.dumps(dict(updated_at=self.stamp, hosts=dict(eos=host, helios=host))))
        with patch("collect.get") as get:
            samples = collect.fetch_sysmon(path)
            get.assert_not_called()
        at = collect.ms(self.stamp)
        for prefix in ("eos", "helios"):
            mem = samples[prefix + "Mem"]
            self.assertEqual(mem["left"], 57.62)
            self.assertEqual(mem["usedPercent"], 42.4)
            self.assertEqual(mem["period"], 3600000)
            self.assertIsNone(mem["reset"])
            self.assertEqual(mem["history"], [
                [at - (59 - i) * 60000, 98 - i if i < 59 else 57.62, None] for i in range(60)
            ])
            self.assertEqual(samples[prefix + "Cpu"]["history"], [[at - 60000, 100, None], [at, 20, None]])

    @patch("collect.get")
    def test_sysmon_missing_file_uses_gist(self, get):
        get.return_value = dict(updated_at=self.stamp, hosts=dict(helios=dict(online=True, mem=10, cpu=20)))
        samples = collect.fetch_sysmon(self.root / "latest.json")
        get.assert_called_once_with("gh", "gist", "view", collect.SYSMON_GIST_ID, "--raw", "--filename", "sysmon.json")
        self.assertEqual(samples["heliosCpu"]["history"], [[collect.ms(self.stamp), 80, None]])
        self.assertEqual(samples["eosMem"], {"offline": True})

    def test_sysmon_invalid_percentages(self):
        path = self.root / "latest.json"
        for field in ("mem", "cpu", "mem_hist", "cpu_hist"):
            for value in (-1, 101, float("nan")):
                with self.subTest(field=field, value=value):
                    host = dict(online=True, mem=10, cpu=20)
                    host[field] = [value] if field.endswith("_hist") else value
                    path.write_text(json.dumps(dict(updated_at=self.stamp, hosts=dict(eos=host))))
                    with self.assertRaises(ValueError):
                        collect.fetch_sysmon(path)

    def test_failed_fetch_preserves_previous_samples(self):
        widget = self.root / "widget"
        widget.write_text(" ".join(
            f"gist.githubusercontent.com/conao3/abc/raw/{name}-usage.json"
            for name in ("claude", "codex", "devin", "muse", "antigravity")
        ))
        keys = ("boundlessRate", "boundlessBucket", "nexus", "modal", "kaggleGpu", "elevenLabs", "fishAudio")
        keys += ("xcodeCloud", "vercelGateway", "awsPersonal", "awsCompany")
        previous = dict(time=self.stamp, history=[[collect.ms(self.stamp), 50, None]])
        retired = ("boundlessDay", "boundlessHour")
        self.output.write_text(json.dumps({"items": {k: previous for k in keys + retired}}))
        directory = self.root / "meters"
        directory.mkdir()
        for name in (*retired, "orphan"):
            (directory / f"{name}.json").touch()
        (directory / "inflight.tmp").touch()
        latest = self.root / "latest.json"
        host = dict(online=True, mem=40, cpu=20, cpu_hist=[5, 20])
        latest.write_text(json.dumps(dict(updated_at=self.stamp, hosts=dict(eos=host, helios=host))))
        online = collect.fetch_sysmon(latest)
        latest.write_text(json.dumps(dict(updated_at=self.stamp, hosts=dict(
            eos=dict(online=False), helios={**host, "cpu": 50}))))
        offline = collect.fetch_sysmon(latest)
        self.api.side_effect = OSError()
        board = dict(time=self.stamp, period=86400000, open=4, running=1, blocked=0,
                     boardHistory=[[collect.ms(self.stamp), 4, 1]])
        with (patch("collect.fetch_board", side_effect=[{"board": board}, OSError(), OSError(), OSError()]),
              patch("collect.fetch_sysmon", side_effect=[online, offline, online, online]),
              patch("collect.read", return_value=dict(time=self.stamp, period=1, left=50)),
              patch("collect.update_browsers"), patch("collect.update_duet"),
              patch("collect.fetch_elevenlabs", side_effect=OSError()),
              patch("collect.fetch_xcode_cloud", side_effect=OSError()),
              patch("collect.fetch_fish_audio", side_effect=OSError()),
              patch("collect.fetch_modal", side_effect=OSError()),
              patch("collect.fetch_vercel_gateway", side_effect=OSError()),
              patch("collect.fetch_aws_budget", side_effect=OSError()),
              patch("collect.fetch_kaggle", side_effect=OSError()),
              patch("collect.fetch_gcp") as gcp, patch("collect.time.time") as clock,
              patch("collect.sys.stderr")):
            clock.return_value = 10000
            reset, period = collect.calendar_month(self.stamp)
            gcp.return_value = {"gcp": dict(time=self.stamp, period=period, reset=reset,
                                            spent=12, budget=5.0, credit=12, net=0)}
            collect.update(widget, self.output, None)
            first = json.loads(self.output.read_text())
            summary = json.loads((self.root / "summary.json").read_text())
            self.assertEqual(first["items"]["board"], board)
            self.assertNotIn("boardHistory", summary["items"]["board"])
            self.assertEqual(json.loads((directory / "board.json").read_text()), board)
            for key in retired:
                self.assertNotIn(key, first["items"])
                self.assertNotIn(key, summary["items"])
                self.assertFalse((directory / f"{key}.json").exists())
            self.assertFalse((directory / "orphan.json").exists())
            self.assertTrue((directory / "inflight.tmp").exists())
            self.assertEqual(json.loads((self.root / "meters/gcp.json").read_text()), first["items"]["gcp"])
            self.assertNotIn("spentHistory", json.loads((self.root / "summary.json").read_text())["items"]["gcp"])
            self.assertEqual(first["gcpAttempt"], 10000)
            clock.return_value += 55 * 60 - 1
            collect.update(widget, self.output, None)
            updated = json.loads(self.output.read_text())["items"]
            self.assertEqual(updated["board"], {**board, "error": True})
            for key in ("eosMem", "eosCpu"):
                self.assertEqual(updated[key], {**online[key], "error": True, "offline": True})
            for key in ("heliosMem", "heliosCpu"):
                self.assertEqual(updated[key], offline[key])
            gcp.assert_called_once()
            gcp.side_effect = OSError()
            clock.return_value += 1
            collect.update(widget, self.output, None)
            failed = json.loads(self.output.read_text())
            self.assertEqual(updated["board"], {**board, "error": True})
            for key in ("eosMem", "eosCpu"):
                self.assertEqual(failed["items"][key], online[key])
            self.assertEqual(failed["gcpAttempt"], clock.return_value)
            self.assertEqual(failed["items"]["gcp"], {**first["items"]["gcp"], "error": True})
            collect.update(widget, self.output, None)
            self.assertEqual(gcp.call_count, 2)
        items = json.loads(self.output.read_text())["items"]
        for key in keys:
            self.assertEqual(items[key], {**previous, "error": True})


class XcodeCloudTests(unittest.TestCase):
    stamp = "2026-12-21T12:00:00+00:00"
    start = "2026-12-21T11:00:00Z"
    old = "2026-11-30T23:00:00Z"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "data.json"
        self.cache = self.root / "xcode-cloud-cache.json"
        self.enterContext(patch("collect.now", return_value=self.stamp))

    @staticmethod
    def pem(wrapped=True):
        # SEC1 key with private scalar 2, optionally wrapped in PrivateKeyInfo.
        der = bytes.fromhex("30250201010420") + (2).to_bytes(32, "big")
        label = "EC PRIVATE KEY"
        if wrapped:
            der = bytes.fromhex("3041020100301306072a8648ce3d020106082a8648ce3d0301070427") + der
            label = "PRIVATE KEY"
        return f"-----BEGIN {label}-----\n{base64.b64encode(der).decode()}\n-----END {label}-----"

    def verify(self, message, signature):
        # Known P-256 public point 2G.
        public = (
            0x7cf27b188d034f7e8a52380304b51ac3c08969e277f21b35a60b48fc47669978,
            0x07775510db8ed040293d9ac69f7430dbba7dade63ce982299e04b79d227873d1,
        )
        self.assertEqual(len(signature), 64)
        r, s = (int.from_bytes(part, "big") for part in (signature[:32], signature[32:]))
        n = collect._P256_N
        self.assertTrue(0 < r < n and 0 < s < n)
        z = int.from_bytes(hashlib.sha256(message).digest(), "big")
        w = pow(s, -1, n)
        point = collect._p256_add(collect._p256_mul(z * w % n), collect._p256_mul(r * w % n, public))
        self.assertEqual(point[0] % n, r)

    def test_es256(self):
        for wrapped in (True, False):
            pem = self.pem(wrapped)
            self.assertEqual(collect._parse_pkcs8_ec(pem), 2)
            self.verify(b"sample", collect._es256_sign(pem, b"sample"))

    @patch("collect.time.time", return_value=1234)
    def test_access_token(self, clock):
        def decode(part):
            return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

        env = self.root / "eas.env"
        key = self.root / ".config/sanrecap/asc/AuthKey_test.p8"
        key.parent.mkdir(parents=True)
        key.write_text(self.pem())
        (self.root / "custom.p8").write_text(self.pem(False))
        for path in ("", "~/custom.p8", "$HOME/custom.p8"):
            env.write_text(" export EXPO_ASC_KEY_ID='test'  \nEXPO_ASC_ISSUER_ID = \"issuer\"\n"
                           + (f"export EXPO_ASC_API_KEY_PATH='{path}'" if path else ""))
            with patch.dict("os.environ", HOME=str(self.root)):
                header, payload, signature = collect.asc_access_token(env).split(".")
            self.assertEqual(json.loads(decode(header)), dict(alg="ES256", typ="JWT", kid="test"))
            self.assertEqual(json.loads(decode(payload)), dict(
                iss="issuer", iat=1234, exp=2134, aud="appstoreconnect-v1"))
            self.verify(f"{header}.{payload}".encode(), decode(signature))

    @patch("collect.asc_access_token", return_value="mock")
    def test_actions_and_cache(self, token):
        def run(key, start, end=None, progress="COMPLETE"):
            return dict(id=key, attributes=dict(startedDate=start, finishedDate=end, executionProgress=progress))

        def page(*rows, next_path=None):
            return dict(data=rows, links={"next": collect.ASC_API + next_path if next_path else None})

        pages = {
            "/ciProducts?limit=200": page({"id": "a"}, next_path="/products2"),
            "/products2": page({"id": "b"}),
            "/ciProducts/a/buildRuns?sort=-number&limit=50": page(
                run("live", self.start, progress="RUNNING"), next_path="/runs2"),
            "/runs2": page(run("done", self.start, self.stamp), run("old", self.old, self.old),
                           next_path="/unexpected"),
            "/ciProducts/b/buildRuns?sort=-number&limit=50": page(
                run("span", self.old, self.start), run("prior", self.old), next_path="/unexpected"),
            "/ciBuildRuns/done/actions?limit=200": page(run("one", self.start, self.stamp), next_path="/more"),
            "/more": page(run("two", "2026-12-21T11:30:00Z", self.stamp), run("waiting", None)),
            "/ciBuildRuns/live/actions?limit=200": page(run("active", self.start)),
            "/ciBuildRuns/span/actions?limit=200": page(run("cross", self.old, "2026-12-01T00:15:00Z")),
        }
        self.cache.write_text(json.dumps({
            "expired": dict(started="2026-11-01T00:00:00Z", seconds=1),
            "recent": dict(started=self.old, seconds=2),
            "invalid": {},
        }))
        with patch("collect.api_json", side_effect=lambda url, key: pages[url.removeprefix(collect.ASC_API)]) as api:
            for attempt in range(2):
                api.reset_mock()
                result = collect.fetch_xcode_cloud(self.output)["xcodeCloud"]
                self.assertEqual(result, dict(time=self.stamp, reset="2027-01-01T00:00:00+00:00",
                                              period=31 * 86400000, usedHours=2.75, limitHours=25,
                                              runs=3, left=89))
                self.assertEqual(json.loads(self.cache.read_text()), {
                    "recent": dict(started=self.old, seconds=2),
                    "done": dict(started=self.start, seconds=5400),
                })
                paths = [call.args[0].removeprefix(collect.ASC_API) for call in api.call_args_list]
                self.assertCountEqual(paths, [p for p in pages if not attempt or p not in (
                    "/ciBuildRuns/done/actions?limit=200", "/more")])

    @patch("collect.asc_access_token", return_value="mock")
    @patch("collect.api_json", return_value={"data": []})
    def test_empty_month_and_corrupt_cache(self, api, token):
        for content in (None, "{", "[]"):
            if content:
                self.cache.write_text(content)
            result = collect.fetch_xcode_cloud(self.output)["xcodeCloud"]
            self.assertEqual((result["left"], result["runs"]), (100, 0))
            self.assertEqual(json.loads(self.cache.read_text()), {})


class ComputeTests(unittest.TestCase):
    stamp = "2026-12-21T05:15:00+00:00"

    @patch("collect.now", return_value=stamp)
    @patch("collect.get")
    def test_modal_calendar_month(self, get, now):
        get.return_value = {
            "adjustments": {"credits": "-26.84", "free_storage": "-10.24612161"},
            "billed_cost": "1.23456",
        }
        self.assertEqual(collect.fetch_modal()["modal"], dict(
            time=self.stamp, used=28.0746, limit=30, period=31 * 86400000,
            reset="2027-01-01T00:00:00+00:00",
        ))
        get.assert_called_once_with("modal", "billing", "summary", "--json")
        now.return_value = "2028-02-29T23:59:59+00:00"
        get.return_value["adjustments"]["credits"] = "-0E-8"
        get.return_value["billed_cost"] = "0E-8"
        modal = collect.fetch_modal()["modal"]
        self.assertEqual(modal["period"], 29 * 86400000)
        self.assertEqual(modal["used"], 0)
        get.return_value["billed_cost"] = "NaN"
        with self.assertRaises(ValueError):
            collect.fetch_modal()

    @patch("pathlib.Path.read_text", return_value=" mock\n")
    @patch("collect.api_json")
    def test_kaggle_gpu(self, api, read):
        reset = "2026-12-26T00:00:00Z"
        gpu = {
            "totalTimeAllowed": {"seconds": 216000},
            "timeUsed": {"seconds": 3599, "nanos": 500000000},
            "timeReserved": {"seconds": 1800, "nanos": 500000000},
        }
        api.return_value = {"quotaRefreshTime": reset, "gpuQuota": gpu}
        quota = collect.fetch_kaggle()["kaggleGpu"]
        api.assert_called_once_with("https://www.kaggle.com/api/v1/kernels/quota", "mock")
        self.assertEqual(quota["reset"], reset)
        self.assertEqual(quota["period"], 7 * 86400000)
        self.assertEqual(quota["left"], 97.5)
        self.assertEqual((quota["usedHours"], quota["limitHours"]), (1.5, 60))
        self.assertEqual(collect.duration_seconds(gpu["timeUsed"]), 3599.5)
        for total in (0, -1, "NaN", "inf"):
            gpu["totalTimeAllowed"]["seconds"] = total
            with self.assertRaises(ValueError):
                collect.fetch_kaggle()
        read.return_value = "  "
        api.reset_mock()
        with self.assertRaises(ValueError):
            collect.fetch_kaggle()
        api.assert_not_called()

    def test_colab_history_and_failure(self):
        now = dt.datetime.fromisoformat(self.stamp)
        state = {"items": {}}
        for day in (0, 1, 61):
            payload = {"ccu": [2502.653 - day, 1.256, 2, ["H100"]]}
            sample = colab_meter(payload, now + dt.timedelta(days=day))["colab"]
            record(state["items"], "colab", sample)
        self.assertEqual((sample["grant"], sample["rate"], sample["assignments"]), (2000, 1.26, 2))
        self.assertNotIn("rateHistory", sample)
        history = [[collect.ms(self.stamp) + day * 86400000, 2502.65 - day, None] for day in (1, 61)]
        self.assertEqual(sample["balanceHistory"], history)
        update_browser(state, "colabAttempt", ("colab",), lambda: {})
        self.assertTrue(state["items"]["colab"]["error"])
        self.assertEqual(state["items"]["colab"]["balanceHistory"], history)
        for bad in (None, [], [-1, 0, 0], [1, float("inf"), 0], [1, 0, -1], [float("nan"), 0, 0]):
            with self.assertRaises(ValueError):
                colab_meter({"ccu": bad}, now)

    @patch("meters.google_email", return_value="test@example.org")
    @patch("meters.cached_gemini_base_path", return_value="/u/2")
    @patch("meters.read_meters")
    def test_colab_cached_account_then_scan(self, read, cache, email):
        read.side_effect = [None, None, None, {"ccu": [10, 0, 0], "zone": "UTC"}]
        self.assertEqual(colab()["colab"]["balance"], 10)
        self.assertEqual([call.args[0].split("=")[-1] for call in read.call_args_list], ["2", "0", "1", "3"])


class BillingTests(unittest.TestCase):
    @patch("collect.api_json")
    def test_gateway(self, api):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "key"
            path.write_text("example\n")
            api.return_value = {"balance": "8.00032587", "total_used": "6.99967413"}
            data = collect.fetch_vercel_gateway(path)["vercelGateway"]
            api.assert_called_once_with("https://ai-gateway.vercel.sh/v1/credits", key="example")
            self.assertEqual((data["balance"], data["used"]), (8.0003, 6.9997))
            self.assertEqual(data["period"], 30 * 86400000)
            items = {}
            record(items, "vercelGateway", data)
            self.assertEqual(data["balanceHistory"], [[collect.ms(data["time"]), 8.0003, None]])
            api.return_value = {"balance": "0"}
            self.assertEqual(collect.fetch_vercel_gateway(path)["vercelGateway"]["used"], 0)

    @patch("meters.read_meters")
    def test_exa(self, read):
        expiry = "2027-01-01T08:00:00+00:00"
        read.return_value = dict(availableCents=2000, expiringCredits=[
            dict(balanceCents=500, expiresAt="2027-02-01T08:00:00Z"),
            dict(balanceCents=0, expiresAt="2026-12-01T08:00:00Z"),
            dict(balanceCents=1000, expiresAt=expiry),
        ])
        data = fetch_exa()["exa"]
        self.assertEqual(read.call_args.args[0], "https://dashboard.exa.ai/billing")
        self.assertEqual((data["balance"], data["expiring"], data["reset"]), (20, 10, expiry))
        record({}, "exa", data)
        self.assertEqual(data["balanceHistory"], [[collect.ms(data["time"]), 20, collect.ms(expiry)]])
        read.return_value = dict(availableCents=-1, expiringCredits=[])
        data = fetch_exa()["exa"]
        self.assertEqual((data["balance"], data["expiring"], data["reset"]), (0, 0, None))

    @patch("collect.now", return_value="2026-12-19T00:00:00+00:00")
    @patch("collect.urllib.request.urlopen")
    def test_aws(self, urlopen, now):
        # Reference signatures from botocore SigV4Auth with fixed example credentials.
        cases = [
            ("awsPersonal", "111111111111", "9.514", 9.51,
             "060483a63809d6b99dfdabaf6d8bed84ef3dc8b8d1973673b9e29db4eaa588ce"),
            ("awsCompany", "222222222222", "0.06", 0.06,
             "463eda3e547435feac932cb3353c08170f6625e6039a4728c7b9346a99b0f8d0"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials"
            response = urlopen.return_value.__enter__.return_value
            for key, account, amount, expected, signature in cases:
                path.write_text(json.dumps(dict(account_id=account, access_key_id="example",
                                                secret_access_key="secret")))
                response.read.return_value = json.dumps({"Budgets": [
                    {"TimeUnit": "DAILY", "BudgetType": "COST"},
                    {"TimeUnit": "MONTHLY", "BudgetType": "COST",
                     "CalculatedSpend": {"ActualSpend": {"Amount": amount}}},
                ]})
                data = collect.fetch_aws_budget(path, key)[key]
                req = urlopen.call_args.args[0]
                self.assertEqual(req.full_url, "https://budgets.amazonaws.com/")
                self.assertEqual(req.get_method(), "POST")
                self.assertEqual(json.loads(req.data), {"AccountId": account})
                self.assertEqual(req.get_header("X-amz-target"), "AWSBudgetServiceGateway.DescribeBudgets")
                self.assertEqual(req.get_header("Authorization"),
                                 "AWS4-HMAC-SHA256 Credential=example/20261219/us-east-1/budgets/aws4_request, "
                                 "SignedHeaders=content-type;host;x-amz-date;x-amz-target, Signature=" + signature)
                reset = "2027-01-01T00:00:00+00:00"
                self.assertEqual(data, dict(time=now.return_value, reset=reset, period=31 * 86400000,
                                            spent=expected, budget=10.0))
                record({}, key, data)
                self.assertEqual(data["spentHistory"], [[collect.ms(data["time"]), expected, collect.ms(reset)]])
            response.read.return_value = '{"Budgets":[{}]}'
            self.assertEqual(collect.fetch_aws_budget(path, key)[key]["spent"], 0)


class SplitTests(unittest.TestCase):
    def test_anchor_and_flat_runs(self):
        rows = [[t, 5, 10] for t in range(0, 11, 2)]
        self.assertEqual(collect.compact_history(rows, 3), [rows[1], rows[2], rows[-1]])
        self.assertEqual(collect.compact_history(rows, 4), [rows[2], rows[-1]])
        self.assertEqual(collect.compact_history(rows, 11), rows[-1:])
        self.assertEqual(collect.compact_history([], 1), [])
        costs = [[1, 2], [2, 2], [3, 2], [4, 3], [5, 3]]
        self.assertEqual(collect.compact_history(costs, 1), [costs[0], *costs[2:]])

    def test_reset_changes_and_expiry(self):
        rows = [[1, 5, None], [2, 5, None], [3, 5, 4], [4, 5, 4], [5, 5, 4]]
        self.assertEqual(collect.compact_history(rows, 1), rows)

    def test_split_keeps_state_and_publishes_only_histories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "data.json"
            stamp = "2026-12-20T00:00:00+00:00"
            end = collect.ms(stamp)
            rows = [[end - i, 1, None] for i in range(5, -1, -1)]
            items = {field: {"time": stamp, "period": 2, field: rows} for field in collect.HISTORY_KEYS}
            items.update(dots={"jobs": 1}, duet={"used": 5}, legacy={"history": rows})
            state = {"at": stamp, "items": items, "gcpAttempt": 1}
            output.write_text(json.dumps(state))
            collect.write_split(output, state)
            self.assertEqual(json.loads(output.read_text()), state)
            summary = json.loads((root / "summary.json").read_text())
            self.assertEqual(set(summary), {"at", "items"})
            self.assertEqual(summary["items"]["dots"], items["dots"])
            self.assertEqual(summary["items"]["duet"], items["duet"])
            meters = root / "meters"
            self.assertFalse((meters / "dots.json").exists())
            self.assertEqual(json.loads((meters / "legacy.json").read_text()), items["legacy"])
            for field in collect.HISTORY_KEYS:
                self.assertEqual(summary["items"][field], {"time": stamp, "period": 2})
                published = json.loads((meters / f"{field}.json").read_text())
                self.assertEqual(published[field], [rows[3], rows[5]])


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root / "index.html"
        self.body = "集計".encode() * 100
        self.index.write_bytes(self.body)
        self.server = serve.DashboardServer(("127.0.0.1", 0), self.root)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.client = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(self.client.close)

    def request(self, path="/", method="GET", **headers):
        self.client.request(method, path, headers=headers)
        response = self.client.getresponse()
        body = response.read()
        if method != "HEAD":
            self.assertEqual(int(response.headers["Content-Length"]), len(body))
        if response.status in (200, 304):
            self.assertEqual(response.headers["Cache-Control"], "no-cache")
            self.assertEqual(response.headers["Vary"], "Accept-Encoding")
            self.assertTrue(response.headers["ETag"])
        return response, body

    def test_keep_alive_and_compression(self):
        response, body = self.request("/?version=1")
        self.assertEqual(response.version, 11)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(body, self.body)
        sock = self.client.sock
        self.assertIsNotNone(sock)
        for encoding in ("gzip;q=0", "br, GZip; q=0.0", "xgzip", "identity"):
            response, body = self.request(**{"Accept-Encoding": encoding})
            self.assertIsNone(response.headers["Content-Encoding"])
            self.assertEqual(body, self.body)
        with patch("serve.gzip.compress", wraps=gzip.compress) as compress:
            for encoding in ("gzip", "br, GZIP;q=0.7"):
                response, body = self.request(**{"Accept-Encoding": encoding})
                self.assertEqual(response.headers["Content-Encoding"], "gzip")
                self.assertEqual(gzip.decompress(body), self.body)
                self.assertIs(self.client.sock, sock)
            compress.assert_called_once()
        head, empty = self.request(method="HEAD", **{"Accept-Encoding": "gzip"})
        self.assertEqual(head.status, 200)
        self.assertEqual(head.headers["Content-Length"], str(len(body)))
        self.assertEqual(empty, b"")
        self.assertEqual(self.request(method="POST")[0].status, 405)

    def test_revalidate(self):
        response, _ = self.request()
        tag = response.headers["ETag"]
        st = self.index.stat()
        self.assertEqual(tag, f'"{st.st_mtime_ns:x}-{st.st_size:x}"')
        for token in (tag, "W/" + tag, '"other", W/' + tag, "*"):
            response, body = self.request(**{"If-None-Match": token})
            self.assertEqual(response.status, 304)
            self.assertEqual(response.headers["ETag"], tag)
            self.assertEqual(body, b"")
        self.index.write_bytes(b"updated")
        response, body = self.request(**{"If-None-Match": tag, "Accept-Encoding": "gzip"})
        self.assertEqual(response.status, 200)
        self.assertNotEqual(response.headers["ETag"], tag)
        self.assertIsNone(response.headers["Content-Encoding"])
        self.assertEqual(body, b"updated")

    def test_only_regular_files(self):
        (self.root / ".hidden").write_bytes(b"hidden")
        (self.root / "meters").mkdir()
        (self.root / "meters/test.json").write_bytes(b"{}")
        (self.root / "link").symlink_to(self.index)
        (self.root / "alias").symlink_to(self.root / "meters")
        for path in ("/../", "/%2e%2e/index.html", "/.hidden", "/meters", "/meters/",
                     "/meters%2f..%2findex.html", "/link", "/alias/test.json", "/%00"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0].status, 404)
        response, body = self.request("/meters/test.json?x")
        self.assertEqual(response.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(body, b"{}")

    def test_cache_evicts_old_files(self):
        for i in range(65):
            (self.root / f"{i}.json").write_bytes(self.body)
            response, body = self.request(f"/{i}.json", **{"Accept-Encoding": "gzip"})
            self.assertEqual(response.status, 200)
            self.assertEqual(gzip.decompress(body), self.body)
        self.assertEqual(len(self.server.cache), 64)
        self.assertNotIn("0.json", [key[0] for key in self.server.cache])
