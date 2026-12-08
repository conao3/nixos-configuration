import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

SHELL_MCP_PATH = Path(__file__).resolve().parent.parent / "shell-mcp.py"
spec = importlib.util.spec_from_file_location("shell_mcp", SHELL_MCP_PATH)
assert spec and spec.loader
sm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sm)


class ShellMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.app = sm.ShellMcpApp(
            host_label="test-host",
            default_cwd=self.tmpdir.name,
            bearer_token="secret-tok",
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), sm.make_handler(self.app))
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def req(self, method: str, path: str, body: dict | None = None, auth: str | None = "Bearer secret-tok"):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        if auth is not None:
            headers["Authorization"] = auth
        r = urllib.request.Request(f"{self.base}{path}", data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_health_auth_and_protocol(self) -> None:
        st, raw = self.req("GET", "/health", auth=None)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["host"], "test-host")

        st, _ = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, auth=None)
        self.assertEqual(st, 401)

        st, _ = self.req("HEAD", "/mcp", auth="Bearer secret-tok")
        self.assertEqual(st, 200)

        st, raw = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["result"]["serverInfo"]["name"], "shell-mcp-test-host")

        st, _ = self.req("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(st, 202)

        st, raw = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(st, 200)
        names = [t["name"] for t in json.loads(raw)["result"]["tools"]]
        self.assertEqual(names, ["run_command", "host_info"])

    def test_run_command_and_host_info(self) -> None:
        st, raw = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "run_command", "arguments": {"command": "pwd && echo hello && echo err >&2"}},
            },
        )
        self.assertEqual(st, 200)
        res = json.loads(raw)["result"]
        self.assertFalse(res["isError"])
        payload = json.loads(res["content"][0]["text"])
        self.assertEqual(payload["exit_code"], 0)
        self.assertFalse(payload["timed_out"])
        self.assertIn(self.tmpdir.name, payload["stdout"])
        self.assertIn("hello", payload["stdout"])
        self.assertIn("err", payload["stderr"])

        # Timeout kills process cleanly
        st, raw = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "run_command", "arguments": {"command": "sleep 5", "timeout_seconds": 1}},
            },
        )
        self.assertEqual(st, 200)
        payload = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertTrue(payload["timed_out"])

        # Output truncation
        st, raw = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "run_command", "arguments": {"command": "head -c 3000 /dev/zero | tr '\\0' a", "max_output_bytes": 1024}},
            },
        )
        payload = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertTrue(payload["stdout_truncated"])
        self.assertIn("truncated", payload["stdout"])

        # Invalid cwd -> isError: True
        st, raw = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {"name": "run_command", "arguments": {"command": "echo hi", "cwd": "/nonexistent-dir-xyz"}},
            },
        )
        self.assertTrue(json.loads(raw)["result"]["isError"])

        # host_info
        st, raw = self.req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "host_info", "arguments": {}}},
        )
        info = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertEqual(info["host"], "test-host")
        self.assertEqual(info["home"], self.tmpdir.name)


if __name__ == "__main__":
    unittest.main()
