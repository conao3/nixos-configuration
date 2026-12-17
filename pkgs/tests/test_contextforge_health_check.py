import importlib.util
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "contextforge-health-check.py"
SPEC = importlib.util.spec_from_file_location("contextforge_health_check", MODULE_PATH)
assert SPEC and SPEC.loader
health = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(health)


def reply(*texts, is_error=False):
    return {
        "result": {"isError": is_error, "content": [{"text": text} for text in texts]}
    }


class ResponsesTest(unittest.TestCase):
    def test_extract_text_and_report_tool_error(self):
        self.assertEqual(
            health.extract_text(reply("日本語", "sample", is_error=True)),
            ("日本語\nsample", True),
        )
        error = {"code": -32601, "message": "not found"}
        text, failed = health.extract_text({"error": error})
        self.assertTrue(failed)
        self.assertEqual(json.loads(text), error)

    def test_malformed_envelopes_do_not_look_healthy(self):
        for response in (
            [],
            {},
            {"result": {}},
            {"result": {"content": {}}},
            reply(None),
        ):
            with self.subTest(response=response):
                self.assertTrue(health.extract_text(response)[1])

    def test_call_tool_forms_expected_rpc_request(self):
        with patch.object(health, "mcp_rpc", return_value=reply("ok")) as rpc:
            result = health.call_tool(
                "fixture", "demo-list", {"pageSize": 1}, timeout=8
            )
        self.assertEqual(result, reply("ok"))
        rpc.assert_called_once_with(
            f"{health.PUBLIC_URL}/p/full/mcp",
            "fixture",
            "tools/call",
            {
                "name": "call_tool",
                "arguments": {"name": "demo-list", "arguments": {"pageSize": 1}},
            },
            timeout=8,
        )

    def test_rpc_and_health_http_with_mock_response(self):
        response = Mock(status=200)
        response.read.return_value = b'{"status":"healthy"}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch.object(
            health.urllib.request, "urlopen", return_value=response
        ) as request:
            self.assertEqual(
                health.http_get_json("https://example.invalid/health", 3),
                (200, {"status": "healthy"}),
            )
            self.assertEqual(request.call_args.kwargs, {"timeout": 3})
            response.read.return_value = b'{"result":{"content":[]}}'
            self.assertEqual(
                health.mcp_rpc(
                    "https://example.invalid/mcp", "fixture", "tools/list", timeout=7
                ),
                {"result": {"content": []}},
            )
        req = request.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), "Bearer fixture")
        self.assertEqual(json.loads(req.data)["method"], "tools/list")
        self.assertEqual(request.call_args.kwargs, {"timeout": 7})


class ProbeTest(unittest.TestCase):
    def test_required_fails_and_optional_warns_when_unavailable(self):
        with patch.object(health, "call_tool", side_effect=TimeoutError("timeout")):
            for optional, status in ((False, "fail"), (True, "warn")):
                with self.subTest(optional=optional):
                    result = health.check_probe(
                        "fixture",
                        {"name": "demo", "tool": "demo-list", "optional": optional},
                    )
                    self.assertEqual(result["status"], status)
                    self.assertEqual(result["detail"], "timeout")

    def test_dlp_note_and_unauthenticated_freee(self):
        with patch.object(
            health, "call_tool", return_value=reply("blocked by DLP", is_error=True)
        ):
            self.assertEqual(
                health.check_probe(
                    "fixture", {"name": "calendar", "tool": "demo", "allow_dlp": True}
                )["status"],
                "ok",
            )
            self.assertEqual(
                health.check_probe("fixture", {"name": "calendar", "tool": "demo"})[
                    "status"
                ],
                "fail",
            )
        with patch.object(
            health, "call_tool", return_value=reply('{"authenticated":false}')
        ):
            self.assertEqual(
                health.check_probe("fixture", {"name": "freee", "tool": "demo"})[
                    "status"
                ],
                "fail",
            )

    def test_bad_timestamps_do_not_hide_other_expiring_links(self):
        soon = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)
        payload = {
            "links": [
                None,
                {"expiresAt": "invalid"},
                {"label": "fixture-link", "expiresAt": soon.isoformat()},
            ]
        }
        with patch.object(health, "call_tool", return_value=reply(json.dumps(payload))):
            result = health.check_probe(
                "fixture", {"name": "t3code-helios", "tool": "demo"}
            )
        self.assertEqual(result["status"], "warn")
        self.assertIn("fixture-link:", result["detail"])

    def test_invalid_rpc_body_is_a_probe_failure(self):
        with patch.object(
            health, "call_tool", return_value={"result": {"content": "invalid"}}
        ):
            self.assertEqual(
                health.check_probe("fixture", {"name": "demo", "tool": "demo"})[
                    "status"
                ],
                "fail",
            )


class OAuthDatabaseTest(unittest.TestCase):
    def test_expiries_with_refresh_disabled_invalid_and_far_future_rows(self):
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "fixture ? %.sqlite"
            with closing(sqlite3.connect(database)) as conn:
                conn.executescript(
                    "CREATE TABLE gateways (id INTEGER, name TEXT, enabled INTEGER);"
                    "CREATE TABLE oauth_tokens (gateway_id INTEGER, expires_at TEXT, refresh_token TEXT);"
                )
                cases = [
                    ("expired", 1, (now - timedelta(days=1)).isoformat(), None),
                    (
                        "soon",
                        1,
                        (now + timedelta(days=2)).replace(tzinfo=None).isoformat(),
                        None,
                    ),
                    (
                        "refreshable",
                        1,
                        (now - timedelta(days=2)).isoformat(),
                        "fixture",
                    ),
                    ("disabled", 0, (now - timedelta(days=2)).isoformat(), None),
                    ("invalid", 1, "not a date", None),
                    ("absent", 1, None, None),
                    ("later", 1, (now + timedelta(days=30)).isoformat(), None),
                ]
                for i, (name, enabled, expires, refresh) in enumerate(cases):
                    conn.execute(
                        "INSERT INTO gateways VALUES (?, ?, ?)", (i, name, enabled)
                    )
                    conn.execute(
                        "INSERT INTO oauth_tokens VALUES (?, ?, ?)",
                        (i, expires, refresh),
                    )
                conn.commit()
            results = health.check_oauth_db_expiry(str(database))
        self.assertEqual(
            [(row["name"], row["status"]) for row in results],
            [("oauth-expiry:expired", "fail"), ("oauth-expiry:soon", "warn")],
        )

    def test_unavailable_optional_database_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "optional.sqlite"
            self.assertEqual(health.check_oauth_db_expiry(str(path)), [])
            path.write_bytes(b"invalid sqlite database")
            self.assertEqual(health.check_oauth_db_expiry(str(path)), [])


class MainTest(unittest.TestCase):
    def run_main(self, token_pair, rpc):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["health", "--json"]),
            patch.object(
                health, "http_get_json", return_value=(200, {"status": "healthy"})
            ),
            patch.object(health, "read_token", side_effect=token_pair),
            patch.object(health, "mcp_rpc", side_effect=rpc) as rpc_mock,
            patch.object(health, "PROBES", [{"name": "demo", "tool": "demo"}]),
            patch.object(health, "check_oauth_db_expiry", return_value=[]),
            redirect_stdout(out),
        ):
            code = health.main()
        return code, json.loads(out.getvalue()), rpc_mock.call_count

    def test_empty_invalid_or_missing_token_prevents_probes(self):
        fixtures = [
            (" ", ValueError("invalid text")),
            ("fixture", ""),
            (OSError("not found"),),
        ]
        for pair in fixtures:
            with self.subTest(pair=pair):
                code, report, calls = self.run_main(
                    pair, AssertionError("unexpected request")
                )
                self.assertEqual(
                    (code, report["ok"], report["fail_count"], calls), (1, False, 1, 0)
                )
                self.assertEqual(report["results"][-1]["name"], "tokens")

    def test_success_and_list_services_json_rpc_errors(self):
        tools = {
            "result": {
                "tools": [
                    {"name": name}
                    for name in (
                        "list_services",
                        "search_tools",
                        "describe_tool",
                        "call_tool",
                    )
                ]
            }
        }
        exposed = json.dumps({"services": [{"service": "demo"}], "total_tools": 1})
        code, report, calls = self.run_main(
            ("general-fixture", "full-fixture"),
            (tools, reply(exposed), tools, reply(exposed), reply("ok")),
        )
        self.assertEqual((code, report["ok"], report["total"], calls), (0, True, 5, 5))
        code, report, _ = self.run_main(
            ("general-fixture", "full-fixture"),
            (tools, reply(exposed, is_error=True), tools, reply(exposed), reply("ok")),
        )
        self.assertEqual((code, report["ok"], report["fail_count"]), (1, False, 1))
        self.assertEqual(report["results"][2]["name"], "proxy:general")


if __name__ == "__main__":
    unittest.main()
