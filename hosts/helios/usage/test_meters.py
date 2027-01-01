import base64
import hashlib
import datetime as dt
import gzip
import http.client
import threading
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

# The ids and accounts of the example file stand in for the real ones.
os.environ["LLM_USAGE_CONFIG"] = str(Path(__file__).with_name("config.example.toml"))

import history
import board_tasks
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
        self.assertEqual(url, "https://notebook.google.com/notebook/00000000-0000-0000-0000-000000000000"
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
        self.enterContext(patch.object(collect, "AWS_CREDITS_CONFIG", {}))

    def row(self, seconds, **changes):
        at = dt.datetime.fromisoformat(self.stamp) - dt.timedelta(seconds=seconds)
        return {"created_at": at.isoformat(), "status": "succeeded", "cost": "0",
                "model": "glm-5.3-flash", "input_tokens": 1000000, **changes}

    def quota(self, label="Max Unlimited", used_percent=0, resets_at=None):
        window = {"id": "unlimited", "kind": "other", "label": "Unlimited refill",
                  "usedPercent": used_percent}
        if resets_at is not None:
            window["resetsAt"] = resets_at
        return {"version": 1, "accounts": [{"id": "org_1", "label": label, "windows": [window]}]}

    def test_quota_bucket_and_paginated_spend_rate(self):
        self.api.side_effect = [
            self.quota("Max Unlimited", 45.8, "2026-12-21T12:55:00.250Z"),
            self.catalog,
            {"has_more": True, "data": [
                self.row(300, cached_tokens=1000000, output_tokens=250000,
                         reasoning_tokens=100000),  # $0.75
                self.row(0, cost="0.01"), self.row(0, status="failed"),
                self.row(0, model="unknown"), self.row(0, model="shared"),
            ]},
            {"has_more": False, "data": [
                self.row(900, input_tokens=4000000),
                self.row(901),
            ]},
        ]
        data = collect.fetch_boundless(self.output)
        common = dict(time=self.stamp, reset=None, period=5 * 3600000, refill=3)
        self.assertEqual(data["boundlessBucket"], dict(
            **common, used=2.748, limit=6, fullAt="2026-12-21T12:55:00+00:00"))
        # Include the $4 burst exactly 15 minutes ago, excluding the earlier $1.
        self.assertEqual(data["boundlessRate"], dict(**common, rate=19, rateWindow=15))
        self.assertEqual(self.api.call_args_list[0].args, (
            "https://api.inference.boundless.network/v1/quota", "test"))
        start = collect.ms(self.stamp) // 1000 - 900
        for n in (1, 2):
            url, key = self.api.call_args_list[n + 1].args
            self.assertTrue(url.endswith(f"requests?start={start}&limit=100&page={n}"))
            self.assertEqual(key, "test")
        self.assertEqual(len(self.api.call_args_list[1].args), 1)

    def test_mega_bucket_and_cached_catalog(self):
        cache = self.root / "boundless-catalog.json"
        cache.write_text(json.dumps(self.catalog))
        self.api.side_effect = [
            self.quota("Mega Unlimited ($10.00 Team credits)", 0),
            {"data": [self.row(7200, model="a/shared", cached_tokens=2000000)]},
        ]
        data = collect.fetch_boundless(self.output)
        bucket = data["boundlessBucket"]
        self.assertEqual((bucket["used"], bucket["limit"], bucket["refill"]), (0, 18, 9))
        self.assertNotIn("fullAt", bucket)
        rate = data["boundlessRate"]
        self.assertEqual((rate["rate"], rate["refill"]), (0, 9))
        self.api.side_effect = OSError()
        with patch("collect.time.time", return_value=cache.stat().st_mtime + 21601):
            self.assertIn("glm-5.3-flash", collect.boundless_rates(cache))
        self.assertEqual(self.api.call_count, 3)

    def test_quota_omits_full_at_when_plan_is_ending(self):
        self.api.side_effect = [
            self.quota("Max Unlimited", 25),
            self.catalog,
            {"data": [self.row(0)]},
        ]
        data = collect.fetch_boundless(self.output)
        self.assertEqual(data["boundlessRate"]["rate"], 4)
        self.assertEqual(data["boundlessBucket"]["used"], 1.5)
        self.assertEqual(data["boundlessBucket"]["limit"], 6)
        self.assertNotIn("fullAt", data["boundlessBucket"])

    def test_record_spend_rate(self):
        at = collect.ms(self.stamp)
        period = 5 * 3600000
        first = [at - 2 * period, 3, None]
        items = {"rate": {"rateHistory": [[first[0] - 1, 5, None], first]}}
        for rate in (7, 2.3456):
            record(items, "rate", dict(time=self.stamp, period=period, rate=rate, reset=None))
        self.assertEqual(items["rate"]["rateHistory"], [first, [at, 2.3456, None]])

    def test_reject_inactive_or_unsupported_plan(self):
        invalid = [
            {},
            {"accounts": []},
            {"accounts": [{"label": "Max Unlimited", "windows": []}]},
            {"accounts": [{"label": "Max", "windows": [{"id": "plan", "usedPercent": 10}]}]},
            self.quota("Pro Unlimited", 10),
            self.quota("Max Unlimited", -0.1),
            self.quota("Max Unlimited", 100.1),
            self.quota("Max Unlimited", True),
            self.quota("Max Unlimited", "10"),
            self.quota("Max Unlimited", 10, "2026-12-21T12:55:00"),
            self.quota("Max Unlimited", 10, ""),
        ]
        for quota in invalid:
            with self.subTest(quota=quota):
                self.api.return_value = quota
                with self.assertRaises(ValueError):
                    collect.fetch_boundless(self.output)

    @patch("collect.gcp_access_token", return_value="token")
    def test_gcp_pending_only_for_missing_table(self, token):
        self.api.side_effect = HTTPError("url", 404, "missing", {}, None)
        result = collect.fetch_gcp()
        self.assertEqual(result["gcp"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            spent=0.0, budget=5.0, gross=0.0, credit=0.0, net=0.0, pending=True))
        self.assertEqual(result["gcpCredit"], dict(
            time=self.stamp, reset=collect.GCP_CREDIT_RESET, period=collect.GCP_CREDIT_PERIOD,
            left=100.0, remaining=47159.0, limit=47159.0, pending=True))
        self.api.assert_called_once()
        self.assertTrue(self.api.call_args.args[0].endswith("/tables/" + collect.GCP_TABLE))
        self.api.side_effect = HTTPError("url", 403, "denied", {}, None)
        with self.assertRaises(HTTPError):
            collect.fetch_gcp()

    def test_gcp_project_comes_from_the_service_account(self):
        account = self.root / "sa.json"
        account.write_text('{"project_id": "from-account"}')
        self.assertEqual(collect.gcp_project(account), "example-project")
        with patch.dict(collect.SETTINGS, {"gcp": {}}):
            self.assertEqual(collect.gcp_project(account), "from-account")

    @patch("collect.gcp_access_token", return_value="token")
    def test_gcp_query(self, token):
        row = {"f": [{"v": "123.456"}, {"v": "-23.45"}, {"v": "-15.140518"}]}
        self.api.side_effect = [{}, {"jobComplete": True, "rows": [row]}]
        result = collect.fetch_gcp()
        self.assertEqual(result["gcp"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            spent=100.01, budget=5.0, gross=123.46, credit=23.45, net=100.01))
        self.assertEqual(result["gcpCredit"], dict(
            time=self.stamp, reset=collect.GCP_CREDIT_RESET, period=collect.GCP_CREDIT_PERIOD,
            left=99.97, remaining=47143.86, limit=47159.0))
        body = self.api.call_args.kwargs["body"]
        self.assertEqual(body["location"], "asia-northeast1")
        self.assertFalse(body["useLegacySql"])
        self.assertTrue(body["useQueryCache"])
        self.assertIn("invoice.month = FORMAT_TIMESTAMP('%Y%m', CURRENT_TIMESTAMP(), 'UTC')", body["query"])
        self.assertIn("c.type = 'PROMOTION'", body["query"])
        self.assertIn("LOWER(COALESCE(c.full_name, c.name, '')) LIKE '%free trial%'", body["query"])
        self.assertEqual(body["query"].count("invoice.month"), 1)
        self.assertEqual(body["query"].count("IF(currency = 'USD', 1.0, NULLIF(currency_conversion_rate, 0))"), 2)
        for gross, credits, free in (("NaN", "0", "0"), ("1", "-inf", "0"), ("1", "0", "NaN")):
            invalid = {"f": [{"v": gross}, {"v": credits}, {"v": free}]}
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

    def test_board_live_and_anchor(self):
        path = self.root / "history.json"
        points = [dict(at=f"2026-12-{day}T12:00:00Z", o=day, r=2) for day in (19, 18, 17, 20)]
        points.append(dict(points[0], r=3))
        path.write_text(json.dumps(dict(points=points)))
        counts = dict(waiting=1, ready=3, claimed=1, blocked=2)
        board = collect.fetch_board(path, counts.pop)["board"]
        self.assertEqual(counts, {})
        self.assertEqual(board["time"], self.stamp)
        self.assertEqual((board["open"], board["running"], board["blocked"]), (4, 1, 2))
        self.assertEqual(board["boardHistory"], [
            [collect.ms(points[i]["at"]), points[i]["o"], points[i]["r"]] for i in (1, 4, 3)
        ] + [[collect.ms(self.stamp), 4, 1]])

    def test_board_live_failure(self):
        point = dict(at=self.stamp, o=7, r=0, b=3)
        self.output.write_text(json.dumps(dict(points=[point])))
        for error in (OSError(), http.client.IncompleteRead(b""), ValueError(), KeyError("token")):
            with self.subTest(error=error):
                count = Mock(side_effect=error)
                board = collect.fetch_board(self.output, count)["board"]
                count.assert_called_once_with("waiting")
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

    @patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": ""})
    @patch("collect.subprocess.check_output", return_value="secret\n")
    def test_gists_share_one_token(self, check_output):
        collect.github_token.cache_clear()
        self.addCleanup(collect.github_token.cache_clear)
        week = dict(used_percent=30, resets_at=self.stamp)
        usage = dict(updated_at=self.stamp, weekly=week)
        self.api.side_effect = lambda url, key=None: (
            usage if url == "https://raw.test/muse" else {"files": {
                "codex-usage.json": {"truncated": False, "content": json.dumps(usage)},
                "muse-usage.json": {"truncated": True, "content": "{", "raw_url": "https://raw.test/muse"},
            }})
        with collect.ThreadPoolExecutor(max_workers=5) as pool:
            items = list(pool.map(lambda name: collect.read(name, "abc"), ("codex", "muse") * 5))
        self.assertEqual({item["left"] for item in items}, {70})
        check_output.assert_called_once_with(["gh", "auth", "token"], timeout=5, text=True)
        self.api.assert_any_call("https://api.github.com/gists/abc", "secret")
        self.api.assert_any_call("https://raw.test/muse")
        with self.assertRaises(KeyError):
            collect.read("devin", "abc")

    @patch("collect.subprocess.check_output")
    def test_github_token_sources(self, check_output):
        self.addCleanup(collect.github_token.cache_clear)
        for environ, expected in (({"GH_TOKEN": "a", "GITHUB_TOKEN": "b"}, "a"),
                                  ({"GH_TOKEN": "", "GITHUB_TOKEN": "b"}, "b")):
            collect.github_token.cache_clear()
            with self.subTest(environ=environ), patch.dict(os.environ, environ):
                self.assertEqual(collect.github_token(), expected)
        check_output.assert_not_called()
        for failure in ({"return_value": "\n"}, {"side_effect": subprocess.CalledProcessError(1, "gh")}):
            collect.github_token.cache_clear()
            check_output.configure_mock(**failure)
            with (self.subTest(failure=failure), patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": ""}),
                  self.assertRaises(collect.FETCH_ERRORS)):
                collect.gist_json("abc", "codex-usage.json")
        self.api.assert_not_called()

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
        keys = ("boundlessRate", "boundlessBucket", "modal", "kaggleGpu", "elevenLabs", "fishAudio")
        keys += ("xcodeCloud", "easBuildIos", "easBuildTotal", "vercelGateway", "awsPersonal", "awsCompany")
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
        t3 = dict(time=self.stamp, period=86400000, running=1, done=2,
                  t3History=[[collect.ms(self.stamp), 1, 2]])
        pick = {
            "pickModelProvider": dict(
                time=self.stamp, period=86400000, total=1, recentTotal=1, fallback=0,
                keys=list(collect.PICK_PROVIDER_KEYS), totals=[0, 0, 1, 0, 0, 0],
                recentTotals=[0, 0, 1, 0, 0, 0], topRoutes=[["opus-codex", 1]],
                recentRoutes=[["opus-codex", 1]],
                pickHistory=[[collect.ms(self.stamp), 0, 0, 1, 0, 0, 0]],
            ),
            "pickModelClass": dict(
                time=self.stamp, period=86400000, total=1, recentTotal=1, fallback=0,
                keys=list(collect.PICK_CLASS_KEYS), totals=[0, 1, 0, 0, 0, 0],
                recentTotals=[0, 1, 0, 0, 0, 0], topRoutes=[["opus-codex", 1]],
                recentRoutes=[["opus-codex", 1]],
                pickHistory=[[collect.ms(self.stamp), 0, 1, 0, 0, 0, 0]],
            ),
        }
        with (patch("collect.fetch_board", side_effect=[{"board": board}, OSError(), OSError(), OSError()]),
              patch("collect.fetch_t3_threads", return_value={"t3Threads": t3}),
              patch("collect.fetch_pick_model", return_value=pick),
              patch("collect.fetch_sysmon", side_effect=[online, offline, online, online]),
              patch("collect.read", return_value=dict(time=self.stamp, period=1, left=50)),
              patch("collect.update_browsers"), patch("collect.update_duet"),
              patch("collect.fetch_elevenlabs", side_effect=OSError()),
              patch("collect.fetch_xcode_cloud", side_effect=OSError()),
              patch("collect.fetch_eas_build", side_effect=OSError()),
              patch("collect.fetch_fish_audio", side_effect=OSError()),
              patch("collect.fetch_modal", side_effect=OSError()),
              patch("collect.fetch_cloudferro", side_effect=OSError()),
              patch("collect.fetch_vercel_gateway", side_effect=OSError()),
              patch("collect.fetch_aws_budget", side_effect=OSError()),
              patch("collect.fetch_kaggle", side_effect=OSError()),
              patch("collect.fetch_cloudflare_account", side_effect=OSError()),
              patch("collect.fetch_gcp") as gcp, patch("collect.time.time") as clock,
              patch("collect.sys.stderr")):
            clock.return_value = 10000
            reset, period = collect.calendar_month(self.stamp)
            gcp.return_value = {
                "gcp": dict(time=self.stamp, period=period, reset=reset,
                            spent=0, budget=5.0, gross=12, credit=12, net=0),
                "gcpCredit": dict(time=self.stamp, period=collect.GCP_CREDIT_PERIOD,
                                  reset=collect.GCP_CREDIT_RESET, left=100.0,
                                  remaining=47159.0, limit=47159.0),
            }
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
        key = self.root / ".config/app-store-connect/keys/AuthKey_test.p8"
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


class EasBuildTests(unittest.TestCase):
    stamp = "2026-12-21T12:00:00+00:00"
    start = "2026-12-01T00:00:00.000Z"
    end = "2027-01-01T00:00:00.000Z"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.token = self.root / "expo-token"
        self.token.write_text("  secret-token\n")
        self.enterContext(patch("collect.now", return_value=self.stamp))
        self.api = self.enterContext(patch("collect.api_json"))

    def response(self, *, used=13, limit=30, builds=None, overage=None):
        return {"data": {"account": {"byName": {
            "usageMetrics": {"byBillingPeriod": {
                "billingPeriod": {"start": self.start, "end": self.end},
                "planMetrics": [
                    {"serviceMetric": "LOCAL_BUILDS", "value": 0, "limit": 10},
                    {"serviceMetric": "BUILDS", "value": used, "limit": limit},
                ],
                "overageMetrics": overage if overage is not None else [
                    {"serviceMetric": "BUILDS", "value": 3,
                     "metadata": {"__typename": "AccountUsageEASBuildMetadata",
                                  "waiverType": "FAST_FAILED_BUILD"}},
                ],
            }},
            "appsPaginated": {"edges": [
                {"node": {"slug": "app", "builds": builds or []}},
            ]},
        }}}}

    def test_normal_ios_and_total_remaining(self):
        builds = [
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-12-08T17:26:28.640Z"},
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-12-08T05:52:08.277Z"},
            {"platform": "IOS", "status": "ERRORED", "createdAt": "2026-12-08T04:52:07.745Z"},
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-12-01T00:00:00.000Z"},
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2027-01-01T00:00:00.000Z"},
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-11-30T23:59:59.999Z"},
            {"platform": "ANDROID", "status": "FINISHED", "createdAt": "2026-12-08T17:00:00.000Z"},
            {"platform": "IOS", "status": "IN_PROGRESS", "createdAt": "2026-12-08T18:00:00.000Z"},
        ]
        self.api.return_value = self.response(used=3, limit=30, builds=builds)
        result = collect.fetch_eas_build(token_path=self.token)
        period = collect.ms(self.end) - collect.ms(self.start)
        ios = result["easBuildIos"]
        total = result["easBuildTotal"]
        self.assertEqual((ios["usedIos"], ios["limitIos"]), (3, 15.0))
        self.assertEqual((ios["usedTotal"], ios["limitTotal"]), (3, 30.0))
        self.assertEqual(ios["left"], 80.0)
        self.assertEqual(total["left"], 90.0)
        self.assertEqual((ios["reset"], ios["period"]), (self.end, period))
        self.assertEqual((total["reset"], total["period"]), (self.end, period))
        self.assertEqual(total["waived"], 3.0)
        self.assertEqual(ios["time"], self.stamp)
        # Boundary: start included, end and previous month excluded, errored and non-iOS ignored.

    def test_clamps_ios_count_to_total_and_reads_waivers(self):
        builds = [{"platform": "IOS", "status": "FINISHED",
                   "createdAt": "2026-12-08T00:00:00.000Z"} for _ in range(10)]
        self.api.return_value = self.response(used=5, limit=30, builds=builds, overage=[
            {"serviceMetric": "BUILDS", "value": 2,
             "metadata": {"waiverType": "FAST_FAILED_BUILD"}},
            {"serviceMetric": "BUILDS", "value": 4, "metadata": {"waiverType": "OTHER"}},
            {"serviceMetric": "LOCAL_BUILDS", "value": 9,
             "metadata": {"waiverType": "FAST_FAILED_BUILD"}},
        ])
        result = collect.fetch_eas_build(token_path=self.token)
        self.assertEqual(result["easBuildIos"]["usedIos"], 5)
        self.assertEqual(result["easBuildIos"]["left"], 66.67)
        self.assertEqual(result["easBuildTotal"]["left"], 83.33)
        self.assertEqual(result["easBuildTotal"]["waived"], 6.0)

    def test_waiver_and_errored_builds_are_excluded_from_ios_usage(self):
        builds = [
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-12-02T00:00:00.000Z"},
            {"platform": "IOS", "status": "ERRORED", "createdAt": "2026-12-03T00:00:00.000Z"},
            {"platform": "IOS", "status": "FINISHED", "createdAt": "2026-12-04T00:00:00.000Z"},
        ]
        self.api.return_value = self.response(used=2, limit=30, builds=builds, overage=[
            {"serviceMetric": "BUILDS", "value": 1,
             "metadata": {"waiverType": "FAST_FAILED_BUILD"}},
        ])
        result = collect.fetch_eas_build(token_path=self.token)
        self.assertEqual(result["easBuildIos"]["usedIos"], 2)
        self.assertEqual(result["easBuildTotal"]["waived"], 1.0)
        self.assertEqual(result["easBuildIos"]["usedTotal"], 2.0)

    def test_query_and_headers(self):
        self.api.return_value = self.response(builds=[])
        result = collect.fetch_eas_build(token_path=self.token, account_name="custom-org", limit_ios=10.0)
        args, kwargs = self.api.call_args
        self.assertEqual(args[0], "https://api.expo.dev/graphql")
        self.assertEqual(args[1], "secret-token")
        self.assertEqual(kwargs["headers"], {"User-Agent": "llm-usage/1.0"})
        self.assertEqual(kwargs["body"]["variables"], {
            "accountName": "custom-org", "date": "2026-12-21T12:00:00.000Z",
        })
        self.assertIn("appsPaginated(first: 50)", kwargs["body"]["query"])
        self.assertIn("byBillingPeriod", kwargs["body"]["query"])
        self.assertEqual(result["easBuildIos"]["limitIos"], 10.0)
        self.assertEqual(result["easBuildIos"]["left"], 100.0)
        self.api.return_value = self.response(builds=[])
        collect.fetch_eas_build(token_path=self.token)
        self.assertEqual(self.api.call_args.kwargs["body"]["variables"]["accountName"], "example-org")

    def test_missing_token_and_http_or_graphql_errors(self):
        with self.assertRaises(OSError):
            collect.fetch_eas_build(token_path=self.root / "missing")
        self.token.write_text("  \n")
        with self.assertRaises(ValueError):
            collect.fetch_eas_build(token_path=self.token)
        self.api.assert_not_called()
        self.token.write_text("token")
        self.api.side_effect = HTTPError(collect.EAS_GRAPHQL_URL, 403, "forbidden", {}, None)
        with self.assertRaises(HTTPError):
            collect.fetch_eas_build(token_path=self.token)
        self.api.side_effect = None
        self.api.return_value = {"errors": [{"message": "denied"}]}
        with self.assertRaises(ValueError):
            collect.fetch_eas_build(token_path=self.token)
        self.api.return_value = {"data": {"account": {"byName": None}}}
        with self.assertRaises(ValueError):
            collect.fetch_eas_build(token_path=self.token)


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

    def test_sync_colab_reset_from_google_ai_credits(self):
        reset = "2027-01-30T00:24:00+09:00"
        period = 31 * 86400000
        sample = {"time": self.stamp, "reset": None, "period": 30 * 86400000, "balance": 2000.0}
        items = {"googleAiCredits": {"reset": reset, "period": period}}
        synced = collect.sync_colab_reset(items, sample)
        self.assertEqual((synced["reset"], synced["period"]), (reset, period))
        self.assertIsNone(sample["reset"])
        # Keep an explicit reset, ignore past resets, and ignore missing credits.
        explicit = dict(sample, reset="2027-02-01T00:00:00+00:00")
        self.assertEqual(collect.sync_colab_reset(items, explicit), explicit)
        self.assertEqual(collect.sync_colab_reset({}, sample), sample)
        past = {"googleAiCredits": {"reset": "2026-12-01T00:00:00+00:00", "period": period}}
        self.assertEqual(collect.sync_colab_reset(past, sample), sample)
        # Browser group update attaches the reset to colab's balanceHistory.
        state = {"items": items}
        with patch("collect.time.time", return_value=10000):
            update_browser(state, "colabAttempt", ("colab",), lambda: {"colab": dict(sample)})
        self.assertEqual(state["items"]["colab"]["reset"], reset)
        self.assertEqual(state["items"]["colab"]["period"], period)
        self.assertEqual(state["items"]["colab"]["balanceHistory"], [[collect.ms(self.stamp), 2000.0, collect.ms(reset)]])


class CloudFerroTests(unittest.TestCase):
    stamp = "2026-12-28T12:00:00+00:00"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.token = self.root / "cloudferro-refresh.token"
        self.token.write_text("old-refresh\n")
        os.chmod(self.token, 0o600)
        self.enterContext(patch("collect.now", return_value=self.stamp))

    @staticmethod
    def token_reply(payload):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        return response

    def test_fetch_rotates_token_atomically_and_parses_wallet(self):
        urlopen = self.enterContext(patch("collect.urllib.request.urlopen"))
        urlopen.return_value = self.token_reply({
            "access_token": "access-1", "refresh_token": "new-refresh",
        })
        api = self.enterContext(patch("collect.api_json", return_value={
            "id": 10000, "type": "PPU", "value": "249.50000000000000000000", "status": "active",
        }))
        data = collect.fetch_cloudferro(self.token, wallet_id="10000")["cloudferro"]
        self.assertEqual(data, dict(
            time=self.stamp, reset=collect.CLOUDFERRO_CREDIT_RESET,
            period=collect.CLOUDFERRO_CREDIT_PERIOD,
            left=99.8, remaining=249.5, limit=collect.CLOUDFERRO_CREDIT_GRANT_EUR,
        ))
        self.assertEqual(self.token.read_text(), "new-refresh\n")
        self.assertEqual(self.token.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith(".tmp")], [])
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, collect.CLOUDFERRO_TOKEN_URL)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(parse_qs(request.data.decode()), {
            "grant_type": ["refresh_token"],
            "client_id": ["my-portal"],
            "refresh_token": ["old-refresh"],
        })
        self.assertEqual(request.get_header("Origin"), collect.CLOUDFERRO_ORIGIN)
        self.assertEqual(request.get_header("Content-type"), "application/x-www-form-urlencoded")
        api.assert_called_once_with(
            "https://wekeoelasticity.cloudferro.com/api/wallets/10000", "access-1",
            headers={"Accept": "application/json"},
        )

    def test_rotation_survives_wallet_failure_and_replace_is_atomic(self):
        urlopen = self.enterContext(patch("collect.urllib.request.urlopen"))
        urlopen.return_value = self.token_reply({
            "access_token": "access-2", "refresh_token": "rotated",
        })
        self.enterContext(patch("collect.api_json", side_effect=OSError("wallet down")))
        with self.assertRaises(OSError):
            collect.fetch_cloudferro(self.token, wallet_id=10000)
        self.assertEqual(self.token.read_text(), "rotated\n")

        self.token.write_text("old-refresh\n")
        urlopen.return_value = self.token_reply({
            "access_token": "access-3", "refresh_token": "lost",
        })
        with patch("collect.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                collect.fetch_cloudferro(self.token, wallet_id=10000)
        self.assertEqual(self.token.read_text(), "old-refresh\n")
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith(".tmp")], [])

    def test_missing_config_invalid_responses_and_balance(self):
        self.assertEqual(collect.CLOUDFERRO_WALLET_ID, "10000")
        self.assertEqual(collect.CLOUDFERRO_CREDIT_GRANT_EUR, 250.0)
        self.assertEqual(collect.CLOUDFERRO_CREDIT_PERIOD,
                         collect.ms("2027-06-28T23:59:59Z") - collect.ms("2026-12-28T10:04:07Z"))
        urlopen = self.enterContext(patch("collect.urllib.request.urlopen"))
        api = self.enterContext(patch("collect.api_json"))
        with self.assertRaises(ValueError):
            collect.fetch_cloudferro(self.token, wallet_id="")
        urlopen.assert_not_called()

        self.token.write_text("  \n")
        with self.assertRaises(ValueError):
            collect.fetch_cloudferro(self.token, wallet_id=10000)
        urlopen.assert_not_called()

        self.token.write_text("refresh\n")
        for payload in ({}, {"access_token": ""}, {"refresh_token": "x"}, []):
            urlopen.return_value = self.token_reply(payload)
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                collect.fetch_cloudferro(self.token, wallet_id=10000)
            api.assert_not_called()

        urlopen.return_value = self.token_reply({"access_token": "access"})
        for body in ({"value": "-0.01"}, {"value": "NaN"}, {"value": "inf"}, {"value": "bad"}, {}, []):
            api.return_value = body
            with self.subTest(body=body), self.assertRaises(ValueError):
                collect.fetch_cloudferro(self.token, wallet_id=10000)

    def test_due_interval_and_errors(self):
        base = dt.datetime.fromisoformat(self.stamp)

        def at(seconds):
            return (base + dt.timedelta(seconds=seconds)).isoformat()

        cases = (
            (None, True), ({}, True), ("not-a-dict", True),
            ({"time": self.stamp}, False),
            ({"time": at(-3539)}, False),
            ({"time": at(-3540)}, True),
            ({"time": at(1)}, True),
            ({"time": "bad"}, True),
            ({"time": self.stamp, "error": True}, True),
        )
        for meter, expected in cases:
            with self.subTest(meter=meter), patch("collect.now", return_value=self.stamp):
                self.assertEqual(collect.cloudferro_due(meter), expected)

    def test_api_job_requires_wallet_and_token_file(self):
        widget = self.root / "widget"
        widget.write_text("")
        output = self.root / "data.json"
        with patch.object(collect, "AWS_CREDITS_CONFIG", {}), \
             patch.object(collect, "CLOUDFERRO_TOKEN_PATH", self.token):
            with patch.object(collect, "CLOUDFERRO_WALLET_ID", ""):
                self.assertNotIn(("cloudferro",), collect.api_jobs(widget, output))
            with patch.object(collect, "CLOUDFERRO_WALLET_ID", "10000"):
                self.assertIn(("cloudferro",), collect.api_jobs(widget, output))
        self.token.unlink()
        with patch.object(collect, "AWS_CREDITS_CONFIG", {}), \
             patch.object(collect, "CLOUDFERRO_TOKEN_PATH", self.token), \
             patch.object(collect, "CLOUDFERRO_WALLET_ID", "10000"):
            self.assertNotIn(("cloudferro",), collect.api_jobs(widget, output))

    def test_api_jobs_merges_configured_usage_gists(self):
        widget = self.root / "widget"
        widget.write_text(
            'url: "https://gist.githubusercontent.com/conao3/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/raw/claude-usage.json"\n'
            'url: "https://gist.githubusercontent.com/conao3/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb/raw/muse-usage.json"\n'
            'url: "https://gist.githubusercontent.com/conao3/cccccccccccccccccccccccccccccccc/raw/antigravity-usage.json"\n'
        )
        output = self.root / "data.json"
        configured = {
            "codex": "dddddddddddddddddddddddddddddddd",
            "devin": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        }
        with patch.dict(collect.SETTINGS, {"gists": configured}), \
             patch.object(collect, "AWS_CREDITS_CONFIG", {}):
            jobs = collect.api_jobs(widget, output)
        for name in ("claude", "codex", "devin", "muse", "antigravity"):
            self.assertIn((name,), jobs)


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

    @patch("collect.now", return_value="2026-12-19T00:00:00+00:00")
    @patch("collect.urllib.request.urlopen")
    def test_aws_budget_skips_pre_credit_budget(self, urlopen, now):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials"
            path.write_text(json.dumps(dict(account_id="123456789012", access_key_id="example",
                                            secret_access_key="secret")))
            response = urlopen.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"Budgets": [
                {"BudgetName": "KiroPreCredit", "TimeUnit": "MONTHLY", "BudgetType": "COST",
                 "CostTypes": {"IncludeCredit": False},
                 "CalculatedSpend": {"ActualSpend": {"Amount": "99"}}},
                {"BudgetName": "Main", "TimeUnit": "MONTHLY", "BudgetType": "COST",
                 "CostTypes": {"IncludeCredit": True},
                 "CalculatedSpend": {"ActualSpend": {"Amount": "4.2"}}},
            ]})
            self.assertEqual(collect.fetch_aws_budget(path, "awsCompany")["awsCompany"]["spent"], 4.2)
            response.read.return_value = json.dumps({"Budgets": [
                {"TimeUnit": "MONTHLY", "BudgetType": "COST",
                 "CostTypes": {"IncludeCredit": False},
                 "CalculatedSpend": {"ActualSpend": {"Amount": "7"}}},
            ]})
            self.assertEqual(collect.fetch_aws_budget(path, "awsCompany")["awsCompany"]["spent"], 7.0)


class AwsCreditsTests(unittest.TestCase):
    stamp = "2026-12-21T12:00:00+00:00"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.creds = self.root / "creds.json"
        self.creds.write_text(json.dumps(dict(
            account_id="123456789012", access_key_id="example", secret_access_key="secret")))
        self.enterContext(patch("collect.now", return_value=self.stamp))
        self.urlopen = self.enterContext(patch("collect.urllib.request.urlopen"))
        self.response = self.urlopen.return_value.__enter__.return_value

    def credit(self, **changes):
        credit = {
            "creditId": "10000000001",
            "description": "AWS promotion - Kiro Pro Plus 2026",
            "applicableProductNames": ["Kiro"],
            "creditStatus": "ENABLED",
            "initialAmount": {"currencyAmount": "960.000000", "currencyCode": "USD"},
            "availableAmount": {"currencyAmount": "960.000000", "currencyCode": "USD"},
            "remainingAmount": {"currencyAmount": "960.000000", "currencyCode": "USD"},
            "estimatedAmount": {"currencyAmount": "960.000000", "currencyCode": "USD"},
            "startDate": 1796083200.0,
            "endDate": 1830297599,
        }
        credit.update(changes)
        return credit

    def respond(self, credits):
        self.response.read.return_value = json.dumps({"credits": credits}).encode()

    def test_fetch_signs_billing_request_and_returns_credit_meter(self):
        self.assertEqual(collect.AWS_CREDITS_CONFIG["kiroCredit"][1], "Kiro")
        self.respond([self.credit()])
        data = collect.fetch_aws_credits(self.creds, "kiroCredit")["kiroCredit"]
        self.assertEqual(data, dict(
            time=self.stamp, reset="2027-12-31T23:59:59+00:00", period=34214399000,
            left=100.0, remaining=960.0, limit=960.0, monthsLeft=13,
        ))
        req = self.urlopen.call_args.args[0]
        self.assertEqual(req.full_url, "https://billing.us-east-1.api.aws/")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Content-type"), "application/x-amz-json-1.1")
        self.assertEqual(req.get_header("X-amz-target"), "AWSBilling.GetCredits")
        self.assertEqual(json.loads(req.data), {
            "accountId": "123456789012",
            "startDate": 1782302400,
            "endDate": 1797854400,
            "payerAccountFlag": True,
        })
        self.assertEqual(req.get_header("Authorization"),
                         "AWS4-HMAC-SHA256 Credential=example/20261221/us-east-1/billing/aws4_request, "
                         "SignedHeaders=content-type;host;x-amz-date;x-amz-target, "
                         "Signature=0662594c1111e3812257b71aa841a7dc02a491cf000117188b85274528aaf6aa")
        self.assertEqual(self.urlopen.call_args.kwargs["timeout"], 18)

    def test_estimated_amount_and_remaining_fallbacks(self):
        def mutate(fn):
            credit = self.credit()
            fn(credit)
            return credit

        def drop(*keys):
            def apply(credit):
                for key in keys:
                    credit.pop(key, None)
            return apply

        cases = [
            (mutate(lambda c: c.update(estimatedAmount={"currencyAmount": "300"})), 300.0),
            (mutate(drop("estimatedAmount")), 960.0),
            (mutate(lambda c: c.update(estimatedAmount={"currencyAmount": "NaN"})), 960.0),
            (mutate(lambda c: c.update(estimatedAmount={"currencyAmount": "bad"})), 960.0),
            (mutate(lambda c: (drop("estimatedAmount")(c), c.update(remainingAmount={"currencyAmount": "400"}))), 400.0),
            (mutate(lambda c: (drop("estimatedAmount", "remainingAmount")(c),
                               c.update(availableAmount={"currencyAmount": "250"}))), 250.0),
            (mutate(lambda c: (drop("remainingAmount")(c),
                               c.update(estimatedAmount={"currencyAmount": "bad"},
                                        availableAmount={"currencyAmount": "250"}))), 250.0),
        ]
        for credit, expected in cases:
            with self.subTest(credit=credit):
                self.respond([credit])
                data = collect.fetch_aws_credits(self.creds, "kiroCredit")["kiroCredit"]
                self.assertEqual(data["remaining"], expected)
                self.assertEqual(data["left"], round(min(100.0, 100.0 * expected / 960.0), 2))

    def test_product_filter_cancelled_and_active_preference(self):
        self.respond([
            self.credit(applicableProductNames=["Different"], initialAmount={"currencyAmount": "999"}),
            self.credit(creditStatus="CANCELLED", initialAmount={"currencyAmount": "888"}),
            self.credit(applicableProductNames=["kiro"], initialAmount={"currencyAmount": "100"},
                        estimatedAmount={"currencyAmount": "80"}),
        ])
        data = collect.fetch_aws_credits(self.creds, "kiroCredit", product="KIRO")["kiroCredit"]
        self.assertEqual((data["limit"], data["remaining"], data["left"]), (100.0, 80.0, 80.0))
        with self.assertRaisesRegex(ValueError, "No matching AWS credits"):
            collect.fetch_aws_credits(self.creds, "kiroCredit", product="Other")

        expired = self.credit(
            creditStatus="ENABLED", startDate=1796083200.0, endDate=1797681600,
            initialAmount={"currencyAmount": "999"}, estimatedAmount={"currencyAmount": "999"},
        )
        exhausted = self.credit(
            creditStatus="EXHAUSTED", initialAmount={"currencyAmount": "100"},
            estimatedAmount={"currencyAmount": "0"},
        )
        self.respond([expired, exhausted])
        data = collect.fetch_aws_credits(self.creds, "kiroCredit")["kiroCredit"]
        self.assertEqual((data["limit"], data["remaining"], data["left"]), (100.0, 0.0, 0.0))

        old = self.credit(
            creditStatus="ENABLED", startDate=500, endDate=2000,
            initialAmount={"currencyAmount": "50"}, estimatedAmount={"currencyAmount": "25"},
        )
        self.respond([
            self.credit(creditStatus="CANCELLED", startDate=100, endDate=3000),
            old,
        ])
        data = collect.fetch_aws_credits(self.creds, "kiroCredit")["kiroCredit"]
        self.assertEqual((data["limit"], data["remaining"], data["left"]), (50.0, 25.0, 50.0))
        self.assertEqual(data["period"], 1500000)

    def test_monthly_allocation_and_rebalancing(self):
        cases = [
            ("2027-01-15T12:00:00+00:00", {}, 12, 960.0, 0.0, 80.0,
             "2027-02-01T00:00:00+00:00", 31 * 86400000),
            ("2027-01-20T12:00:00+00:00",
             {"remainingAmount": {"currencyAmount": "960"},
              "estimatedAmount": {"currencyAmount": "925"}},
             12, 925.0, 35.0, 80.0, "2027-02-01T00:00:00+00:00", 31 * 86400000),
            ("2027-02-10T12:00:00+00:00",
             {"remainingAmount": {"currencyAmount": "920"},
              "estimatedAmount": {"currencyAmount": "920"}},
             11, 920.0, 0.0, 83.64, "2027-03-01T00:00:00+00:00", 28 * 86400000),
            ("2027-12-10T12:00:00+00:00",
             {"remainingAmount": {"currencyAmount": "100"},
              "estimatedAmount": {"currencyAmount": "100"}},
             1, 100.0, 0.0, 100.0, "2028-01-01T00:00:00+00:00", 31 * 86400000),
        ]
        for stamp, changes, months, remaining, spent, budget, reset, period in cases:
            with self.subTest(stamp=stamp):
                with patch("collect.now", return_value=stamp):
                    self.respond([self.credit(**changes)])
                    result = collect.fetch_aws_credits(
                        self.creds, "kiroCredit",
                        monthly_key="kiroMonthly", credit_rate=0.04,
                    )
                self.assertEqual(result["kiroCredit"]["monthsLeft"], months)
                self.assertEqual(result["kiroMonthly"], dict(
                    time=stamp, reset=reset, period=period,
                    spent=spent, budget=budget, monthsLeft=months,
                    creditRemaining=remaining, creditLimit=960.0, creditRate=0.04,
                ))

    def test_monthly_budget_name_reads_actual_spend(self):
        def reply(body):
            ctx = MagicMock()
            ctx.__enter__.return_value.read.return_value = json.dumps(body).encode()
            return ctx

        stamp = "2027-01-15T12:00:00+00:00"
        credit = self.credit(
            remainingAmount={"currencyAmount": "960"},
            estimatedAmount={"currencyAmount": "900"},
        )
        self.urlopen.side_effect = [
            reply({"credits": [credit]}),
            reply({"Budgets": [
                {"BudgetName": "Kiro", "TimeUnit": "MONTHLY", "BudgetType": "COST",
                 "CalculatedSpend": {"ActualSpend": {"Amount": "35.0"}}},
            ]}),
        ]
        with patch("collect.now", return_value=stamp):
            result = collect.fetch_aws_credits(
                self.creds, "kiroCredit", monthly_key="kiroMonthly",
                credit_rate=0.04, budget_name="Kiro",
            )
        monthly = result["kiroMonthly"]
        # month_start = min(960, 900 + 35) = 935; 935 / 12 = 77.916... -> 77.92
        self.assertEqual(monthly["spent"], 35.0)
        self.assertEqual(monthly["budget"], 77.92)
        self.assertEqual(monthly["creditRemaining"], 900.0)
        req = self.urlopen.call_args.args[0]
        self.assertEqual(req.get_header("X-amz-target"), "AWSBudgetServiceGateway.DescribeBudgets")

        # A spent amount that would exceed the credit limit clamps month_start to the limit.
        self.urlopen.side_effect = [
            reply({"credits": [credit]}),
            reply({"Budgets": [
                {"BudgetName": "Kiro", "TimeUnit": "MONTHLY", "BudgetType": "COST",
                 "CalculatedSpend": {"ActualSpend": {"Amount": "100.0"}}},
            ]}),
        ]
        with patch("collect.now", return_value=stamp):
            result = collect.fetch_aws_credits(
                self.creds, "kiroCredit", monthly_key="kiroMonthly",
                credit_rate=0.04, budget_name="Kiro",
            )
        self.assertEqual(result["kiroMonthly"]["spent"], 100.0)
        self.assertEqual(result["kiroMonthly"]["budget"], 80.0)

        # A missing budget falls back to the GetCredits estimate.
        self.urlopen.side_effect = [
            reply({"credits": [credit]}),
            reply({"Budgets": []}),
        ]
        with patch("collect.now", return_value=stamp):
            result = collect.fetch_aws_credits(
                self.creds, "kiroCredit", monthly_key="kiroMonthly",
                credit_rate=0.04, budget_name="Missing",
            )
        self.assertEqual(result["kiroMonthly"]["spent"], 60.0)
        self.assertEqual(result["kiroMonthly"]["budget"], 80.0)

    def test_missing_and_invalid_credits(self):
        for body in ({}, {"credits": []}, {"credits": "bad"}):
            self.response.read.return_value = json.dumps(body).encode()
            with self.subTest(body=body), self.assertRaises(ValueError):
                collect.fetch_aws_credits(self.creds, "kiroCredit")
        self.respond([self.credit()])
        with self.assertRaisesRegex(ValueError, "No matching AWS credits"):
            collect.fetch_aws_credits(self.creds, "kiroCredit", product="Other")

        def without(*keys):
            credit = self.credit()
            for key in keys:
                credit.pop(key, None)
            return credit

        invalid = [
            self.credit(initialAmount={"currencyAmount": "0"}),
            self.credit(initialAmount={"currencyAmount": "-1"}),
            self.credit(initialAmount={"currencyAmount": "NaN"}),
            self.credit(estimatedAmount={"currencyAmount": "-0.01"}),
            self.credit(estimatedAmount={"currencyAmount": "NaN"},
                        remainingAmount={"currencyAmount": "NaN"},
                        availableAmount={"currencyAmount": "NaN"}),
            self.credit(startDate=2000, endDate=1000),
            self.credit(startDate=2000, endDate=2000),
            self.credit(startDate="bad"),
            without("initialAmount"),
            without("estimatedAmount", "remainingAmount", "availableAmount"),
        ]
        for credit in invalid:
            with self.subTest(credit=credit):
                self.respond([credit])
                with self.assertRaises(ValueError):
                    collect.fetch_aws_credits(self.creds, "kiroCredit")

    def test_due_interval(self):
        base = dt.datetime.fromisoformat(self.stamp)

        def at(seconds):
            return (base + dt.timedelta(seconds=seconds)).isoformat()

        cases = (
            (None, True), ({}, True), ("not-a-dict", True),
            ({"time": self.stamp}, False),
            ({"time": at(-3539)}, False),
            ({"time": at(-3540)}, True),
            ({"time": at(1)}, True),
            ({"time": "bad"}, True),
            ({"time": self.stamp, "error": True}, True),
        )
        for meter, expected in cases:
            with self.subTest(meter=meter), patch("collect.now", return_value=self.stamp):
                self.assertEqual(collect.aws_credits_due(meter), expected)

    def test_api_jobs_and_update_api_due_gating(self):
        widget = self.root / "widget"
        widget.write_text("")
        dashboard = self.root / "dashboard"
        meters = dashboard / "meters"
        meters.mkdir(parents=True)
        output = dashboard / "data.json"
        config = {"kiroCredit": (self.creds, "Kiro")}
        with patch.object(collect, "AWS_CREDITS_CONFIG", config):
            self.assertIn(("kiroCredit",), collect.api_jobs(widget, output))
            self.creds.unlink()
            self.assertNotIn(("kiroCredit",), collect.api_jobs(widget, output))

        meter = dict(time=self.stamp, reset="2027-12-31T23:59:59+00:00", period=1000,
                     left=50, remaining=5, limit=10)
        (meters / "kiroCredit.json").write_text(json.dumps(meter))
        with patch.object(collect, "AWS_CREDITS_CONFIG", config), \
             patch.object(collect, "api_jobs",
                          side_effect=lambda *_: {("kiroCredit",): lambda: {}}), \
             patch.object(collect, "fetch_duet", return_value={"duet": {}}), \
             patch.object(collect, "refresh_meters") as refresh, \
             patch.object(collect, "export_data"):
            collect.update_api(widget, dashboard)
            self.assertFalse(any(call.args[1] == ("kiroCredit",) for call in refresh.call_args_list))
            refresh.reset_mock()
            (meters / "kiroCredit.json").write_text(json.dumps({**meter, "time": "2026-12-21T10:00:00+00:00"}))
            collect.update_api(widget, dashboard)
            self.assertTrue(any(call.args[1] == ("kiroCredit",) for call in refresh.call_args_list))

    def test_api_jobs_and_update_api_with_monthly_key(self):
        self.assertIn("kiroMonthly", collect.ACTIVE_KEYS)
        widget = self.root / "widget"
        widget.write_text("")
        dashboard = self.root / "dashboard"
        meters = dashboard / "meters"
        meters.mkdir(parents=True)
        output = dashboard / "data.json"
        config = {"kiroCredit": (self.creds, "Kiro", "kiroMonthly", 0.04, None)}
        with patch.object(collect, "AWS_CREDITS_CONFIG", config):
            self.assertIn(("kiroCredit", "kiroMonthly"), collect.api_jobs(widget, output))

        meter = dict(time=self.stamp, reset="2027-12-31T23:59:59+00:00", period=1000,
                     left=50, remaining=5, limit=10)
        (meters / "kiroCredit.json").write_text(json.dumps(meter))
        with patch.object(collect, "AWS_CREDITS_CONFIG", config), \
             patch.object(collect, "api_jobs",
                          side_effect=lambda *_: {("kiroCredit", "kiroMonthly"): lambda: {}}), \
             patch.object(collect, "fetch_duet", return_value={"duet": {}}), \
             patch.object(collect, "refresh_meters") as refresh, \
             patch.object(collect, "export_data"):
            collect.update_api(widget, dashboard)
            self.assertTrue(any(call.args[1] == ("kiroCredit", "kiroMonthly")
                                for call in refresh.call_args_list))
            refresh.reset_mock()
            (meters / "kiroMonthly.json").write_text(json.dumps(meter))
            collect.update_api(widget, dashboard)
            self.assertFalse(any(call.args[1] == ("kiroCredit", "kiroMonthly")
                                 for call in refresh.call_args_list))


class CloudflareTests(unittest.TestCase):
    stamp = "2026-12-21T12:00:00+00:00"
    midnight = "2026-12-22T00:00:00+00:00"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "cloudflare"
        self.enterContext(patch("collect.now", return_value=self.stamp))

    def write_token(self, token, expiration="unset", profile="personal"):
        self.config.mkdir(parents=True, exist_ok=True)
        data = {"oauth_token": token}
        if expiration != "unset":
            data["expiration_time"] = expiration
        (self.config / f"{profile}.json").write_text(json.dumps(data))

    def account(self, requests=None, neurons=None, r2=None):
        workers = [] if requests is None else [{"sum": {"requests": requests}}]
        ai = [] if neurons is None else [{"sum": {"totalNeurons": neurons}}]
        entry = {"workersInvocationsAdaptive": workers, "aiInferenceAdaptiveGroups": ai}
        if r2 is not None:
            entry["r2StorageAdaptiveGroups"] = r2 if isinstance(r2, list) else [{"dimensions": {"date": "2026-12-21", "bucketName": "b"}, "max": r2}]
        return {"data": {"viewer": {"accounts": [entry]}}}

    def test_utc_day(self):
        self.assertEqual(collect.utc_day(self.stamp), (self.midnight, 86400000))
        self.assertEqual(collect.utc_day("2026-12-31T23:59:59+00:00"),
                         ("2027-01-01T00:00:00+00:00", 86400000))
        self.assertEqual(collect.utc_day(self.midnight), ("2026-12-23T00:00:00+00:00", 86400000))

    def test_accounts_cover_every_cf_key(self):
        keys = {f"cf{kind}{label}"
                for label, _, _, r2 in collect.CF_ACCOUNTS
                for kind in ("Workers", "Ai") + (("R2",) if r2 else ())}
        self.assertEqual(sorted(keys), sorted(collect.CF_KEYS))

    @patch("collect.subprocess.run")
    def test_valid_cached_token_skips_refresh(self, run):
        far = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=2)).isoformat()
        self.write_token("cached", far)
        self.assertEqual(collect.cf_access_token("personal", self.config), "cached")
        run.assert_not_called()

    @patch("collect.subprocess.run")
    def test_stale_tokens_refresh_and_reread(self, run):
        def refresh(*args, **kwargs):
            self.write_token("fresh", (dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)).isoformat())

        run.side_effect = refresh
        for expiration in (
            dt.datetime.now(dt.UTC) + dt.timedelta(minutes=3),  # Near expiry.
            None,  # No expiration_time at all.
        ):
            with self.subTest(expiration=expiration):
                run.reset_mock()
                self.write_token("stale", expiration.isoformat() if expiration else "unset")
                self.assertEqual(collect.cf_access_token("personal", self.config), "fresh")
                run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command, ["cf", "auth", "whoami", "--profile", "personal"])
        self.assertEqual(run.call_args.kwargs["env"]["CF_SEND_TELEMETRY"], "0")
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertEqual(run.call_args.kwargs["timeout"], 25)
        self.assertIs(run.call_args.kwargs["stdout"], subprocess.DEVNULL)

        # A still-valid token is refreshed anyway when forced.
        run.reset_mock()
        self.write_token("valid", (dt.datetime.now(dt.UTC) + dt.timedelta(hours=2)).isoformat())
        self.assertEqual(collect.cf_access_token("personal", self.config, force_refresh=True), "fresh")
        run.assert_called_once()

        # A refresh that still yields no token fails loudly.
        run.side_effect = lambda *args, **kwargs: self.write_token("", None)
        with self.assertRaises(ValueError):
            collect.cf_access_token("personal", self.config, force_refresh=True)

    @patch("collect.cf_access_token", return_value="tok")
    def test_main_account_fetches_daily_quotas_only(self, token):
        with patch("collect.api_json", return_value=self.account(requests=25000, neurons=2500)) as api:
            samples = collect.fetch_cloudflare_account("Main", "personal", "acct-main")
        self.assertEqual(api.call_args.args[:2], (collect.CF_GRAPHQL_URL, "tok"))
        body = api.call_args.args[2]
        self.assertIn("workersInvocationsAdaptive", body["query"])
        self.assertIn("aiInferenceAdaptiveGroups", body["query"])
        self.assertNotIn("r2StorageAdaptiveGroups", body["query"])
        self.assertEqual(body["variables"], {
            "accountTag": "acct-main",
            "dayStart": "2026-12-21T00:00:00+00:00",
            "dayEnd": self.stamp,
            "monthStart": "2026-12-01T00:00:00+00:00",
        })
        self.assertEqual(samples, {
            "cfWorkersMain": dict(time=self.stamp, reset=self.midnight, period=86400000,
                                  left=75.0, remaining=75000, limit=100000),
            "cfAiMain": dict(time=self.stamp, reset=self.midnight, period=86400000,
                             left=75.0, remaining=7500.0, limit=10000),
        })

    @patch("collect.cf_access_token", return_value="tok")
    def test_sub_account_adds_r2_storage(self, token):
        # 6 days of 5 GB in a 31-day December = 30 / 31 = 0.97 GB-month; deleted before today (12-21).
        r2 = [
            {"dimensions": {"date": f"2026-12-0{day}", "bucketName": "b"},
             "max": {"payloadSize": 4_600_000_000, "metadataSize": 400_000_000, "objectCount": 2371}}
            for day in range(1, 7)
        ]
        with patch("collect.api_json", return_value=self.account(40000, 5000.0, r2)) as api:
            samples = collect.fetch_cloudflare_account("Sub", "work", "acct-sub", True)
        self.assertIn("r2StorageAdaptiveGroups", api.call_args.args[2]["query"])
        self.assertEqual(samples["cfWorkersSub"], dict(
            time=self.stamp, reset=self.midnight, period=86400000,
            left=60.0, remaining=60000, limit=100000))
        self.assertEqual(samples["cfAiSub"], dict(
            time=self.stamp, reset=self.midnight, period=86400000,
            left=50.0, remaining=5000.0, limit=10000))
        self.assertEqual(samples["cfR2Sub"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            left=90.3, usedGb=0.97, limitGb=10.0, currentGb=0.0, objects=0))

    @patch("collect.cf_access_token", return_value="tok")
    def test_empty_datasets_report_full_quotas(self, token):
        with patch("collect.api_json", return_value=self.account()):
            samples = collect.fetch_cloudflare_account("Sub", "work", "acct-sub", True)
        self.assertEqual(samples["cfWorkersSub"]["left"], 100.0)
        self.assertEqual(samples["cfWorkersSub"]["remaining"], 100000)
        self.assertEqual(samples["cfAiSub"]["left"], 100.0)
        self.assertEqual(samples["cfAiSub"]["remaining"], 10000.0)
        self.assertEqual(samples["cfR2Sub"], dict(
            time=self.stamp, reset="2027-01-01T00:00:00+00:00", period=31 * 86400000,
            left=100.0, usedGb=0.0, limitGb=10.0, currentGb=0.0, objects=0))

    @patch("collect.cf_access_token")
    def test_expired_credentials_retry_once_with_a_fresh_token(self, token):
        token.return_value = "tok"
        denied = HTTPError(collect.CF_GRAPHQL_URL, 401, "denied", {}, None)
        with patch("collect.api_json", side_effect=[denied, self.account(requests=1000)]) as api:
            samples = collect.fetch_cloudflare_account("Main", "personal", "acct-main")
        self.assertEqual(api.call_count, 2)
        self.assertEqual(token.call_count, 2)
        self.assertEqual(token.call_args_list[0].args, ("personal", collect.CF_CONFIG_DIR))
        self.assertTrue(token.call_args_list[1].kwargs.get("force_refresh"))
        self.assertEqual(samples["cfWorkersMain"]["remaining"], 99000)
        for code in (401, 403):
            with patch("collect.api_json", side_effect=HTTPError(collect.CF_GRAPHQL_URL, code, "no", {}, None)):
                with patch("collect.cf_access_token", side_effect=["tok", "fresh"]) as refresh:
                    with self.assertRaises(HTTPError):
                        collect.fetch_cloudflare_account("Main", "personal", "acct-main")
                    self.assertEqual(refresh.call_count, 2)
        with patch("collect.api_json", side_effect=HTTPError(collect.CF_GRAPHQL_URL, 500, "boom", {}, None)):
            with self.assertRaises(HTTPError):
                collect.fetch_cloudflare_account("Main", "personal", "acct-main")

    @patch("collect.cf_access_token", return_value="tok")
    def test_graphql_errors_and_account_mismatch_raise(self, token):
        for data in (
            {"errors": [{"message": "boom"}]},
            {"data": {"viewer": {"accounts": []}}},
            {"data": {"viewer": {"accounts": [{}, {}]}}},
        ):
            with self.subTest(data=data):
                with patch("collect.api_json", return_value=data):
                    with self.assertRaises(ValueError):
                        collect.fetch_cloudflare_account("Main", "personal", "acct-main")


class T3ThreadsTests(unittest.TestCase):
    stamp = "2026-12-22T12:00:00+00:00"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "statev2.sqlite"
        self.meters = self.root / "meters"
        self.meters.mkdir()
        self.meter = self.meters / "t3Threads.json"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
            CREATE TABLE orchestration_v2_projection_threads (
              thread_id TEXT PRIMARY KEY,
              payload_json TEXT,
              deleted_at TEXT,
              archived_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_runs (
              thread_id TEXT,
              status TEXT,
              ordinal INTEGER,
              completed_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_runtime_requests (
              thread_id TEXT,
              status TEXT
            );
            CREATE TABLE orchestration_v2_projection_subagents (
              thread_id TEXT,
              child_thread_id TEXT,
              status TEXT
            );
            CREATE TABLE orchestration_v2_projection_provider_threads (
              thread_id TEXT,
              payload_json TEXT
            );
            CREATE INDEX orchestration_v2_projection_threads_active_shell_idx
              ON orchestration_v2_projection_threads (deleted_at, archived_at);
            CREATE INDEX orchestration_v2_projection_runs_thread_idx
              ON orchestration_v2_projection_runs (thread_id, ordinal);
            CREATE INDEX orchestration_v2_projection_runtime_requests_thread_idx
              ON orchestration_v2_projection_runtime_requests (thread_id, status);
            CREATE INDEX orchestration_v2_projection_subagents_thread_idx
              ON orchestration_v2_projection_subagents (thread_id, status);
            CREATE INDEX orchestration_v2_projection_provider_threads_thread_idx
              ON orchestration_v2_projection_provider_threads (thread_id);
        """)
        self.conn.commit()

    def add_thread(self, thread_id, payload=None, deleted_at=None, archived_at=None):
        self.conn.execute(
            "INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, ?)",
            (thread_id, json.dumps(payload or {}), deleted_at, archived_at),
        )
        self.conn.commit()

    def add_run(self, thread_id, status, ordinal=1, completed_at=None):
        self.conn.execute(
            "INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?)",
            (thread_id, status, ordinal, completed_at),
        )
        self.conn.commit()

    def add_request(self, thread_id, status="pending"):
        self.conn.execute(
            "INSERT INTO orchestration_v2_projection_runtime_requests VALUES (?, ?)",
            (thread_id, status),
        )
        self.conn.commit()

    def add_subagent(self, thread_id, child_thread_id, status="completed"):
        self.conn.execute(
            "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?)",
            (thread_id, child_thread_id, status),
        )
        self.conn.commit()

    def add_provider(self, thread_id, pending):
        self.conn.execute(
            "INSERT INTO orchestration_v2_projection_provider_threads VALUES (?, ?)",
            (thread_id, json.dumps({"pendingBackgroundTasks": pending})),
        )
        self.conn.commit()

    def test_running_waiting_done_and_filters(self):
        future = "2026-12-22T13:00:00+00:00"
        past = "2026-12-22T11:00:00+00:00"

        running_ids = []
        for status in collect.T3_ACTIVE_RUN_STATUSES:
            thread_id = f"active-{status}"
            running_ids.append(thread_id)
            self.add_thread(thread_id)
            self.add_run(thread_id, status)
        self.add_thread("active-sub")
        self.add_run("active-sub", "completed")
        self.add_subagent("active-sub", "child-running", "running")
        running_ids.append("active-sub")
        self.add_thread("bg-task")
        self.add_run("bg-task", "completed")
        self.add_provider("bg-task", [{"id": "task"}])
        running_ids.append("bg-task")
        self.add_thread("expired-snooze", {"snoozedUntil": past})
        self.add_run("expired-snooze", "running")
        running_ids.append("expired-snooze")
        self.add_thread("bad-snooze", {"snoozedUntil": "not-a-date"})
        self.add_run("bad-snooze", "running")
        running_ids.append("bad-snooze")

        waiting_ids = []
        for thread_id in ("pending-user-input", "pending-approval"):
            waiting_ids.append(thread_id)
            self.add_thread(thread_id)
            self.add_run(thread_id, "running")
            self.add_request(thread_id, "pending")
        self.add_thread("child-pending")
        self.add_run("child-pending", "running")
        self.add_subagent("child-pending", "child-2", "completed")
        self.add_request("child-2", "pending")
        waiting_ids.append("child-pending")
        self.add_thread("snoozed-pending", {"snoozedUntil": future})
        self.add_run("snoozed-pending", "completed")
        self.add_request("snoozed-pending", "pending")
        waiting_ids.append("snoozed-pending")

        done_ids = []
        for status in ("completed", "interrupted", "cancelled"):
            thread_id = f"done-{status}"
            done_ids.append(thread_id)
            self.add_thread(thread_id)
            self.add_run(thread_id, status)
        self.add_thread("bg-empty")
        self.add_run("bg-empty", "completed")
        self.add_provider("bg-empty", [])
        done_ids.append("bg-empty")

        self.add_thread("settled", {"settledOverride": "settled"})
        self.add_run("settled", "completed")
        self.add_thread("archived", archived_at="2026-12-22T10:00:00+00:00")
        self.add_run("archived", "running")
        self.add_thread("deleted", deleted_at="2026-12-22T10:00:00+00:00")
        self.add_run("deleted", "running")
        self.add_thread("snoozed", {"snoozedUntil": future})
        self.add_run("snoozed", "running")
        self.add_thread("subagent", {"lineage": {"relationshipToParent": "subagent"}})
        self.add_run("subagent", "running")
        self.add_thread("side-chat", {"lineage": {"sideChat": 1}})
        self.add_run("side-chat", "running")
        self.add_thread("child-lineage", {"lineage": {"parentThreadId": "parent"}})
        self.add_run("child-lineage", "running")
        self.add_thread("remote-delegated", {"delegatedFrom": "remote-env"})
        self.add_run("remote-delegated", "running")
        self.add_thread("unstarted")
        self.add_thread("resolved-request")
        self.add_request("resolved-request", "resolved")

        at = collect.ms(self.stamp)
        result = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                          read_eos_rows=lambda: [])["t3Threads"]
        self.assertEqual(result["running"], len(running_ids))
        self.assertEqual(result["waiting"], len(waiting_ids))
        self.assertEqual(result["done"], len(done_ids))
        self.assertEqual(result["helios"], [len(running_ids), len(waiting_ids), len(done_ids)])
        self.assertEqual(result["eos"], [0, 0, 0])
        self.assertNotIn("eosOffline", result)
        self.assertEqual(result["time"], self.stamp)
        self.assertEqual(result["period"], 86400000)
        self.assertEqual(result["t3History"],
                         [[at, len(running_ids), len(waiting_ids), len(done_ids)]])

    def test_unseen_completion_and_failure_classification(self):
        at = collect.ms(self.stamp)
        earlier = "2026-12-22T11:00:00+00:00"
        later = "2026-12-22T13:00:00+00:00"

        def count(last_run, visited=None, completed_at=None, pending=0):
            row = ["t", None, 0, last_run, pending, 0, 0, 0, visited, completed_at]
            return collect._count_t3_rows([row], at)

        # completed_at > lastVisitedAt is an unseen green dot.
        self.assertEqual(count("completed", earlier, later), (0, 1, 0))
        self.assertEqual(count("completed", "not-a-date", earlier), (0, 1, 0))
        # completed_at <= lastVisitedAt is already seen.
        self.assertEqual(count("completed", later, earlier), (0, 0, 1))
        self.assertEqual(count("completed", later, later), (0, 0, 1))
        # A completed thread without a visit never shows the unseen dot.
        self.assertEqual(count("completed", None, earlier), (0, 0, 1))
        self.assertEqual(count("completed", None, None), (0, 0, 1))
        # Failures are unseen until visited after the failure.
        self.assertEqual(count("failed", None, earlier), (0, 1, 0))
        self.assertEqual(count("failed", None, None), (0, 1, 0))
        self.assertEqual(count("failed", earlier, later), (0, 1, 0))
        self.assertEqual(count("failed", later, earlier), (0, 0, 1))
        # Pending approval or user input waits even while a run is active.
        self.assertEqual(count("running", pending=1), (0, 1, 0))
        # Active runs, subagents and background tasks stay running.
        for status in collect.T3_ACTIVE_RUN_STATUSES:
            self.assertEqual(count(status), (1, 0, 0), status)
        self.assertEqual(collect._count_t3_rows(
            [["t", None, 0, "completed", 0, 1, 0, 0, later, earlier]], at), (1, 0, 0))
        self.assertEqual(collect._count_t3_rows(
            [["t", None, 0, "completed", 0, 0, 0, 1, later, earlier]], at), (1, 0, 0))

    def test_history_rolling_window_and_corrupt_meter(self):
        self.add_thread("active")
        self.add_run("active", "running")
        at = collect.ms(self.stamp)
        prev_time = dt.datetime.fromtimestamp((at - 10000) / 1000, dt.UTC).isoformat()
        old = [at - 86400000 - 5000, 9, 9]
        anchor = [at - 86400000 - 1000, 8, 8]
        inside = [at - 3600000, 2, 1, 1]
        recent = [at - 600000, 3, 1, 1]
        # Legacy 3-element rows upgrade to [at, running, waiting, done].
        self.meter.write_text(json.dumps({
            "time": prev_time, "period": 86400000, "running": 4, "done": 1,
            "t3History": [old, anchor, inside, recent],
        }))
        result = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                          read_eos_rows=lambda: [])["t3Threads"]
        self.assertEqual(result["helios"], [1, 0, 0])
        self.assertEqual(result["eos"], [0, 0, 0])
        self.assertEqual(result["t3History"], [
            [anchor[0], 8, 0, 8], inside, recent, [at - 10000, 4, 0, 1], [at, 1, 0, 0],
        ])
        # 4-element rows and the latest waiting count pass through unchanged.
        self.meter.write_text(json.dumps({
            "time": prev_time, "period": 86400000, "running": 4, "waiting": 2, "done": 1,
            "helios": [1, 0, 1], "eos": [3, 2, 0],
            "t3History": [inside, recent, [at - 10000, 4, 2, 1]],
        }))
        result = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                          read_eos_rows=lambda: [])["t3Threads"]
        self.assertEqual(result["t3History"], [inside, recent, [at - 10000, 4, 2, 1], [at, 1, 0, 0]])
        self.meter.write_text("{")
        corrupt = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                           read_eos_rows=lambda: [])["t3Threads"]
        self.assertEqual(corrupt["t3History"], [[at, 1, 0, 0]])
        missing = collect.fetch_t3_threads(self.db, self.root / "missing.json", now_iso=self.stamp,
                                           read_eos_rows=lambda: [])["t3Threads"]
        self.assertEqual(missing["t3History"], [[at, 1, 0, 0]])

    def test_keys_and_paired_compaction(self):
        self.assertIn("t3Threads", collect.ACTIVE_KEYS)
        self.assertIn("t3Threads", collect.DIRECT_KEYS)
        self.assertIn("t3History", collect.HISTORY_KEYS)
        self.assertIn(sqlite3.Error, collect.FETCH_ERRORS)
        self.assertEqual(collect.LOCAL_FIELDS["t3Threads"],
                         ("running", "waiting", "done", "helios", "eos", "eosOffline"))
        rows = [[10, 2, 0, 1], [11, 2, 0, 1], [12, 2, 0, 1], [13, 2, 0, 2], [14, 2, 0, 2]]
        self.assertEqual(collect.compact_history(rows, 0, paired=True), rows[:1] + rows[2:])
        self.assertEqual(collect.compact_history(rows, 0), rows)
        # Paired compaction keeps changes in the last column (done).
        changing = [[10, 2, 0, 1], [11, 2, 0, 2], [12, 2, 0, 2]]
        self.assertEqual(collect.compact_history(changing, 0, paired=True), changing)
        at = collect.ms(self.stamp)
        history = [[at - 4000, 2, 1, 1], [at - 3000, 2, 1, 1], [at - 2000, 2, 1, 1],
                   [at - 1000, 2, 1, 2], [at, 2, 1, 2]]
        item = dict(time=self.stamp, period=10000, t3History=history)
        self.assertEqual(collect.compact_item(item)["t3History"], history[:1] + history[2:])

    def test_missing_database_and_refresh_local(self):
        with self.assertRaises(FileNotFoundError):
            collect.fetch_t3_threads(self.root / "missing.sqlite", now_iso=self.stamp)
        sample = dict(time=self.stamp, period=86400000, running=1, waiting=0, done=2,
                      t3History=[[collect.ms(self.stamp), 1, 0, 2]])
        collect.refresh_local(self.root, "t3Threads", lambda: sample)
        self.assertEqual(json.loads(self.meter.read_text()), sample)
        later = "2026-12-22T12:00:10+00:00"
        next_sample = {**sample, "time": later,
                       "t3History": [[collect.ms(self.stamp), 1, 0, 2], [collect.ms(later), 1, 0, 2]]}
        collect.refresh_local(self.root, "t3Threads", lambda: next_sample)
        self.assertEqual(json.loads(self.meter.read_text())["time"], self.stamp)
        changed = {**next_sample, "running": 3,
                   "t3History": [[collect.ms(self.stamp), 3, 0, 2], [collect.ms(later), 3, 0, 2]]}
        collect.refresh_local(self.root, "t3Threads", lambda: changed)
        self.assertEqual(json.loads(self.meter.read_text())["running"], 3)
        self.assertEqual(json.loads(self.meter.read_text())["time"], later)
        old = collect.time.time() - 61
        os.utime(self.meter, (old, old))
        final = "2026-12-22T12:01:10+00:00"
        final_sample = {**changed, "time": final,
                        "t3History": [[collect.ms(self.stamp), 3, 0, 2], [collect.ms(final), 3, 0, 2]]}
        collect.refresh_local(self.root, "t3Threads", lambda: final_sample)
        self.assertEqual(json.loads(self.meter.read_text())["time"], final)
        collect.refresh_local(
            self.root, "t3Threads",
            lambda: collect.fetch_t3_threads(self.root / "missing.sqlite", self.meter, self.stamp)["t3Threads"],
        )
        errored = json.loads(self.meter.read_text())
        self.assertTrue(errored["error"])
        self.assertEqual((errored["running"], errored["waiting"], errored["done"]), (3, 0, 2))

    def test_helios_eos_sum(self):
        self.add_thread("local-run")
        self.add_run("local-run", "running")
        self.add_thread("local-done")
        self.add_run("local-done", "completed")
        eos_rows = [
            ["eos-run", None, 0, "running", 0, 0, 0, 0],
            ["eos-sub", None, 0, "completed", 0, 1, 0, 0],
            ["eos-done", None, 0, "completed", 0, 0, 0, 0],
            ["eos-input", None, 0, "running", 1, 0, 0, 0],
        ]
        result = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                          read_eos_rows=lambda: eos_rows)["t3Threads"]
        self.assertEqual((result["running"], result["waiting"], result["done"]), (3, 1, 2))
        self.assertEqual(result["helios"], [1, 0, 1])
        self.assertEqual(result["eos"], [2, 1, 1])
        self.assertNotIn("eosOffline", result)
        self.assertEqual(result["t3History"], [[collect.ms(self.stamp), 3, 1, 2]])

    def test_eos_offline_fallback_and_recovery(self):
        self.add_thread("local-run")
        self.add_run("local-run", "running")
        at = collect.ms(self.stamp)
        self.meter.write_text(json.dumps({
            "time": self.stamp, "period": 86400000, "running": 4, "waiting": 1, "done": 2,
            "helios": [1, 0, 1], "eos": [3, 1, 1], "t3History": [[at - 10000, 4, 1, 2]],
        }))

        def offline():
            raise OSError("eos unreachable")

        result = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                          read_eos_rows=offline)["t3Threads"]
        self.assertTrue(result["eosOffline"])
        self.assertEqual(result["eos"], [3, 1, 1])
        self.assertEqual(result["helios"], [1, 0, 0])
        self.assertEqual((result["running"], result["waiting"], result["done"]), (4, 1, 1))
        self.assertEqual(result["t3History"][-1], [at, 4, 1, 1])

        # A legacy 2-element Eos count [running, done] upgrades to [running, 0, done].
        legacy = self.root / "legacy.json"
        legacy.write_text(json.dumps({
            "time": self.stamp, "period": 86400000, "running": 4, "done": 2,
            "helios": [1, 1], "eos": [3, 1], "t3History": [[at - 10000, 4, 2]],
        }))
        upgraded = collect.fetch_t3_threads(self.db, legacy, now_iso=self.stamp,
                                            read_eos_rows=offline)["t3Threads"]
        self.assertTrue(upgraded["eosOffline"])
        self.assertEqual(upgraded["eos"], [3, 0, 1])
        self.assertEqual((upgraded["running"], upgraded["waiting"], upgraded["done"]), (4, 0, 1))

        fresh = collect.fetch_t3_threads(self.db, self.root / "missing.json", now_iso=self.stamp,
                                         read_eos_rows=offline)["t3Threads"]
        self.assertTrue(fresh["eosOffline"])
        self.assertEqual(fresh["eos"], [0, 0, 0])
        self.assertEqual((fresh["running"], fresh["waiting"], fresh["done"]), (1, 0, 0))

        invalid = self.root / "invalid.json"
        for eos in ([1, -1, 0], [1, "x", 0], [1], "bad"):
            invalid.write_text(json.dumps({
                "time": self.stamp, "period": 86400000, "running": 1, "done": 0,
                "helios": [1, 0, 0], "eos": eos, "t3History": [[at, 1, 0, 0]],
            }))
            fallback = collect.fetch_t3_threads(self.db, invalid, now_iso=self.stamp,
                                                read_eos_rows=offline)["t3Threads"]
            self.assertTrue(fallback["eosOffline"], eos)
            self.assertEqual(fallback["eos"], [0, 0, 0], eos)

        rows = [["eos-done", None, 0, "completed", 0, 0, 0, 0]]
        recovered = collect.fetch_t3_threads(self.db, self.meter, now_iso=self.stamp,
                                             read_eos_rows=lambda: rows)["t3Threads"]
        self.assertNotIn("eosOffline", recovered)
        self.assertEqual(recovered["eos"], [0, 0, 1])
        self.assertEqual((recovered["running"], recovered["waiting"], recovered["done"]), (1, 0, 1))

    def test_refresh_local_rewrites_on_host_and_offline_changes(self):
        def sample(**changes):
            item = dict(time=self.stamp, period=86400000, running=2, waiting=1, done=3,
                        helios=[1, 1, 2], eos=[1, 0, 1],
                        t3History=[[collect.ms(self.stamp), 2, 1, 3]])
            return {**item, **changes}

        def run(item):
            collect.refresh_local(self.root, "t3Threads", lambda: item)
            return json.loads(self.meter.read_text())

        base = run(sample())
        self.assertEqual((base["running"], base["waiting"], base["done"]), (2, 1, 3))
        later = "2026-12-22T12:00:05+00:00"
        self.assertEqual(run(sample(time=later))["time"], self.stamp)
        flipped = run(sample(time=later, helios=[2, 1, 1], eos=[0, 0, 1]))
        self.assertEqual(flipped["time"], later)
        self.assertEqual((flipped["helios"], flipped["eos"]), ([2, 1, 1], [0, 0, 1]))
        offline = run(sample(time=later, helios=[2, 1, 1], eos=[0, 0, 1], eosOffline=True))
        self.assertTrue(offline["eosOffline"])
        online = run(sample(time=later, helios=[2, 1, 1], eos=[0, 0, 1]))
        self.assertNotIn("eosOffline", online)
        self.assertEqual(online["time"], later)
        eos_flip = run(sample(time=later, helios=[2, 1, 1], eos=[1, 0, 0]))
        self.assertEqual(eos_flip["eos"], [1, 0, 0])


class RetentionTests(unittest.TestCase):
    def test_archive_preserves_seed_and_evicted_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "history.json"
            seed = {"at": "2025-01-01", "u": 0}
            state.write_bytes(history.encode({"points": [seed]}))
            points = [{"at": f"2026-01-01T0{i}:00:00Z", "u": i} for i in range(3)]
            for point in points:
                history.append(state, 2, point)
            history.append(state, 2, {"at": "2026-12-01", "u": 4})
            self.assertEqual(json.loads(state.read_text())["points"][0], points[-1])
            archive = root / "archive"
            self.assertEqual(json.loads((archive / "initial.jsonl").read_text()), seed)
            day = archive / "2026-01-01.jsonl"
            self.assertEqual(list(map(json.loads, day.read_text().splitlines())), points)
            before = state.read_bytes()
            with patch("history.os.replace", side_effect=OSError), self.assertRaises(OSError):
                history.append(state, 2, points[0])
            self.assertEqual(state.read_bytes(), before)
            self.assertEqual(list(map(json.loads, day.read_text().splitlines())), points)

    def test_eos_cadence_including_outage(self):
        rows = collect.EosRows()
        with (patch("collect.time.monotonic", side_effect=[1, 11, 61, 71, 121]),
              patch("collect._query_t3_eos", side_effect=[[1], OSError, [2]]) as query):
            self.assertEqual(rows(), [1])
            self.assertEqual(rows(), [1])
            for _ in range(2):
                with self.assertRaises(OSError):
                    rows()
            self.assertEqual(rows(), [2])
            self.assertEqual(query.call_count, 3)


class PickModelTests(unittest.TestCase):
    stamp = "2026-12-22T12:30:00+00:00"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "pick-model"
        (self.state / "peers").mkdir(parents=True)
        self.provider_keys = ["claude", "codex", "boundless", "gemini", "other"]
        self.class_keys = ["fable", "opus", "sonnet", "haiku", "write", "other"]

    @staticmethod
    def event(timestamp, route, cls, fallback=None, ok=True):
        entry = {
            "timestamp": timestamp,
            "result": {"ok": ok, "route": route, "class": cls},
        }
        if fallback is not None:
            entry["decision"] = {"fallback": fallback}
        return json.dumps(entry)

    def write_history(self):
        lines = [
            "",
            '{"timestamp": "2026-12-22T12:00:00+00:00", "result": {"ok": true, "rou',  # mid-append
            self.event("2026-12-22T12:10:00+00:00", "sonnet-boundless", "sonnet", False),
            self.event("2026-12-22T12:20:00+00:00", "opus-claude", "opus", True),
            self.event("2026-12-22T11:20:00+00:00", "write-gemini", "write", False),
            self.event("2026-12-21T15:05:00+00:00", "fable-codex", "fable", True),
            self.event("2026-12-21T14:10:00+00:00", "haiku-boundless", "haiku", False),
            self.event("2026-12-21T13:00:00+00:00", "proofread-gemini", "proofread", False),
            self.event("2026-12-22T12:00:00+00:00", "custom", "weird", False),
            # Outside the 24h window, failed, or malformed entries are ignored.
            self.event("2026-12-21T12:59:59+00:00", "sonnet-boundless", "sonnet", False),
            self.event("2026-12-22T12:30:01+00:00", "sonnet-boundless", "sonnet", False),
            self.event("2026-12-22T12:15:00+00:00", "opus-codex", "opus", False, ok=False),
            json.dumps({"timestamp": "2026-12-22T12:15:00+00:00", "result": {"ok": True, "route": "", "class": "opus"}}),
            json.dumps({"timestamp": "2026-12-22T12:15:00+00:00", "result": {"ok": True, "route": "opus-codex", "class": ""}}),
            json.dumps({"timestamp": "not-a-time", "result": {"ok": True, "route": "opus-codex", "class": "opus"}}),
            json.dumps({"result": {"ok": True, "route": "opus-codex", "class": "opus"}}),
            json.dumps(["not", "an", "object"]),
        ]
        (self.state / "route-history.jsonl").write_text("\n".join(lines) + "\n")
        peers = [
            self.event("2026-12-22T12:05:00+00:00", "haiku-gemini", "haiku", False),
            self.event("2026-12-21T20:00:00+00:00", "sonnet-boundless", "sonnet"),
        ]
        (self.state / "peers" / "conao-nixos-eos.jsonl").write_text("\n".join(peers) + "\n")

    def test_incremental_tail(self):
        path = self.state / "route-history.jsonl"
        line = self.event(self.stamp, "opus-codex", "opus") + "\n"

        def count(stamp=self.stamp):
            return collect.fetch_pick_model(self.state, stamp)["pickModelProvider"]["total"]

        path.write_text(line + line[:8])
        self.assertEqual(count(), 1)
        with patch("collect.json.loads", wraps=json.loads) as loads:
            self.assertEqual(count(), 1)
            loads.assert_not_called()
            with path.open("a") as out:
                out.write(line[8:])
            self.assertEqual(count(), 2)
            self.assertEqual(loads.call_count, 1)
        path.rename(self.state / "route-history.20261222T123000000000Z.jsonl")
        path.write_text(line)
        self.assertEqual(count(), 3)
        path.write_text("")
        self.assertEqual(count(), 2)
        self.assertEqual(count("2026-12-23T13:00:00Z"), 0)

    def test_hourly_bins_provider_and_class_mapping(self):
        self.write_history()
        result = collect.fetch_pick_model(self.state, now_iso=self.stamp)
        self.assertEqual(set(result), {"pickModelProvider", "pickModelClass"})
        end_hour = collect.ms("2026-12-22T12:00:00+00:00")
        start_hour = end_hour - 23 * 3600000

        for key, keys, totals, recent, bins in (
            ("pickModelProvider", self.provider_keys, [1, 1, 3, 3, 1], [1, 0, 1, 1, 1], {
                0: [0, 0, 0, 1, 0],
                1: [0, 0, 1, 0, 0],
                2: [0, 1, 0, 0, 0],
                7: [0, 0, 1, 0, 0],
                22: [0, 0, 0, 1, 0],
                23: [1, 0, 1, 1, 1],
            }),
            ("pickModelClass", self.class_keys, [1, 1, 2, 2, 2, 1], [0, 1, 1, 1, 0, 1], {
                0: [0, 0, 0, 0, 1, 0],
                1: [0, 0, 0, 1, 0, 0],
                2: [1, 0, 0, 0, 0, 0],
                7: [0, 0, 1, 0, 0, 0],
                22: [0, 0, 0, 0, 1, 0],
                23: [0, 1, 1, 1, 0, 1],
            }),
        ):
            item = result[key]
            self.assertEqual(item["time"], self.stamp)
            self.assertEqual(item["period"], 86400000)
            self.assertEqual(item["keys"], keys)
            self.assertEqual(item["total"], 9)
            self.assertEqual(item["recentTotal"], 4)
            self.assertEqual(item["fallback"], 2)
            self.assertEqual(item["totals"], totals)
            self.assertEqual(item["recentTotals"], recent)
            self.assertEqual(item["topRoutes"], [
                ["sonnet-boundless", 2], ["custom", 1], ["fable-codex", 1], ["haiku-boundless", 1],
            ])
            self.assertEqual(item["recentRoutes"], [
                ["custom", 1], ["haiku-gemini", 1], ["opus-claude", 1],
            ])
            history = item["pickHistory"]
            self.assertEqual(len(history), 24)
            self.assertEqual(history[0][0], start_hour)
            self.assertEqual(history[-1][0], end_hour)
            for i, row in enumerate(history):
                self.assertEqual(len(row), len(keys) + 1)
                self.assertEqual(row[0], start_hour + i * 3600000)
                self.assertEqual(row[1:], bins.get(i, [0] * len(keys)), (key, i))

    def test_compaction_preserves_every_hour(self):
        at = collect.ms(self.stamp)
        start_hour = (at // 3600000) * 3600000 - 23 * 3600000
        rows = [[start_hour + i * 3600000, 0, 0, 0, 0, 0] for i in range(24)]
        rows[0][1] = 1
        rows[23][5] = 2
        item = dict(
            time=self.stamp, period=86400000, total=3, recentTotal=2, fallback=0,
            keys=self.provider_keys, totals=[1, 0, 0, 0, 2], recentTotals=[0, 0, 0, 0, 2],
            topRoutes=[["sonnet-boundless", 2]], recentRoutes=[["sonnet-boundless", 2]],
            pickHistory=rows,
        )
        compacted = collect.compact_item(item)
        self.assertEqual(compacted["pickHistory"], rows)
        self.assertEqual(len(compacted["pickHistory"]), 24)
        # Flat non-zero rows would normally collapse; they must survive too.
        flat = [[start_hour + i * 3600000, 1, 1, 0, 0, 0] for i in range(24)]
        self.assertEqual(collect.compact_item({**item, "pickHistory": flat})["pickHistory"], flat)

    def test_keys_and_summary_strips_pick_history(self):
        for key in ("pickModelProvider", "pickModelClass"):
            self.assertIn(key, collect.ACTIVE_KEYS)
            self.assertIn(key, collect.DIRECT_KEYS)
            self.assertEqual(
                collect.LOCAL_FIELDS[key],
                ("total", "recentTotal", "fallback", "totals", "recentTotals", "topRoutes", "recentRoutes"),
            )
        self.assertIn("pickHistory", collect.HISTORY_KEYS)

        self.write_history()
        result = collect.fetch_pick_model(self.state, now_iso=self.stamp)
        directory = self.root / "dashboard"
        meters = directory / "meters"
        meters.mkdir(parents=True)
        for key, item in result.items():
            (meters / f"{key}.json").write_text(json.dumps(item))
        server = serve.DashboardServer(("127.0.0.1", 0), directory)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        client = http.client.HTTPConnection(*server.server_address, timeout=3)
        self.addCleanup(client.close)

        client.request("GET", "/summary.json")
        summary = json.loads(client.getresponse().read())
        for key in ("pickModelProvider", "pickModelClass"):
            self.assertIn(key, summary["items"])
            self.assertNotIn("pickHistory", summary["items"][key])
            self.assertEqual(summary["items"][key]["total"], 9)
        client.request("GET", "/changes?since=0")
        changes = json.loads(client.getresponse().read())
        for key in ("pickModelProvider", "pickModelClass"):
            self.assertEqual(len(changes["items"][key]["pickHistory"]), 24)

    def test_missing_state_dir_and_refresh_local(self):
        with self.assertRaises(FileNotFoundError):
            collect.fetch_pick_model(self.root / "missing-state", now_iso=self.stamp)
        empty = self.root / "empty-state"
        (empty / "peers").mkdir(parents=True)
        with self.assertRaises(FileNotFoundError):
            collect.fetch_pick_model(empty, now_iso=self.stamp)
        # Peers alone are enough to count.
        self.write_history()
        (self.state / "route-history.jsonl").unlink()
        peer_only = collect.fetch_pick_model(self.state, now_iso=self.stamp)
        self.assertEqual(peer_only["pickModelProvider"]["total"], 2)
        self.write_history()

        result = collect.fetch_pick_model(self.state, now_iso=self.stamp)
        dashboard = self.root / "local"
        meters = dashboard / "meters"
        meters.mkdir(parents=True)
        for key in ("pickModelProvider", "pickModelClass"):
            collect.refresh_local(dashboard, key, lambda key=key: result[key])
            self.assertEqual(json.loads((meters / f"{key}.json").read_text())["total"], 9)

        with patch("collect.sys.stderr"):
            collect.refresh_local(
                dashboard, "pickModelProvider",
                lambda: collect.fetch_pick_model(self.root / "missing-state", now_iso=self.stamp)["pickModelProvider"],
            )
        errored = json.loads((meters / "pickModelProvider.json").read_text())
        self.assertTrue(errored["error"])
        self.assertEqual(errored["total"], 9)
        self.assertNotIn("error", json.loads((meters / "pickModelClass.json").read_text()))

        actions = collect.local_actions(dashboard)
        self.assertEqual(len(actions), 4)
        with patch("collect.sys.stderr"), patch("collect.fetch_pick_model", side_effect=FileNotFoundError("missing")):
            actions[3]()
        for key in ("pickModelProvider", "pickModelClass"):
            self.assertTrue(json.loads((meters / f"{key}.json").read_text())["error"], key)
        updated = {key: {**item, "total": 10} for key, item in result.items()}
        with patch("collect.fetch_pick_model", return_value=updated) as fetch:
            actions[3]()
        fetch.assert_called_once_with()
        for key in ("pickModelProvider", "pickModelClass"):
            item = json.loads((meters / f"{key}.json").read_text())
            self.assertEqual(item["total"], 10)
            self.assertNotIn("error", item)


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
                # pickHistory has 24 fixed hourly rows and never compacts.
                if field == "pickHistory":
                    self.assertEqual(published[field], rows)
                else:
                    self.assertEqual(published[field], [rows[3], rows[5]])


class BoardTasksTests(unittest.TestCase):
    def setUp(self):
        self.config = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(self.config)))
        self.requests = requests = []
        self.reply = reply = {"status": 200, "body": {"tasks": [{}, {}], "cursor": "9"}}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers["Authorization"]))
                self.send_response(reply["status"])
                self.end_headers()
                self.wfile.write(json.dumps(reply["body"]).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/api/board"
        self.enterContext(patch("board_tasks.BOARD_URL", self.url))

    def write_token(self, token):
        name = hashlib.sha256(self.url.encode()).hexdigest()[:32]
        path = self.config / "board/local" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(url=self.url, token=token)))

    def test_request_matches_vb(self):
        self.write_token("first")
        self.assertEqual(board_tasks.count_tasks("ready"), 2)
        self.write_token("second")  # vb serve restarted.
        self.assertEqual(board_tasks.task_page("completed", after="9"), self.reply["body"])
        self.assertEqual([auth for _, auth in self.requests], ["Bearer first", "Bearer second"])
        urls = [urlsplit(path) for path, _ in self.requests]
        self.assertEqual({url.path for url in urls}, {"/api/board/tasks"})
        self.assertEqual([parse_qs(url.query) for url in urls], [
            dict(channel=["work/"], state=["ready"], limit=["500"]),
            dict(channel=["work/"], state=["completed"], limit=["500"], after=["9"]),
        ])

    def test_failures_raise(self):
        with self.assertRaises(FileNotFoundError):
            board_tasks.count_tasks("ready")
        self.write_token("test")
        self.reply["body"] = {"tasks": None}
        with self.assertRaises(ValueError):
            board_tasks.count_tasks("ready")
        self.reply["status"] = 401
        with self.assertRaises(HTTPError) as caught:
            board_tasks.count_tasks("ready")
        caught.exception.close()


class DotsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(
            os.environ, XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data")))
        self.get = self.enterContext(patch("collect.get"))
        self.queue = self.root / "data/cwire/dots/agent001/queue"
        self.queue.mkdir(parents=True)
        self.configure('{"Profile":"agent001"}')

    def configure(self, text):
        path = self.root / "config/cwire/dots-queue.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_worker_lock(self):
        lock = self.queue / "worker.lock"
        self.assertFalse(collect.dots_status()["WorkerRunning"])
        self.assertFalse(lock.exists())
        lock.touch()
        self.assertFalse(collect.dots_status()["WorkerRunning"])
        # A record lock never conflicts within one process, so another one holds it.
        holder = subprocess.Popen(
            [sys.executable, "-c", "import fcntl, sys\n"
             "lock = open(sys.argv[1], 'r+'); fcntl.lockf(lock, fcntl.LOCK_EX)\n"
             "print('locked', flush=True); sys.stdin.read()", str(lock)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline(), "locked\n")
            for _ in range(2):  # Checking leaves the holder's lock in place.
                self.assertTrue(collect.dots_status()["WorkerRunning"])
        finally:
            holder.communicate()
        self.assertFalse(collect.dots_status()["WorkerRunning"])
        self.get.assert_not_called()

    def test_jobs(self):
        self.assertEqual(collect.dots_status(), {"Capacity": 6, "WorkerRunning": False, "Jobs": []})
        jobs = [dict(JobId=str(i), Status="Running", Text="t", Token="k", DotId="d") for i in range(2)]
        (self.queue / "active.json").write_text(json.dumps(jobs))
        self.assertEqual(collect.dots_status()["Jobs"],
                         [dict(JobId="0", Status="Running"), dict(JobId="1", Status="Running")])
        sample = collect.read("dots", None)
        self.assertEqual({key: sample[key] for key in ("jobs", "capacity", "running")},
                         dict(jobs=2, capacity=6, running=False))
        for text in ("[", "{}"):
            (self.queue / "active.json").write_text(text)
            with self.assertRaises(ValueError):
                collect.dots_status()
        self.get.assert_not_called()

    def test_other_configs_run_cwire(self):
        self.get.return_value = {"Capacity": 4, "WorkerRunning": True, "Jobs": [{}]}
        for text in ('{"Host":"helios"}', '{"Host":"helios","Profile":"agent001"}', '{"Profile":"../x"}',
                     '{"Profile":""}', "{}", "[]", "{", None):
            with self.subTest(text=text):
                if text is None:
                    (self.root / "config/cwire/dots-queue.json").unlink()
                else:
                    self.configure(text)
                self.assertEqual(collect.dots_status(), self.get.return_value)
                self.get.assert_called_once_with("cwire", "dots", "status")
                self.get.reset_mock()


class MeterFileTests(unittest.TestCase):
    stamp = "2026-12-20T00:00:00+00:00"
    intervals = Path(__file__).with_name("browser-intervals.toml")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.meters = self.root / "meters"
        self.meters.mkdir()
        self.legacy = self.root / "data.json"
        self.at = collect.ms(self.stamp)
        stderr = patch("collect.sys.stderr")
        stderr.start()
        self.addCleanup(stderr.stop)

    def read(self, key):
        return json.loads((self.meters / f"{key}.json").read_text())

    def write(self, key, item, age=0):
        path = self.meters / f"{key}.json"
        path.write_text(json.dumps(item))
        written = collect.time.time() - age
        os.utime(path, (written, written))

    def files(self):
        return {path.name: path.stat().st_mtime_ns for path in self.meters.iterdir()}

    def sample(self, **changes):
        return dict(dict(time=self.stamp, reset=None, period=1000, left=50), **changes)

    def test_save_compacts_and_keeps_identical_files(self):
        rows = [[self.at - i, 5, None] for i in range(1400, -1, -200)]
        item = dict(time=self.stamp, period=1000, history=rows)
        self.assertTrue(collect.save_meter(self.meters, "claude", item))
        self.assertEqual(self.read("claude")["history"], [rows[2], rows[-1]])
        self.assertEqual(len(item["history"]), 8)
        before = self.files()
        self.assertEqual(set(before), {"claude.json"})
        self.assertFalse(collect.save_meter(self.meters, "claude", item))
        self.assertEqual(self.files(), before)
        board = [[self.at - 3, 4, 1], [self.at - 2, 4, 1], [self.at - 1, 4, 1], [self.at, 4, 2]]
        collect.save_meter(self.meters, "board", dict(time=self.stamp, period=10, boardHistory=board))
        self.assertEqual(self.read("board")["boardHistory"], [board[0], *board[2:]])
        for changes in ({"period": None}, {"time": "unknown"}):
            collect.save_meter(self.meters, "claude", {**item, **changes})
            self.assertEqual(self.read("claude")["history"], rows)

    def test_load_prefers_meter_then_legacy(self):
        old = self.sample(history=[[self.at - 500, 60, None]])
        self.legacy.write_text(json.dumps({"items": {"claude": old}}))
        self.assertIsNone(collect.load_meter(self.meters, "claude"))
        self.assertIsNone(collect.load_meter(self.meters, "codex", self.legacy))
        self.assertIsNone(collect.load_meter(self.meters, "claude", self.root / "missing"))
        self.assertEqual(collect.load_meter(self.meters, "claude", self.legacy), old)
        collect.update_meter(self.meters, "claude", self.sample(), self.legacy)
        self.assertEqual(self.read("claude")["history"], [[self.at - 500, 60, None], [self.at, 50, None]])
        self.legacy.write_text("{}")
        self.assertEqual(collect.load_meter(self.meters, "claude", self.legacy), self.read("claude"))

    def test_older_sample_never_replaces_a_newer_one(self):
        collect.update_meter(self.meters, "claude", self.sample())
        before = self.files()
        collect.update_meter(self.meters, "claude", self.sample(time="2026-12-19T00:00:00+00:00"))
        self.assertEqual(self.files(), before)

    def test_mark_error_and_recovery(self):
        self.assertFalse(collect.mark_meter_error(self.meters, "eosCpu"))
        self.assertEqual(self.files(), {})
        self.legacy.write_text(json.dumps({"items": {"eosCpu": self.sample()}}))
        self.assertTrue(collect.mark_meter_error(self.meters, "eosCpu", True, self.legacy))
        self.assertEqual(self.read("eosCpu"), self.sample(error=True, offline=True))
        self.assertFalse(collect.mark_meter_error(self.meters, "eosCpu", True, self.legacy))
        collect.update_meter(self.meters, "eosCpu", self.sample())
        self.assertEqual(self.read("eosCpu"), self.sample())

    def run_api(self, fetched, script=None):
        widget = self.root / "widget"
        widget.write_text(" ".join(
            f"gist.githubusercontent.com/conao3/abc/raw/{name}-usage.json"
            for name in ("claude", "codex", "devin", "muse", "antigravity")
        ))

        def one(key):
            if isinstance(fetched.get(key), dict):
                return {key: fetched[key]}
            raise OSError(key)

        def cloudflare(label, profile, account_id, include_r2=False):
            result = fetched.get("cf" + label)
            if isinstance(result, dict):
                return result
            raise OSError("cf" + label)

        fetchers = dict(fetch_vercel_gateway="vercelGateway", fetch_modal="modal",
                        fetch_cloudferro="cloudferro",
                        fetch_elevenlabs="elevenLabs", fetch_fish_audio="fishAudio", fetch_xcode_cloud="xcodeCloud",
                        fetch_kaggle="kaggleGpu", fetch_duet="duet")
        patches = [patch(f"collect.{name}", side_effect=lambda *_, key=key: one(key)) for name, key in fetchers.items()]
        def eas():
            if isinstance(fetched.get("eas"), dict):
                return fetched["eas"]
            raise OSError("eas")
        patches += [
            patch("collect.fetch_eas_build", side_effect=eas),
            patch("collect.read", side_effect=lambda name, gist: one(name)[name]),
            patch("collect.fetch_aws_budget", side_effect=lambda path, key: one(key)),
            patch.object(collect, "AWS_CREDITS_CONFIG", {}),
            patch("collect.fetch_boundless", side_effect=lambda output: fetched["boundless"]),
            patch("collect.fetch_cloudflare_account", side_effect=cloudflare),
        ]
        for item in patches:
            item.start()
        try:
            collect.main(["api", str(widget), str(self.root)])
        finally:
            for item in patches:
                item.stop()

    def test_api_updates_only_its_own_meters(self):
        others = {key: self.sample(marker=key) for key in ("gcp", "gcpCredit", "duetDay", "heliosCpu", "board", "dots")}
        for key, item in others.items():
            self.write(key, item, age=100)
        self.write("codex", self.sample())
        self.write("retired", {})
        (self.meters / "gcp.tmp").touch()
        self.legacy.write_text(json.dumps({"items": {"muse": self.sample(), "retired": {}}}))
        before = self.files()
        rate = dict(time=self.stamp, reset=None, period=1000)
        self.run_api({
            "claude": self.sample(), "duet": dict(rate, used=1),
            # The bucket is malformed, so its related rate must not be published either.
            "boundless": {"boundlessRate": dict(rate, rate=1), "boundlessBucket": dict(rate)},
        })
        after = self.files()
        for key in others:
            self.assertEqual(after[f"{key}.json"], before[f"{key}.json"], key)
        self.assertEqual(set(after) - set(before), {"claude.json", "duet.json", "muse.json"})
        self.assertEqual(set(before) - set(after), {"retired.json"})
        self.assertEqual(self.read("claude")["history"], [[self.at, 50, None]])
        self.assertEqual(self.read("codex"), self.sample(error=True))
        self.assertEqual(self.read("muse"), self.sample(error=True))
        # The ACP bridge still reads the Duet balance from data.json.
        exported = json.loads(self.legacy.read_text())
        self.assertEqual(set(exported), {"at", "items"})
        self.assertEqual(exported["items"], {p.stem: self.read(p.stem) for p in self.meters.glob("*.json")})
        self.assertEqual(exported["items"]["duetDay"], others["duetDay"])

    def test_api_writes_expo_build_meters(self):
        ios = self.sample(left=13.33, usedIos=13, limitIos=15, usedTotal=13, limitTotal=30)
        total = self.sample(left=56.67, usedTotal=13, limitTotal=30, waived=3)
        self.run_api({
            "claude": self.sample(), "duet": dict(time=self.stamp, reset=None, period=1000, used=1),
            "eas": {"easBuildIos": ios, "easBuildTotal": total},
        })
        self.assertEqual(self.read("easBuildIos")["history"], [[self.at, 13.33, None]])
        self.assertEqual(self.read("easBuildTotal")["history"], [[self.at, 56.67, None]])

    def test_modal_waits_for_its_own_interval(self):
        rate = dict(time=self.stamp, reset=None, period=1000)
        fetched = {
            "claude": self.sample(), "duet": dict(rate, used=1), "modal": dict(rate, used=2),
            "boundless": {"boundlessRate": dict(rate, rate=1), "boundlessBucket": dict(rate, left=1)},
        }

        def at(seconds):
            return (dt.datetime.fromisoformat(self.stamp) + dt.timedelta(seconds=seconds)).isoformat()

        cases = ((None, 0, 2), (dict(rate, used=1), 839, 1), (dict(rate, used=1), 840, 2),
                 (dict(rate, used=1), -1, 2), (dict(rate, used=1, error=True), 0, 2))
        for meter, age, used in cases:
            with self.subTest(meter=meter, age=age), patch("collect.now", return_value=at(age)):
                (self.meters / "modal.json").unlink(missing_ok=True)
                if meter:
                    self.write("modal", meter)
                self.run_api(fetched)
                self.assertEqual(self.read("modal")["used"], used)

    def test_cloudferro_waits_for_its_own_interval(self):
        rate = dict(time=self.stamp, reset=None, period=1000)
        fetched = {
            "claude": self.sample(), "duet": dict(rate, used=1),
            "cloudferro": dict(rate, left=60, remaining=150, limit=250),
            "boundless": {"boundlessRate": dict(rate, rate=1), "boundlessBucket": dict(rate, left=1)},
        }
        token = self.root / "cloudferro-refresh.token"
        token.write_text("refresh\n")

        def at(seconds):
            return (dt.datetime.fromisoformat(self.stamp) + dt.timedelta(seconds=seconds)).isoformat()

        cases = ((None, 0, 60), (dict(rate, left=80), 3539, 80), (dict(rate, left=80), 3540, 60),
                 (dict(rate, left=80), -1, 60), (dict(rate, left=80, error=True), 0, 60))
        with patch("collect.CLOUDFERRO_TOKEN_PATH", token), \
             patch("collect.CLOUDFERRO_WALLET_ID", "10000"):
            for meter, age, left in cases:
                with self.subTest(meter=meter, age=age), patch("collect.now", return_value=at(age)):
                    (self.meters / "cloudferro.json").unlink(missing_ok=True)
                    if meter:
                        self.write("cloudferro", meter)
                    self.run_api(fetched)
                    self.assertEqual(self.read("cloudferro")["left"], left)

    def test_cloudflare_accounts_fail_independently(self):
        rate = dict(time=self.stamp, reset=None, period=1000)
        self.write("cfWorkersMain", self.sample())
        self.write("cfAiMain", self.sample())
        sub = {key: self.sample(marker=key) for key in ("cfWorkersSub", "cfR2Sub", "cfAiSub")}
        self.run_api({
            "claude": self.sample(), "duet": dict(rate, used=1),
            "boundless": {"boundlessRate": dict(rate, rate=1), "boundlessBucket": dict(rate)},
            "cfSub": sub,
        })
        for key in ("cfWorkersMain", "cfAiMain"):
            self.assertEqual(self.read(key), self.sample(error=True), key)
        for key, item in sub.items():
            self.assertEqual(self.read(key)["marker"], key, key)
            self.assertEqual(self.read(key)["history"], [[self.at, 50, None]], key)
        exported = json.loads(self.legacy.read_text())["items"]
        self.assertEqual(exported["cfWorkersSub"], self.read("cfWorkersSub"))

    @patch("collect.get")
    def test_browser_updates_only_its_own_meters(self, get):
        keys = [key for _, _, group in collect.BROWSER_GROUPS for key in group]
        self.assertEqual(len(keys), 9)
        for key in (*keys, "claude"):
            self.write(key, self.sample(), age=100)
        before = self.files()
        good = {key: self.sample(marker=1) for key in keys if key not in ("exa", "duetDay")}
        get.return_value = {"items": good, "errors": {"exa": "TimeoutError"}}
        command = ["browser", str(self.root), "meters.py", str(self.intervals)]
        collect.main(command)
        self.assertEqual(get.call_args.args[1:], (
            Path("meters.py"), "batch", "gemini", "notebook", "ai-credits", "exa", "colab", "duet"))
        for key in keys:
            if key in ("exa", "duetWeek", "duetDay"):
                self.assertEqual(self.read(key), self.sample(error=True), key)
            else:
                self.assertEqual(self.read(key)["marker"], 1)
                self.assertNotIn("error", self.read(key))
        self.assertEqual(self.files()["claude.json"], before["claude.json"])
        self.assertEqual(set(self.files()), set(before))
        (self.root / "browser-attempts.json").unlink()
        get.side_effect = subprocess.TimeoutExpired("meters", 1)
        collect.main(command)
        self.assertTrue(all(self.read(key)["error"] for key in keys))
        self.assertEqual(self.files()["claude.json"], before["claude.json"])

    def test_browser_intervals_config(self):
        seconds = collect.load_browser_intervals(self.intervals)
        self.assertEqual(seconds, {
            "gemini": 900, "duet": 900, "notebook": 3600, "ai-credits": 3600, "exa": 3600, "colab": 3600})
        text = self.intervals.read_text()
        path = self.root / "intervals.toml"
        for changed in (text.replace("exa = 60\n", ""), text + "other = 60\n", text.replace("exa = 60", "exa = 0"),
                        text.replace("exa = 60", "exa = 1.5"), text.replace("exa = 60", "exa = true")):
            path.write_text(changed)
            with self.assertRaises(ValueError):
                collect.load_browser_intervals(path)

    @patch("collect.time.time")
    @patch("collect.get", return_value={"items": {}, "errors": {}})
    def test_browser_targets_follow_their_intervals(self, get, clock):
        def run(at):
            get.reset_mock()
            clock.return_value = at
            collect.main(["browser", str(self.root), "meters.py", str(self.intervals)])
            return get.call_args.args[3:] if get.called else ()

        every = ("gemini", "notebook", "ai-credits", "exa", "colab", "duet")
        attempts = self.root / "browser-attempts.json"
        start, tick = 1_000_000, 900
        self.assertEqual(run(start), every)
        self.assertEqual(json.loads(attempts.read_text()), dict.fromkeys(every, start))
        self.assertEqual(run(start + 60), ())
        for n in (1, 2, 3):
            self.assertEqual(run(start + n * tick - 5), ("gemini", "duet"))
        self.assertEqual(json.loads(attempts.read_text()),
                         {**dict.fromkeys(every, start), "gemini": start + 3 * tick - 5, "duet": start + 3 * tick - 5})
        self.assertEqual(run(start + 4 * tick - 5), every)
        for text in ("{", "[]", '{"gemini":"x"}', json.dumps(dict.fromkeys(every, start + 10 ** 6))):
            attempts.write_text(text)
            self.assertEqual(run(start + 4 * tick), every)

    def test_gcp_updates_only_its_own_meter(self):
        self.write("claude", self.sample(), age=100)
        before = self.files()
        sample = dict(time=self.stamp, reset=None, period=1000, spent=2)
        credit = dict(time=self.stamp, reset=None, period=1000, left=100, remaining=47159, limit=47159)
        with patch("collect.fetch_gcp", side_effect=[{"gcp": sample, "gcpCredit": credit}, OSError()]):
            collect.main(["gcp", str(self.root)])
            self.assertEqual(self.read("gcp")["spentHistory"], [[self.at, 2, None]])
            self.assertEqual(self.read("gcpCredit")["history"], [[self.at, 100, None]])
            collect.main(["gcp", str(self.root)])
        self.assertTrue(self.read("gcp")["error"])
        self.assertTrue(self.read("gcpCredit")["error"])
        self.assertEqual(self.files()["claude.json"], before["claude.json"])

    def test_local_loop_writes_on_change_or_heartbeat(self):
        board = dict(time=self.stamp, period=1000, open=1, running=0, blocked=0, boardHistory=[[self.at, 1, 0]])
        t3 = dict(time=self.stamp, period=86400000, running=1, done=2, t3History=[[self.at, 1, 2]])
        dots = dict(time=self.stamp, jobs=0, capacity=6, running=True)
        pick = {
            "pickModelProvider": dict(
                time=self.stamp, period=86400000, total=1, recentTotal=1, fallback=0,
                keys=list(collect.PICK_PROVIDER_KEYS), totals=[0, 0, 1, 0, 0, 0],
                recentTotals=[0, 0, 1, 0, 0, 0], topRoutes=[["opus-codex", 1]],
                recentRoutes=[["opus-codex", 1]],
                pickHistory=[[self.at, 0, 0, 1, 0, 0, 0]],
            ),
            "pickModelClass": dict(
                time=self.stamp, period=86400000, total=1, recentTotal=1, fallback=0,
                keys=list(collect.PICK_CLASS_KEYS), totals=[0, 1, 0, 0, 0, 0],
                recentTotals=[0, 1, 0, 0, 0, 0], topRoutes=[["opus-codex", 1]],
                recentRoutes=[["opus-codex", 1]],
                pickHistory=[[self.at, 0, 1, 0, 0, 0, 0]],
            ),
        }

        def run(board, t3, dots, pick):
            before = self.files()
            with (patch("collect.fetch_board", side_effect=[board]) as fetch,
                  patch("collect.fetch_t3_threads", side_effect=[t3]) as fetch_t3,
                  patch("collect.read", side_effect=[dots]),
                  patch("collect.fetch_pick_model", side_effect=[pick]) as fetch_pick):
                collect.main(["local-loop", str(self.root), "--once"])
            fetch.assert_called_once_with(meter_path=self.meters / "board.json")
            fetch_t3.assert_called_once_with(meter_path=self.meters / "t3Threads.json")
            fetch_pick.assert_called_once_with()
            return {name for name, mtime in self.files().items() if before.get(name) != mtime}

        later = "2026-12-20T00:00:10+00:00"
        everything = {"board.json", "t3Threads.json", "dots.json",
                      "pickModelProvider.json", "pickModelClass.json"}
        self.assertEqual(run({"board": board}, {"t3Threads": t3}, dots, pick), everything)
        next_board = {**board, "time": later}
        next_t3 = {**t3, "time": later}
        next_dots = {**dots, "time": later}
        next_pick = {key: {**item, "time": later} for key, item in pick.items()}
        self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), set())
        for field in ("open", "running", "blocked"):
            changed = {**next_board, field: 5}
            self.assertEqual(run({"board": changed}, {"t3Threads": next_t3}, next_dots, next_pick), {"board.json"}, field)
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), {"board.json"}, field)
        for field in ("running", "waiting", "done"):
            changed = {**next_t3, field: 5}
            self.assertEqual(run({"board": next_board}, {"t3Threads": changed}, next_dots, next_pick), {"t3Threads.json"}, field)
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), {"t3Threads.json"}, field)
        for field, value in (("jobs", 2), ("capacity", 5), ("running", False)):
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, {**next_dots, field: value}, next_pick), {"dots.json"}, field)
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), {"dots.json"}, field)
        for field, value in (("total", 2), ("recentTotal", 2), ("fallback", 1), ("topRoutes", [["write-gemini", 1]])):
            changed = {"pickModelProvider": {**next_pick["pickModelProvider"], field: value},
                       "pickModelClass": next_pick["pickModelClass"]}
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, changed), {"pickModelProvider.json"}, field)
            self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), {"pickModelProvider.json"}, field)
        self.write("board", next_board, age=59)
        self.write("t3Threads", next_t3, age=59)
        self.write("dots", next_dots, age=61)
        self.write("pickModelProvider", next_pick["pickModelProvider"], age=59)
        self.write("pickModelClass", next_pick["pickModelClass"], age=59)
        final = "2026-12-20T00:01:10+00:00"
        final_pick = {key: {**item, "time": final} for key, item in next_pick.items()}
        self.assertEqual(run({"board": {**board, "time": final}}, {"t3Threads": {**t3, "time": final}}, {**dots, "time": final}, final_pick), {"dots.json"})
        self.assertEqual(self.read("dots")["time"], final)
        self.assertEqual(run(OSError(), OSError(), OSError(), OSError()), everything)
        for key in ("board", "t3Threads", "dots", "pickModelProvider", "pickModelClass"):
            self.assertTrue(self.read(key)["error"], key)
        self.assertEqual(run(OSError(), OSError(), OSError(), OSError()), set())
        self.assertEqual(run({"board": next_board}, {"t3Threads": next_t3}, next_dots, next_pick), everything)
        self.assertNotIn("error", self.read("board"))
        self.assertNotIn("error", self.read("t3Threads"))
        self.assertNotIn("error", self.read("pickModelProvider"))
        self.assertNotIn("error", self.read("pickModelClass"))

    def test_board_keeps_recorded_live_points(self):
        history, meter = self.root / "history.json", self.meters / "board.json"
        minute = 60000
        points = [dict(at="2026-12-20T00:00:00Z", o=1, r=0, b=0)]
        history.write_text(json.dumps(dict(points=points)))
        live = [[self.at + 10000, 2, 1], [self.at + 20000, 3, 1]]
        prior = dict(time="2026-12-20T00:00:20+00:00", period=86400000, open=3, running=1, blocked=7,
                     boardHistory=live)
        meter.write_text(json.dumps(prior))
        board = collect.fetch_board(history, None, meter)["board"]
        self.assertEqual(board["boardHistory"], [[self.at, 1, 0], *live])
        self.assertEqual((board["time"], board["open"], board["blocked"]), (prior["time"], 3, 7))
        points.append(dict(at="2026-12-20T00:15:00Z", o=0, r=0, b=0))
        history.write_text(json.dumps(dict(points=points)))
        board = collect.fetch_board(history, None, meter)["board"]
        self.assertEqual(board["boardHistory"], [[self.at, 1, 0], *live, [self.at + 15 * minute, 0, 0]])
        # board-history rewrites its file in place.
        history.write_text('{"points":[{"at"')
        self.assertEqual(collect.fetch_board(history, None, meter)["board"]["boardHistory"], live)
        with self.assertRaises(ValueError):
            collect.fetch_board(history, None)
        history.write_text(json.dumps(dict(points=points)))
        meter.write_text("{}")
        self.assertEqual(len(collect.fetch_board(history, None, meter)["board"]["boardHistory"]), 2)


class SysmonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "sysmon"
        (self.root / "meters").mkdir()
        for name in ("sys.stderr", "time.sleep"):
            item = patch(f"collect.{name}")
            item.start()
            self.addCleanup(item.stop)

    @staticmethod
    def probe(busy, idle, available=600):
        return (f"cpu  {busy} 0 0 {idle} 0 0 0 0 9 9\nMemTotal: 1000 kB\nMemFree: 1 kB\n"
                f"MemAvailable: {available} kB\n")

    def read(self, key):
        return json.loads((self.root / f"meters/{key}.json").read_text())

    def test_cpu_uses_the_interval_between_ticks(self):
        with (patch("collect.time.monotonic") as clock, patch("collect.now") as now):
            responses = [self.probe(100, 100), self.probe(125, 175, 577), self.probe(175, 225),
                         self.probe(10, 10), self.probe(20, 10)]
            monitor = collect.HostMonitor("helios", lambda: responses.pop(0), self.root)
            clock.return_value, now.return_value = 0, "2026-12-20T00:00:00+00:00"
            monitor.tick()
            self.assertEqual(monitor.latest, (25.0, 42.3))
            self.assertEqual((self.read("heliosMem")["left"], self.read("heliosMem")["usedPercent"]), (57.7, 42.3))
            clock.return_value, now.return_value = 10, "2026-12-20T00:00:10+00:00"
            monitor.tick()
            self.assertEqual(monitor.latest[0], 50.0)
            clock.return_value, now.return_value = 20, "2026-12-20T00:00:20+00:00"
            monitor.tick()  # A reboot resets the counters.
            self.assertEqual(monitor.latest[0], 100.0)
        cpu = self.read("heliosCpu")
        at = collect.ms("2026-12-20T00:00:00+00:00")
        self.assertEqual(cpu["history"], [[at, 75.0, None], [at + 10000, 50.0, None], [at + 20000, 0.0, None]])
        self.assertEqual((cpu["period"], cpu["left"], cpu["usedPercent"]), (3600000, 0.0, 100.0))

    def test_offline_keeps_history_and_recovers(self):
        monitor = collect.HostMonitor("eos", None, self.root)
        with (patch.object(monitor, "sample", side_effect=[(20, 40), subprocess.TimeoutExpired("ssh", 8),
                                                            OSError(), (30, 40)]),
              patch("collect.now", side_effect=["2026-12-20T00:00:00+00:00", "2026-12-20T01:30:00+00:00"])):
            monitor.tick()
            online = self.read("eosCpu")
            monitor.tick()
            self.assertIs(monitor.latest, False)
            self.assertEqual(self.read("eosCpu"), {**online, "error": True, "offline": True})
            mtime = (self.root / "meters/eosCpu.json").stat().st_mtime_ns
            monitor.tick()
            self.assertEqual((self.root / "meters/eosCpu.json").stat().st_mtime_ns, mtime)
            monitor.tick()
        cpu = self.read("eosCpu")
        self.assertNotIn("error", cpu)
        self.assertNotIn("offline", cpu)
        self.assertEqual([row[1] for row in cpu["history"]], [80, 70])

    def test_history_is_limited_to_an_hour_of_points(self):
        monitor = collect.HostMonitor("helios", None, self.root)
        base = dt.datetime(2026, 12, 20, tzinfo=dt.UTC)
        stamps = [(base + dt.timedelta(seconds=10 * i)).isoformat() for i in range(400)]
        with (patch.object(monitor, "sample", side_effect=[(i % 90, 40) for i in range(400)]),
              patch("collect.now", side_effect=stamps)):
            for _ in stamps:
                monitor.tick()
        history = self.read("heliosCpu")["history"]
        self.assertEqual(len(history), 360)
        self.assertEqual(history[-1][0], collect.ms(stamps[-1]))
        self.assertEqual(len(self.read("heliosMem")["history"]), 3)  # Anchor, first and last.

    def test_eos_probe_reuses_one_connection(self):
        with (patch.dict(os.environ, XDG_RUNTIME_DIR="/run/user/7"),
              patch("collect.subprocess.run") as run):
            collect.read_eos()
        command = run.call_args.args[0]
        self.assertEqual(command[0], "ssh")
        self.assertEqual(command[-2:], [collect.SYSMON_EOS, collect.SYSMON_PROBE])
        self.assertLessEqual({
            "ControlMaster=auto", "ControlPath=/run/user/7/sysmon-eos-%r@%h:%p", "ControlPersist=120",
            "ConnectTimeout=5", "BatchMode=yes", "ServerAliveInterval=15", "ServerAliveCountMax=3",
        }, set(command))
        self.assertIs(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

    def test_widget_files_keep_their_schema(self):
        self.state.mkdir()
        old = {"cpu": list(range(60)), "mem": [40] * 60}
        (self.state / "history.json").write_text(json.dumps(dict(helios=old, eos=old)))
        content = json.loads(collect.write_sysmon(self.state, {"helios": (12.5, 41.4), "eos": False}))
        self.assertEqual(list(content), ["updated_at", "hosts"])
        self.assertRegex(content["updated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        cpu, mem = [*range(1, 60), 13], [40] * 59 + [41]
        self.assertEqual(content["hosts"], {
            "helios": dict(online=True, cpu=13, mem=41, cpu_hist=cpu, mem_hist=mem),
            "eos": dict(online=False, cpu=None, mem=None, cpu_hist=old["cpu"], mem_hist=old["mem"]),
        })
        self.assertEqual(json.loads((self.state / "latest.json").read_text()), content)
        self.assertEqual(json.loads((self.state / "history.json").read_text()),
                         dict(helios=dict(cpu=cpu, mem=mem), eos=old))

    def test_widget_updates_once_a_minute_without_blocking(self):
        release, started = threading.Event(), threading.Event()
        published = []

        def publish(content):
            published.append(content)
            started.set()
            release.wait(5)

        latest = {"helios": (1, 2), "eos": (3, 4)}
        with patch("collect.publish_sysmon", publish), patch("collect.time.time") as clock:
            clock.return_value = 30
            widget = collect.SysmonWidget(self.state)
            widget.tick(latest)
            self.assertFalse(self.state.exists())  # A restart adds no point within the same minute.
            clock.return_value = 60
            widget.tick({**latest, "eos": None})
            self.assertFalse(self.state.exists())
            for second in range(60, 120, 10):
                clock.return_value = second
                widget.tick(latest)
            self.assertTrue(started.wait(5))
            clock.return_value = 120
            widget.tick(latest)  # The first PATCH is still running.
            release.set()
            widget.publisher.join(5)
            clock.return_value = 180
            widget.tick(latest)
            widget.publisher.join(5)
        self.assertEqual(len(published), 2)
        self.assertEqual(json.loads(published[-1])["hosts"]["helios"]["cpu_hist"], [1, 1, 1])

    @patch("collect.subprocess.run", side_effect=subprocess.TimeoutExpired("gh", 45))
    def test_publish_payload(self, run):
        collect.publish_sysmon("content")
        self.assertEqual(run.call_args.args[0][:5],
                         ["gh", "api", "-X", "PATCH", f"/gists/{collect.SYSMON_GIST_ID}"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]),
                         {"files": {"sysmon.json": {"content": "content"}}})
        self.assertTrue(run.call_args.kwargs["timeout"] < 60)

    def test_seed_fills_only_missing_meters(self):
        self.state.mkdir()
        host = dict(online=True, cpu=20, mem=40, cpu_hist=[10, 20], mem_hist=[40, 40])
        (self.state / "latest.json").write_text(json.dumps(dict(
            updated_at="2026-12-20T00:00:00Z", hosts=dict(helios=host, eos=host))))
        (self.root / "meters/eosCpu.json").write_text('{"left":1}')
        collect.seed_sysmon(self.root, self.state)
        self.assertEqual(self.read("eosCpu"), {"left": 1})
        self.assertEqual([row[1] for row in self.read("heliosCpu")["history"]], [90, 80])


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

    def write_meters(self, **items):
        directory = self.root / "meters"
        directory.mkdir(exist_ok=True)
        for key, (mtime, item) in items.items():
            temp = directory / f"{key}.tmp"
            temp.write_text(item if isinstance(item, str) else json.dumps(item))
            os.utime(temp, ns=(mtime, mtime))
            temp.replace(directory / f"{key}.json")

    def changes(self, since=None, **headers):
        response, body = self.request("/changes" + ("" if since is None else f"?since={since}"), **headers)
        if response.headers["Content-Encoding"] == "gzip":
            body = gzip.decompress(body)
        return response, json.loads(body) if body else None

    def test_changes_returns_only_newer_meters(self):
        base = 1797890000123456789
        rows = [[i, i, None] for i in range(100)]
        # The offsets sort differently as text than as instants.
        items = dict(claude=dict(time="2026-12-20T00:30:00+00:00", history=rows),
                     exa=dict(time="2026-12-20T09:00:00+09:00", balance=1), dots=dict(time="bad", jobs=0))
        self.write_meters(claude=(base, items["claude"]), exa=(base + 5, items["exa"]), dots=(base + 2, items["dots"]),
                          broken=(base + 99, "{"), scalar=(base + 99, "1"))
        version = str(base + 5)
        for since in (None, 0, "", "x", -1, "1.5", "%F0%9F"):
            response, data = self.changes(since)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["ETag"], f'"{version}"')
            self.assertEqual(response.headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(data, {"ver": version, "at": items["claude"]["time"], "items": items})
        for since, headers in ((version, {}), (base + 6, {}), (None, {"If-None-Match": f'W/"{version}"'}),
                               (0, {"If-None-Match": f'"{version}"'})):
            response, data = self.changes(since, **headers)
            self.assertEqual((response.status, response.headers["Content-Length"], data), (304, "0", None))
            self.assertEqual(response.headers["ETag"], f'"{version}"')

        items["claude"] = dict(time="2026-12-20T00:40:00+00:00", history=rows + [[100, 0, None]])
        self.write_meters(claude=(base + 10, items["claude"]))
        response, data = self.changes(version, **{"Accept-Encoding": "gzip"})
        self.assertEqual(response.headers["Content-Encoding"], "gzip")
        self.assertEqual(data, {"ver": str(base + 10), "at": items["claude"]["time"],
                                "items": {"claude": items["claude"]}})
        self.assertEqual(self.changes(base + 10)[0].status, 304)
        head, empty = self.request("/changes", method="HEAD")
        self.assertEqual((head.status, empty), (200, b""))
        self.assertGreater(int(head.headers["Content-Length"]), 256)

    def test_unchanged_meters_are_not_read_again(self):
        self.write_meters(claude=(10, {}), exa=(20, {}))
        with patch.object(self.server, "open_file", wraps=self.server.open_file) as open_file:
            self.changes()
            self.assertEqual(open_file.call_count, 2)
            self.changes()
            self.assertEqual(open_file.call_count, 2)
            self.write_meters(exa=(30, {"left": 1}))
            self.assertEqual(self.changes(20)[1]["items"], {"exa": {"left": 1}})
            self.assertEqual(open_file.call_count, 3)
            (self.root / "meters/exa.json").unlink()
            self.assertEqual(self.changes()[1]["items"], {"claude": {}})

    def test_late_rename_with_an_older_mtime_is_still_delivered(self):
        self.write_meters(claude=(10, {"left": 1}), exa=(20, {}))
        self.assertEqual(self.changes()[1]["ver"], "20")
        self.write_meters(claude=(15, {"left": 2}))
        data = self.changes(20)[1]
        self.assertEqual(data["items"], {"claude": {"left": 2}})
        self.assertEqual(self.changes(data["ver"])[0].status, 304)

    def test_changes_without_meters(self):
        self.assertEqual(self.changes()[1], {"ver": "0", "at": "", "items": {}})

    def test_summary_is_built_from_meters(self):
        static = {"at": "static", "items": {}}
        (self.root / "summary.json").write_text(json.dumps(static))
        self.assertEqual(json.loads(self.request("/summary.json")[1]), static)
        stamp = "2026-12-20T00:00:00Z"
        self.write_meters(**{field: (10 + i, {"time": stamp, field: [[1, 2]]})
                             for i, field in enumerate(collect.HISTORY_KEYS)})
        response, body = self.request("/summary.json")
        version = str(9 + len(collect.HISTORY_KEYS))  # Meters 10..(9+n) ns are the only versions.
        self.assertEqual(json.loads(body), {"ver": version, "at": stamp,
                                            "items": {field: {"time": stamp} for field in collect.HISTORY_KEYS}})
        self.assertEqual(response.headers["ETag"], f'"{version}"')
        response, body = self.request("/summary.json", **{"If-None-Match": f'"{version}"'})
        self.assertEqual((response.status, body), (304, b""))
        self.assertEqual(json.loads(self.request("/meters/history.json")[1])["history"], [[1, 2]])

    def put_layout(self, columns=None, raw=None):
        body = raw if raw is not None else json.dumps({"columns": columns}).encode()
        self.client.request("PUT", "/layout", body=body, headers={"Content-Type": "application/json"})
        response = self.client.getresponse()
        data = response.read()
        if data and response.headers.get("Content-Type", "").startswith("application/json"):
            return response, json.loads(data)
        return response, None

    def test_layout_round_trip(self):
        response, body = self.request("/layout")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["ETag"], '"0"')
        self.assertEqual(json.loads(body), {"columns": None})
        head, empty = self.request("/layout", method="HEAD")
        self.assertEqual((head.status, empty), (200, b""))

        columns = [["Host", "Cognition"], ["Google"], ["Anthropic"]]
        response, saved = self.put_layout(columns)
        self.assertEqual(response.status, 200)
        self.assertEqual(saved, {"ver": saved["ver"], "columns": columns})
        self.assertRegex(saved["ver"], r"^[1-9]\d*$")
        self.assertEqual(response.headers["ETag"], f'"{saved["ver"]}"')
        self.assertEqual(json.loads((self.root / "layout.json").read_text()), {"columns": columns})
        response, body = self.request("/layout")
        self.assertEqual(json.loads(body), {"columns": columns})
        self.assertEqual(response.headers["ETag"], f'"{saved["ver"]}"')
        response, _ = self.request("/layout", **{"If-None-Match": f'"{saved["ver"]}"'})
        self.assertEqual(response.status, 304)
        self.assertTrue((self.root / "layout.json").exists())
        # A null payload resets the columns but keeps the file and version.
        response, saved = self.put_layout(None)
        self.assertEqual(response.status, 200)
        self.assertIsNone(saved["columns"])
        response, body = self.request("/layout")
        self.assertEqual(json.loads(body), {"columns": None})
        self.assertNotEqual(response.headers["ETag"], '"0"')

    def test_layout_delete_resets_to_the_default(self):
        self.put_layout([["Host"]])
        for _ in range(2):
            self.client.request("DELETE", "/layout")
            response = self.client.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertIsNone(data["columns"])
            self.assertEqual(response.headers["ETag"], f'"{data["ver"]}"')
            self.assertFalse((self.root / "layout.json").exists())
        self.assertEqual(json.loads(self.request("/layout")[1]), {"columns": None})

    def test_layout_validation(self):
        for columns in (
            [], [["Host"], []], ["Host"], [None], [["Host", 1]], [["Host"], ""],
            [["x" * 81]], [[]] * 21, [[str(i)] for i in range(21)],
            [["x"] * 101], {"columns": [["Host"]]},
        ):
            response, _ = self.put_layout(columns)
            self.assertEqual(response.status, 400, columns)
            self.client.close()
        for raw in (b"{", b"null", b"[", b'{"no-columns": 1}', b""):
            response, _ = self.put_layout(raw=raw)
            self.assertEqual(response.status, 400, raw)
            self.client.close()
        response, _ = self.put_layout(raw=b'{"columns":' + b'"x"' * 16385 + b"}")
        self.assertEqual(response.status, 413)
        self.client.close()
        self.assertEqual(json.loads(self.request("/layout")[1]), {"columns": None})

    def test_layout_methods(self):
        response, _ = self.request("/", method="POST")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.headers["Allow"], "GET, HEAD")
        self.client.close()
        response, _ = self.request("/layout", method="POST")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.headers["Allow"], "GET, HEAD, PUT, DELETE")
        self.client.close()

    def test_layout_survives_restart(self):
        columns = [["Google"], ["Host"]]
        self.put_layout(columns)
        other = serve.DashboardServer(("127.0.0.1", 0), self.root)
        self.addCleanup(other.server_close)
        thread = threading.Thread(target=other.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(other.shutdown)
        client = http.client.HTTPConnection(*other.server_address, timeout=3)
        self.addCleanup(client.close)
        client.request("GET", "/layout")
        response = client.getresponse()
        self.assertEqual(json.loads(response.read()), {"columns": columns})
        self.assertNotEqual(response.headers["ETag"], '"0"')

    def test_layout_propagates_through_changes_and_summary(self):
        base = 1797890000123456789
        self.write_meters(claude=(base, {"time": "2026-12-20T00:00:00+00:00", "left": 1}))
        response, data = self.changes()
        self.assertNotIn("layout", data)
        since = data["ver"]
        self.assertEqual(self.changes(since)[0].status, 304)

        columns = [["Host"], ["Anthropic"]]
        response, saved = self.put_layout(columns)
        version = saved["ver"]
        self.assertNotEqual(version, since)
        response, data = self.changes(since)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["ETag"], f'"{version}"')
        self.assertEqual(data, {"ver": version, "at": data["at"], "items": {}, "layout": columns})
        self.assertEqual(self.changes(version)[0].status, 304)

        self.client.request("DELETE", "/layout")
        self.client.getresponse().read()
        response, data = self.changes(version)
        self.assertIsNone(data["layout"])
        self.assertNotEqual(data["ver"], version)

        self.put_layout(columns)
        response, body = self.request("/summary.json")
        data = json.loads(body)
        self.assertEqual(data["layout"], columns)
        self.assertEqual(response.headers["ETag"], f'"{data["ver"]}"')
        response, _ = self.request("/summary.json", **{"If-None-Match": f'"{data["ver"]}"'})
        self.assertEqual(response.status, 304)

    def test_layout_edits_outside_the_server_are_picked_up(self):
        path = self.root / "layout.json"
        path.write_text(json.dumps({"columns": [["Host"]]}))
        _, data = self.changes()
        self.assertEqual(data["layout"], [["Host"]])
        since = data["ver"]
        self.assertEqual(self.changes(since)[0].status, 304)
        path.write_text(json.dumps({"columns": [["Google"]]}))
        stamp = 1797890000123456789
        os.utime(path, ns=(stamp, stamp))
        _, data = self.changes(since)
        self.assertEqual(data["layout"], [["Google"]])
        self.assertNotEqual(data["ver"], since)
