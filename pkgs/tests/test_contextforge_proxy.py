import base64
import importlib.util
import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

PROXY_PATH = Path(__file__).resolve().parent.parent / "contextforge-proxy.py"
spec = importlib.util.spec_from_file_location("contextforge_proxy", PROXY_PATH)
assert spec and spec.loader
cfp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cfp)


# sanmemory tools still registered in ContextForge; the proxy must drop them
# (clients reach sanmemory directly).
UPSTREAM_SANMEMORY_TOOLS = [
    {
        "name": "sanmemory-general-memory-decide",
        "description": "Select relevant memory documents for a task.",
        "inputSchema": {
            "type": "object",
            "properties": {"task": {"type": "string"}},
            "required": ["task"],
        },
    },
    {
        "name": "sanmemory-general-memory-search",
        "description": "Search memory items across public and personal docs.\nReturns snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["query"],
        },
    },
    {
        "name": "sanmemory-general-memory-read",
        "description": "Read a memory document by path.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "sanmemory-memory-read",
        "description": "Read a memory document by path (full scope).",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
    },
]

SAMPLE_GENERAL_TOOLS = [
    {
        "name": "google-calendar-personal-list-events",
        "description": "List events from personal Google Calendar.",
        "inputSchema": {
            "type": "object",
            "properties": {"calendar_id": {"type": "string"}, "time_min": {"type": "string"}},
            "required": [],
        },
    },
    {
        "name": "clickup-clickup-get-task",
        "description": "Retrieve a ClickUp task by ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "t3code-helios-t3-thread-list",
        "description": "List threads in T3 Code on helios.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
    },
]

SAMPLE_FULL_TOOLS = SAMPLE_GENERAL_TOOLS + [
    {
        "name": "freee-freee-list-companies",
        "description": "List freee accounting companies.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sanchoris-sanchoris-list-projects",
        "description": "List active Sanchoris projects.",
        "inputSchema": {"type": "object", "properties": {"include_hosts": {"type": "boolean"}}},
    },
]


class FakeUpstream(cfp.UpstreamClient):
    """Real UpstreamClient with the ContextForge transport replaced, so catalog filtering is exercised."""

    def __init__(self) -> None:
        super().__init__(upstream_base="http://upstream.invalid", server_ids={"general": "gen-vs", "full": "full-vs"})
        self.calls: list[tuple[str, str, str, dict]] = []

    def _rpc_session(self, profile: str, bearer_token: str, method: str, params: dict):
        if bearer_token == "bad-static-token":
            raise cfp.UpstreamError(401, "invalid token")
        if bearer_token == "static-general-jwt" and profile == "full":
            raise cfp.UpstreamError(403, "server scope mismatch")
        if method == "tools/list":
            tools = SAMPLE_GENERAL_TOOLS if profile == "general" else SAMPLE_FULL_TOOLS
            return {"result": {"tools": UPSTREAM_SANMEMORY_TOOLS + tools}}
        name, arguments = params["name"], params["arguments"]
        self.calls.append((profile, bearer_token, name, arguments))
        return {
            "result": {
                "content": [{"type": "text", "text": json.dumps({"ok": True, "tool": name, "args": arguments})}],
                "isError": False,
            }
        }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ContextForgeProxyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.upstream = FakeUpstream()
        self.config = cfp.ProxyConfig(
            public_url="https://mcp.conao3.com",
            upstream_url="http://127.0.0.1:4446",
            db_path=str(Path(self.tmpdir.name) / "oauth.db"),
            admin_password="super-secret-owner-pw",
            profile_tokens={"general": "internal-gen-jwt", "full": "internal-full-jwt"},
            server_ids={"general": "gen-vs", "full": "full-vs"},
        )
        self.app = cfp.ProxyApp(self.config, upstream=self.upstream)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), cfp.make_handler(self.app))
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(NoRedirect)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        req = urllib.request.Request(
            f"{self.base}{path}", data=body, headers=headers or {}, method=method
        )
        try:
            with self.opener.open(req) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            data = exc.read()
            code, hdrs = exc.code, dict(exc.headers)
            exc.close()
            return code, hdrs, data

    def test_well_known_metadata_and_401_discovery(self) -> None:
        status, _, raw = self.request("GET", "/.well-known/oauth-protected-resource/p/general/mcp")
        self.assertEqual(status, 200)
        doc = json.loads(raw)
        self.assertEqual(doc["resource"], "https://mcp.conao3.com/p/general/mcp")
        self.assertEqual(doc["authorization_servers"], ["https://mcp.conao3.com"])

        status, _, raw = self.request("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(status, 200)
        as_doc = json.loads(raw)
        self.assertEqual(as_doc["issuer"], "https://mcp.conao3.com")
        self.assertEqual(as_doc["authorization_endpoint"], "https://mcp.conao3.com/mcp-oauth/authorize")
        self.assertEqual(as_doc["token_endpoint"], "https://mcp.conao3.com/mcp-oauth/token")
        self.assertEqual(as_doc["registration_endpoint"], "https://mcp.conao3.com/mcp-oauth/register")

        for method in ("GET", "POST"):
            status, hdrs, _ = self.request(method, "/p/general/mcp", b"{}" if method == "POST" else None)
            self.assertEqual(status, 401)
            self.assertIn(
                'resource_metadata="https://mcp.conao3.com/.well-known/oauth-protected-resource/p/general/mcp"',
                hdrs.get("WWW-Authenticate", ""),
            )

    def test_full_oauth21_dcr_pkce_refresh_and_scope_isolation(self) -> None:
        # 1. Dynamic Client Registration (confidential client_secret_basic)
        reg_body = json.dumps(
            {
                "client_name": "Claude Web",
                "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                "token_endpoint_auth_method": "client_secret_basic",
            }
        ).encode()
        status, _, raw = self.request(
            "POST", "/mcp-oauth/register", reg_body, {"Content-Type": "application/json"}
        )
        self.assertEqual(status, 201)
        client = json.loads(raw)
        cid = client["client_id"]
        csec = client["client_secret"]

        # 2. Authorize GET -> consent HTML with CSRF
        verifier = "verifier-" + "a" * 48
        challenge = cfp.pkce_s256(verifier)
        qs = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "xyz-state",
                "resource": "https://mcp.conao3.com/p/general/mcp",
            }
        )
        status, _, raw = self.request("GET", f"/mcp-oauth/authorize?{qs}")
        self.assertEqual(status, 200)
        page = raw.decode()
        m = re.search(r'name="csrf" value="([^"]+)"', page)
        self.assertIsNotNone(m)
        csrf = m.group(1)

        # 3. Wrong password -> 401 re-render
        bad_form = urllib.parse.urlencode(
            {
                "csrf": csrf,
                "client_id": cid,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "state": "xyz-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": "https://mcp.conao3.com/p/general/mcp",
                "profile": "general",
                "password": "wrong-password",
                "decision": "approve",
            }
        ).encode()
        status, _, _ = self.request(
            "POST", "/mcp-oauth/authorize", bad_form, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        self.assertEqual(status, 401)

        # 4. Correct password -> 302 redirect with code & state
        good_form = urllib.parse.urlencode(
            {
                "csrf": csrf,
                "client_id": cid,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "state": "xyz-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": "https://mcp.conao3.com/p/general/mcp",
                "profile": "general",
                "password": "super-secret-owner-pw",
                "decision": "approve",
            }
        ).encode()
        status, hdrs, _ = self.request(
            "POST", "/mcp-oauth/authorize", good_form, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        self.assertEqual(status, 302)
        loc = urllib.parse.urlsplit(hdrs["Location"])
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual(q["state"], "xyz-state")
        code = q["code"]

        # 5. Token exchange with Basic auth + PKCE verifier
        basic = base64.b64encode(f"{cid}:{csec}".encode()).decode()
        tok_body = urllib.parse.urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "code_verifier": verifier,
                "resource": "https://mcp.conao3.com/p/general/mcp",
            }
        ).encode()
        status, _, raw = self.request(
            "POST",
            "/mcp-oauth/token",
            tok_body,
            {"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basic}"},
        )
        self.assertEqual(status, 200)
        pair = json.loads(raw)
        at = pair["access_token"]
        rt = pair["refresh_token"]
        self.assertTrue(at.startswith("cfp_at_"))
        self.assertTrue(rt.startswith("cfp_rt_"))

        # Replay of single-use auth code must fail
        status, _, _ = self.request(
            "POST",
            "/mcp-oauth/token",
            tok_body,
            {"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basic}"},
        )
        self.assertEqual(status, 400)

        # 6. Access /p/general/mcp succeeds; /p/full/mcp is forbidden (403)
        mcp_hdrs = {"Authorization": f"Bearer {at}", "Content-Type": "application/json"}
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode(),
            mcp_hdrs,
        )
        self.assertEqual(status, 200)
        tools = json.loads(raw)["result"]["tools"]
        self.assertEqual(
            [t["name"] for t in tools],
            ["list_services", "search_tools", "describe_tool", "call_tool"],
        )

        status, _, _ = self.request(
            "POST",
            "/p/full/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode(),
            mcp_hdrs,
        )
        self.assertEqual(status, 403)

        # 7. Refresh token rotation
        ref_body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": rt}).encode()
        status, _, raw = self.request(
            "POST",
            "/mcp-oauth/token",
            ref_body,
            {"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basic}"},
        )
        self.assertEqual(status, 200)
        pair2 = json.loads(raw)
        self.assertNotEqual(pair2["access_token"], at)

        # Revoke new access token -> 401
        self.request(
            "POST",
            "/mcp-oauth/revoke",
            urllib.parse.urlencode({"token": pair2["access_token"]}).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        status, _, _ = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}}).encode(),
            {"Authorization": f"Bearer {pair2['access_token']}", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 401)

    def test_progressive_disclosure_tools_and_static_passthrough(self) -> None:
        hdrs = {"Authorization": "Bearer static-general-jwt", "Content-Type": "application/json"}

        # Bad static token -> 401
        status, _, _ = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode(),
            {"Authorization": "Bearer bad-static-token", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 401)

        # initialize + notification
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}).encode(),
            hdrs,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["result"]["serverInfo"]["name"], "contextforge-progressive-general")

        status, _, _ = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode(),
            hdrs,
        )
        self.assertEqual(status, 202)

        # list_services
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_services", "arguments": {}}}).encode(),
            hdrs,
        )
        self.assertEqual(status, 200)
        svcs = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertEqual(svcs["total_tools"], 3)
        services = [s["service"] for s in svcs["services"]]
        self.assertIn("google-calendar-personal", services)
        self.assertFalse([s for s in services if s.startswith("sanmemory")])

        # sanmemory is not served by the gateway: no pinned memory_* tools
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {"name": "memory_read", "arguments": {"path": "public/MEMORY.md"}},
            }).encode(),
            hdrs,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["error"]["code"], -32601)
        self.assertEqual(self.upstream.calls, [])

        # ...and upstream sanmemory tools are neither searchable nor callable via call_tool
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 22, "method": "tools/call", "params": {"name": "search_tools", "arguments": {"query": "memory"}}}).encode(),
            hdrs,
        )
        matches = json.loads(json.loads(raw)["result"]["content"][0]["text"])["tools"]
        self.assertFalse([m for m in matches if m["name"].startswith("sanmemory")])

        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({
                "jsonrpc": "2.0",
                "id": 23,
                "method": "tools/call",
                "params": {"name": "call_tool", "arguments": {"name": "sanmemory-general-memory-read", "arguments": {"path": "public/MEMORY.md"}}},
            }).encode(),
            hdrs,
        )
        self.assertTrue(json.loads(raw)["result"]["isError"])
        self.assertEqual(self.upstream.calls, [])

        # search_tools
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_tools", "arguments": {"query": "calendar events"}}}).encode(),
            hdrs,
        )
        matches = json.loads(json.loads(raw)["result"]["content"][0]["text"])["tools"]
        self.assertEqual(matches[0]["name"], "google-calendar-personal-list-events")

        # describe_tool
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "describe_tool", "arguments": {"name": "clickup-clickup-get-task"}}}).encode(),
            hdrs,
        )
        desc = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertEqual(desc["tools"][0]["inputSchema"]["required"], ["task_id"])

        # call_tool -> relays to upstream
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "call_tool", "arguments": {"name": "clickup-clickup-get-task", "arguments": {"task_id": "abc"}}},
            }).encode(),
            hdrs,
        )
        self.assertEqual(status, 200)
        res_payload = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        self.assertTrue(res_payload["ok"])
        self.assertEqual(self.upstream.calls[-1], ("general", "static-general-jwt", "clickup-clickup-get-task", {"task_id": "abc"}))

        # call_tool with unknown name -> helpful suggestions
        status, _, raw = self.request(
            "POST",
            "/p/general/mcp",
            json.dumps({
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "call_tool", "arguments": {"name": "clickup-task", "arguments": {}}},
            }).encode(),
            hdrs,
        )
        body = json.loads(raw)["result"]
        self.assertTrue(body["isError"])
        err_json = json.loads(body["content"][0]["text"])
        self.assertIn("clickup-clickup-get-task", err_json["suggestions"])

    def test_head_probes(self) -> None:
        status, _, _ = self.request("HEAD", "/p/health")
        self.assertEqual(status, 200)

        status, hdrs, _ = self.request("HEAD", "/p/general/mcp")
        self.assertEqual(status, 401)
        self.assertIn("resource_metadata=", hdrs.get("WWW-Authenticate", ""))

        status, _, _ = self.request(
            "HEAD", "/p/general/mcp", headers={"Authorization": "Bearer static-general-jwt"}
        )
        self.assertEqual(status, 200)


class UpstreamClientSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.lock = threading.Lock()
        self.active_sessions: dict[str, tuple[str, str]] = {}
        self.session_counter = 0
        self.requests_log: list[tuple[str, str, str, str | None]] = []
        self.fail_next_call_status: int | None = None

        parent = self

        class MockUpstreamHandler(cfp.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                method = payload.get("method", "")
                auth = self.headers.get("Authorization", "")
                sid = self.headers.get("mcp-session-id")

                with parent.lock:
                    parent.requests_log.append((self.path, auth, method, sid))
                    if method == "initialize":
                        parent.session_counter += 1
                        new_sid = f"sid-{parent.session_counter}"
                        parent.active_sessions[new_sid] = (self.path, auth)
                        body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {}}).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("mcp-session-id", new_sid)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return

                    if parent.fail_next_call_status is not None:
                        code = parent.fail_next_call_status
                        parent.fail_next_call_status = None
                        err = json.dumps({"error": f"forced {code}"}).encode()
                        self.send_response(code)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return

                    if not sid or parent.active_sessions.get(sid) != (self.path, auth):
                        err = json.dumps({"error": "Session not found"}).encode()
                        self.send_response(404)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return

                result = (
                    {"tools": UPSTREAM_SANMEMORY_TOOLS + SAMPLE_GENERAL_TOOLS}
                    if method == "tools/list"
                    else {"content": [{"type": "text", "text": json.dumps({"sid": sid, "params": payload["params"]})}]}
                )
                body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstreamHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = cfp.UpstreamClient(
            upstream_base=f"http://127.0.0.1:{self.port}",
            server_ids={"general": "srv-gen", "full": "srv-full"},
            catalog_ttl=60,
            session_ttl=300,
        )

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_reuses_session_and_isolates_by_profile_and_token(self) -> None:
        r1 = self.client.call_tool("general", "tok-a", "t1", {"n": 1})
        r2 = self.client.call_tool("general", "tok-a", "t2", {"n": 2})
        r3 = self.client.call_tool("full", "tok-a", "t3", {"n": 3})
        r4 = self.client.call_tool("general", "tok-b", "t4", {"n": 4})

        s1 = json.loads(r1["content"][0]["text"])["sid"]
        s2 = json.loads(r2["content"][0]["text"])["sid"]
        s3 = json.loads(r3["content"][0]["text"])["sid"]
        s4 = json.loads(r4["content"][0]["text"])["sid"]
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1, s3)
        self.assertNotEqual(s1, s4)

        init_calls = [r for r in self.requests_log if r[2] == "initialize"]
        self.assertEqual(len(init_calls), 3)

    def test_list_tools_drops_direct_only_sanmemory_tools(self) -> None:
        names = [t["name"] for t in self.client.list_tools("general", "tok-a")]
        self.assertEqual(names, [t["name"] for t in SAMPLE_GENERAL_TOOLS])

    def test_reinitializes_once_on_stale_session_404(self) -> None:
        r1 = self.client.call_tool("general", "tok-a", "t1", {})
        old_sid = json.loads(r1["content"][0]["text"])["sid"]

        with self.lock:
            self.active_sessions.clear()

        r2 = self.client.call_tool("general", "tok-a", "t2", {})
        new_sid = json.loads(r2["content"][0]["text"])["sid"]
        self.assertNotEqual(old_sid, new_sid)
        init_calls = [r for r in self.requests_log if r[2] == "initialize"]
        self.assertEqual(len(init_calls), 2)

    def test_does_not_reinitialize_on_429(self) -> None:
        self.client.call_tool("general", "tok-a", "t1", {})
        self.fail_next_call_status = 429
        with self.assertRaises(cfp.UpstreamError) as ctx:
            self.client.call_tool("general", "tok-a", "t2", {})
        self.assertEqual(ctx.exception.status, 429)
        init_calls = [r for r in self.requests_log if r[2] == "initialize"]
        self.assertEqual(len(init_calls), 1)

    def test_concurrent_first_calls_initialize_once(self) -> None:
        results: list[str] = []
        errors: list[Exception] = []
        barrier = threading.Barrier(6)

        def worker(i: int) -> None:
            try:
                barrier.wait()
                r = self.client.call_tool("general", "tok-concurrent", f"t{i}", {"i": i})
                results.append(json.loads(r["content"][0]["text"])["sid"])
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(set(results)), 1)
        init_calls = [r for r in self.requests_log if r[2] == "initialize"]
        self.assertEqual(len(init_calls), 1)


if __name__ == "__main__":
    unittest.main()
