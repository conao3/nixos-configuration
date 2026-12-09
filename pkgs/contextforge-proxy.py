#!/usr/bin/env python3
"""Progressive-disclosure MCP proxy with OAuth 2.1 + DCR in front of IBM ContextForge.

Exposes only 4 meta-tools (`list_services`, `search_tools`, `describe_tool`, `call_tool`)
per Virtual Server profile (`general`, `full`) and implements:
- RFC 9728 Protected Resource Metadata (`/.well-known/oauth-protected-resource*`)
- RFC 8414 Authorization Server Metadata (`/.well-known/oauth-authorization-server`, `/.well-known/openid-configuration`)
- RFC 7591 Dynamic Client Registration (`POST /mcp-oauth/register`)
- OAuth 2.1 Authorization Code + PKCE S256 + Refresh Token (`/mcp-oauth/authorize`, `/mcp-oauth/token`, `/mcp-oauth/revoke`)
- Pass-through support for static ContextForge scoped Bearer JWTs
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=os.environ.get("CF_PROXY_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("contextforge-proxy")

PROFILES = ("general", "full")

PINNED_SANMEMORY_TOOLS: tuple[tuple[str, str, bool], ...] = (
    ("memory_decide", "memory-decide", True),
    ("memory_search", "memory-search", True),
    ("memory_read", "memory-read", True),
    ("memory_list", "memory-list", True),
    ("memory_apply", "memory-apply", False),
    ("memory_propose", "memory-propose", False),
    ("memory_check", "memory-check", True),
    ("memory_log", "memory-log", True),
    ("memory_restore", "memory-restore", False),
    ("memory_purge", "memory-purge", False),
)
KNOWN_SERVICE_PREFIXES = (
    "google-calendar-personal",
    "google-gmail-personal",
    "google-drive-personal",
    "google-docs-personal",
    "google-sheets-personal",
    "google-calendar-work",
    "google-gmail-work",
    "google-drive-work",
    "google-docs-work",
    "google-sheets-work",
    "sanmemory-general",
    "sanmemory",
    "sanchoris",
    "t3code-helios",
    "sellaite-helios",
    "sellaite-eos",
    "shell-helios",
    "shell-eos",
    "clickup",
    "devin",
    "flovia",
    "freee",
)

SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}

ACCESS_TOKEN_TTL = 30 * 24 * 3600  # 30 days
REFRESH_TOKEN_TTL = 365 * 24 * 3600  # 365 days
AUTH_CODE_TTL = 300  # 5 minutes
CSRF_TTL = 600  # 10 minutes
UPSTREAM_TIMEOUT = 120


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def verify_pkce_s256(verifier: str, expected_challenge: str) -> bool:
    if not verifier or not (43 <= len(verifier) <= 128):
        return False
    try:
        computed = pkce_s256(verifier)
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(computed, expected_challenge)


def is_valid_redirect_uri(uri: str) -> bool:
    if not uri or len(uri) > 2048 or any(c.isspace() for c in uri):
        return False
    parsed = urllib.parse.urlsplit(uri)
    if parsed.fragment:
        return False
    if parsed.scheme == "https" and parsed.netloc:
        return True
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


def infer_service(tool_name: str) -> str:
    for prefix in KNOWN_SERVICE_PREFIXES:
        if tool_name == prefix or tool_name.startswith(prefix + "-") or tool_name.startswith(prefix + "_"):
            return prefix
    parts = tool_name.split("-")
    return parts[0] if parts else "other"


def first_line(text: str, max_len: int = 160) -> str:
    line = " ".join((text or "").strip().splitlines()[:1]).strip()
    if len(line) > max_len:
        return line[: max_len - 1].rstrip() + "…"
    return line


def read_secret_file(path: str | None) -> str:
    if not path:
        return ""
    return Path(path).read_text(encoding="utf-8").strip()


class OAuthStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = Path(db_path).parent
        parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    client_name TEXT NOT NULL,
                    redirect_uris TEXT NOT NULL,
                    token_endpoint_auth_method TEXT NOT NULL,
                    client_secret_sha256 TEXT,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_codes (
                    code_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    resource TEXT,
                    scope TEXT NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS oauth_tokens (
                    token_hash TEXT PRIMARY KEY,
                    token_kind TEXT NOT NULL,
                    client_id TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    resource TEXT,
                    scope TEXT NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER,
                    created_at INTEGER NOT NULL
                );
                """
            )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def register_client(
        self, client_name: str, redirect_uris: list[str], auth_method: str
    ) -> tuple[dict[str, Any], str | None]:
        if not redirect_uris or not all(isinstance(u, str) and is_valid_redirect_uri(u) for u in redirect_uris):
            raise ValueError("redirect_uris must be a non-empty list of valid HTTPS or localhost URIs")
        if auth_method not in ("none", "client_secret_post", "client_secret_basic"):
            raise ValueError(f"unsupported token_endpoint_auth_method: {auth_method}")
        now = int(time.time())
        client_id = f"cfp_cid_{secrets.token_urlsafe(18)}"
        client_secret: str | None = None
        secret_hash: str | None = None
        if auth_method != "none":
            client_secret = f"cfp_cs_{secrets.token_urlsafe(32)}"
            secret_hash = sha256_hex(client_secret)
        name = (client_name or "MCP Client").strip()[:120] or "MCP Client"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO oauth_clients
                    (client_id, client_name, redirect_uris, token_endpoint_auth_method, client_secret_sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (client_id, name, json.dumps(redirect_uris), auth_method, secret_hash, now),
            )
        return (
            {
                "client_id": client_id,
                "client_name": name,
                "redirect_uris": redirect_uris,
                "token_endpoint_auth_method": auth_method,
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "client_id_issued_at": now,
            },
            client_secret,
        )

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_clients WHERE client_id = ?", (client_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "client_id": row["client_id"],
            "client_name": row["client_name"],
            "redirect_uris": json.loads(row["redirect_uris"]),
            "token_endpoint_auth_method": row["token_endpoint_auth_method"],
            "client_secret_sha256": row["client_secret_sha256"],
            "created_at": row["created_at"],
        }

    def create_auth_code(
        self,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        profile: str,
        resource: str | None,
        scope: str,
    ) -> str:
        code = f"cfp_code_{secrets.token_urlsafe(32)}"
        expires_at = int(time.time()) + AUTH_CODE_TTL
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO oauth_codes
                    (code_hash, client_id, redirect_uri, code_challenge, profile, resource, scope, expires_at, used)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (sha256_hex(code), client_id, redirect_uri, code_challenge, profile, resource, scope, expires_at),
            )
        return code

    def consume_auth_code(self, code: str) -> dict[str, Any] | None:
        h = sha256_hex(code)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM oauth_codes WHERE code_hash = ?", (h,)).fetchone()
            if not row or row["used"] != 0 or row["expires_at"] < now:
                return None
            cur = conn.execute("UPDATE oauth_codes SET used = 1 WHERE code_hash = ? AND used = 0", (h,))
            if cur.rowcount != 1:
                return None
        return dict(row)

    def issue_token_pair(
        self, client_id: str, profile: str, resource: str | None, scope: str
    ) -> dict[str, Any]:
        now = int(time.time())
        access_token = f"cfp_at_{secrets.token_urlsafe(36)}"
        refresh_token = f"cfp_rt_{secrets.token_urlsafe(36)}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO oauth_tokens
                    (token_hash, token_kind, client_id, profile, resource, scope, expires_at, revoked_at, created_at)
                VALUES (?, 'access', ?, ?, ?, ?, ?, NULL, ?)
                """,
                (sha256_hex(access_token), client_id, profile, resource, scope, now + ACCESS_TOKEN_TTL, now),
            )
            conn.execute(
                """
                INSERT INTO oauth_tokens
                    (token_hash, token_kind, client_id, profile, resource, scope, expires_at, revoked_at, created_at)
                VALUES (?, 'refresh', ?, ?, ?, ?, ?, NULL, ?)
                """,
                (sha256_hex(refresh_token), client_id, profile, resource, scope, now + REFRESH_TOKEN_TTL, now),
            )
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": ACCESS_TOKEN_TTL,
            "refresh_token": refresh_token,
            "scope": scope,
        }

    def validate_access_token(self, token: str) -> dict[str, Any] | None:
        h = sha256_hex(token)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM oauth_tokens
                WHERE token_hash = ? AND token_kind = 'access' AND revoked_at IS NULL AND expires_at >= ?
                """,
                (h, now),
            ).fetchone()
        return dict(row) if row else None

    def rotate_refresh_token(self, refresh_token: str, client_id: str) -> dict[str, Any] | None:
        h = sha256_hex(refresh_token)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM oauth_tokens
                WHERE token_hash = ? AND token_kind = 'refresh' AND revoked_at IS NULL AND expires_at >= ?
                """,
                (h, now),
            ).fetchone()
            if not row or row["client_id"] != client_id:
                return None
            cur = conn.execute(
                "UPDATE oauth_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (now, h),
            )
            if cur.rowcount != 1:
                return None
            profile = row["profile"]
            resource = row["resource"]
            scope = row["scope"]
        return self.issue_token_pair(client_id, profile, resource, scope)

    def revoke_token(self, token: str) -> None:
        h = sha256_hex(token)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE oauth_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE token_hash = ?",
                (now, h),
            )


class UpstreamError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class UpstreamClient:
    """Talks to local ContextForge Virtual Server Streamable HTTP MCP endpoints."""

    def __init__(
        self,
        upstream_base: str,
        server_ids: dict[str, str],
        catalog_ttl: int = 60,
        session_ttl: int = 300,
    ) -> None:
        self.upstream_base = upstream_base.rstrip("/")
        self.server_ids = server_ids
        self.catalog_ttl = catalog_ttl
        self.session_ttl = session_ttl
        self._cache_lock = threading.Lock()
        self._catalog_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._session_lock = threading.Lock()
        self._sessions: dict[tuple[str, str], tuple[float, str]] = {}
        self._session_init_locks: dict[tuple[str, str], threading.Lock] = {}
        self._rpc_id = 1

    def _endpoint(self, profile: str) -> str:
        return f"{self.upstream_base}/servers/{self.server_ids[profile]}/mcp"

    def _base_headers(self, bearer_token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "contextforge-progressive-proxy/1.0",
        }

    def _next_rpc_id(self) -> int:
        with self._session_lock:
            self._rpc_id += 1
            return self._rpc_id

    def _get_init_lock(self, key: tuple[str, str]) -> threading.Lock:
        with self._session_lock:
            lock = self._session_init_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._session_init_locks[key] = lock
            return lock

    def _get_cached_session(self, key: tuple[str, str]) -> str | None:
        if self.session_ttl <= 0:
            return None
        now = time.monotonic()
        with self._session_lock:
            cached = self._sessions.get(key)
            if cached and cached[0] > now:
                return cached[1]
            if cached is not None:
                self._sessions.pop(key, None)
            return None

    def _touch_session(self, key: tuple[str, str], sid: str) -> None:
        if self.session_ttl <= 0:
            return
        with self._session_lock:
            cached = self._sessions.get(key)
            if cached is None or cached[1] == sid:
                self._sessions[key] = (time.monotonic() + self.session_ttl, sid)

    def _invalidate_session(self, key: tuple[str, str], sid: str) -> None:
        with self._session_lock:
            cached = self._sessions.get(key)
            if cached and cached[1] == sid:
                self._sessions.pop(key, None)

    def _parse_mcp_response(self, raw: bytes, content_type: str) -> dict[str, Any]:
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return {}
        if "text/event-stream" in content_type.lower() or text.startswith("event:") or text.startswith("data:"):
            last_data = None
            for line in text.splitlines():
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload:
                        last_data = payload
            if last_data:
                return json.loads(last_data)
            return {}
        return json.loads(text)

    def _init_session(self, key: tuple[str, str], profile: str, bearer_token: str) -> str | None:
        init_lock = self._get_init_lock(key)
        with init_lock:
            cached = self._get_cached_session(key)
            if cached is not None:
                return cached

            url = self._endpoint(profile)
            headers = self._base_headers(bearer_token)
            init_payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "contextforge-progressive-proxy", "version": "1.0"},
                    },
                }
            ).encode("utf-8")
            try:
                req = urllib.request.Request(url, data=init_payload, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT) as resp:
                    sid = resp.headers.get("mcp-session-id")
                    resp.read()
            except urllib.error.HTTPError as exc:
                try:
                    body = exc.read().decode("utf-8", errors="replace")[:300]
                finally:
                    exc.close()
                raise UpstreamError(exc.code, body or exc.reason) from exc
            except Exception as exc:
                raise UpstreamError(502, f"upstream initialize failed: {exc}") from exc

            if sid and self.session_ttl > 0:
                with self._session_lock:
                    self._sessions[key] = (time.monotonic() + self.session_ttl, sid)
            return sid

    def _post_rpc(
        self,
        url: str,
        bearer_token: str,
        sid: str | None,
        method: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        headers = self._base_headers(bearer_token)
        if sid:
            headers["mcp-session-id"] = sid
        call_payload = json.dumps(
            {"jsonrpc": "2.0", "id": self._next_rpc_id(), "method": method, "params": params}
        ).encode("utf-8")
        req = urllib.request.Request(url, data=call_payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT) as resp:
            ct = resp.headers.get("Content-Type", "")
            raw = resp.read()
            return self._parse_mcp_response(raw, ct)

    def _rpc_session(self, profile: str, bearer_token: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        url = self._endpoint(profile)
        key = (profile, sha256_hex(bearer_token))
        sid = self._get_cached_session(key)
        reused = sid is not None
        if sid is None:
            sid = self._init_session(key, profile, bearer_token)

        try:
            res = self._post_rpc(url, bearer_token, sid, method, params)
            if sid:
                self._touch_session(key, sid)
            return res
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")[:300]
            finally:
                exc.close()
            if reused and sid and exc.code in (400, 404):
                self._invalidate_session(key, sid)
                new_sid = self._init_session(key, profile, bearer_token)
                try:
                    res = self._post_rpc(url, bearer_token, new_sid, method, params)
                    if new_sid:
                        self._touch_session(key, new_sid)
                    return res
                except urllib.error.HTTPError as retry_exc:
                    try:
                        retry_body = retry_exc.read().decode("utf-8", errors="replace")[:300]
                    finally:
                        retry_exc.close()
                    raise UpstreamError(retry_exc.code, retry_body or retry_exc.reason) from retry_exc
                except Exception as retry_exc:
                    raise UpstreamError(502, f"upstream {method} failed: {retry_exc}") from retry_exc
            raise UpstreamError(exc.code, body or exc.reason) from exc
        except Exception as exc:
            raise UpstreamError(502, f"upstream {method} failed: {exc}") from exc

    def list_tools(self, profile: str, bearer_token: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        key = (profile, sha256_hex(bearer_token))
        now = time.monotonic()
        if not force_refresh:
            with self._cache_lock:
                cached = self._catalog_cache.get(key)
                if cached and cached[0] > now:
                    return cached[1]
        resp = self._rpc_session(profile, bearer_token, "tools/list", {})
        if "error" in resp:
            err = resp["error"]
            raise UpstreamError(502, str(err.get("message", err)))
        tools = resp.get("result", {}).get("tools", [])
        with self._cache_lock:
            self._catalog_cache[key] = (now + self.catalog_ttl, tools)
        return tools

    def call_tool(self, profile: str, bearer_token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self._rpc_session(
            profile,
            bearer_token,
            "tools/call",
            {"name": name, "arguments": arguments},
        )
        if "error" in resp:
            err = resp["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            return {"content": [{"type": "text", "text": f"Upstream error: {msg}"}], "isError": True}
        return resp.get("result", {"content": [{"type": "text", "text": ""}]})


def search_catalog(
    tools: list[dict[str, Any]],
    query: str = "",
    service: str = "",
    limit: int = 20,
) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit or 20), 50))
    svc_filter = (service or "").strip().lower()
    tokens = [t for t in re.split(r"[\s/_-]+", (query or "").strip().lower()) if t]

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for tool in tools:
        name = tool.get("name", "")
        svc = infer_service(name)
        desc = tool.get("description") or ""
        if svc_filter and svc_filter not in svc.lower():
            continue
        if not tokens:
            score = 1
        else:
            name_l = name.lower()
            svc_l = svc.lower()
            desc_l = desc.lower()
            hay = f"{svc_l} {name_l} {desc_l}"
            score = 0
            matched = 0
            for tok in tokens:
                if tok in name_l:
                    score += 10
                    matched += 1
                elif tok in svc_l:
                    score += 8
                    matched += 1
                elif tok in desc_l:
                    score += 3
                    matched += 1
                elif tok in hay:
                    score += 1
                    matched += 1
            if matched == 0:
                continue
            if matched == len(tokens):
                score += 20
        schema = tool.get("inputSchema") or {}
        props = list((schema.get("properties") or {}).keys())
        required = list(schema.get("required") or [])
        scored.append(
            (
                -score,
                name,
                {
                    "name": name,
                    "service": svc,
                    "description": first_line(desc),
                    "required": required,
                    "params": props[:12],
                },
            )
        )
    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:limit]]


def summarize_services(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[str]] = {}
    for tool in tools:
        name = tool.get("name", "")
        groups.setdefault(infer_service(name), []).append(name)
    out = []
    for svc in sorted(groups):
        names = sorted(groups[svc])
        out.append(
            {
                "service": svc,
                "tool_count": len(names),
                "sample_tools": names[:5],
            }
        )
    return out


def pinned_sanmemory_map(profile: str, upstream_tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_name = {t.get("name"): t for t in upstream_tools}
    prefixes = ("sanmemory-general-", "sanmemory-") if profile == "general" else ("sanmemory-", "sanmemory-general-")
    mapped: dict[str, dict[str, Any]] = {}
    for alias, suffix, _ in PINNED_SANMEMORY_TOOLS:
        for pref in prefixes:
            cand = f"{pref}{suffix}"
            if cand in by_name:
                mapped[alias] = by_name[cand]
                break
    return mapped


def pinned_tools_spec(profile: str, upstream_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapped = pinned_sanmemory_map(profile, upstream_tools)
    out: list[dict[str, Any]] = []
    for alias, _, is_ro in PINNED_SANMEMORY_TOOLS:
        up = mapped.get(alias)
        if not up:
            continue
        schema = up.get("inputSchema") or {"type": "object", "properties": {}}
        if "type" not in schema:
            schema = {"type": "object", **schema}
        spec: dict[str, Any] = {
            "name": alias,
            "description": up.get("description") or f"Pinned sanmemory tool ({up.get('name')}).",
            "inputSchema": schema,
            "annotations": {
                "readOnlyHint": is_ro,
                "idempotentHint": is_ro,
                "openWorldHint": False,
            },
        }
        out.append(spec)
    return out


def meta_tools_spec(profile: str) -> list[dict[str, Any]]:
    scope_hint = (
        "sanmemory (general), personal Google (Calendar/Gmail/Drive/Docs/Sheets), ClickUp, T3 Code, Devin, Flovia, Sellaite, Shell (helios/eos)"
        if profile == "general"
        else "sanmemory (full), personal & work Google, freee, Sanchoris, ClickUp, T3 Code, Devin, Flovia, Sellaite, Shell (helios/eos)"
    )
    return [
        {
            "name": "list_services",
            "description": (
                f"List all available MCP services and tool counts in this ContextForge '{profile}' profile "
                f"({scope_hint}). Call this first when you are unsure which service handles a request."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "refresh": {
                        "type": "boolean",
                        "description": "Force refresh of the upstream tool catalog cache.",
                    }
                },
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "search_tools",
            "description": (
                "Search available tools by keyword and/or service name. Returns compact matching tool names, "
                "one-line descriptions, and required argument names."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keywords to search across service, tool name, and description.",
                    },
                    "service": {
                        "type": "string",
                        "description": "Optional service prefix filter (e.g. 'sanmemory', 'google-calendar-personal', 'clickup', 't3code-helios').",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                        "description": "Maximum results to return (default 20, max 50).",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "describe_tool",
            "description": (
                "Fetch the full description and JSON inputSchema for one or more tool names before calling `call_tool`."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Single exact tool name returned by `search_tools`.",
                    },
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 10,
                        "description": "Optional list of up to 10 exact tool names to describe in one call.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "call_tool",
            "description": (
                "Execute any discovered tool by exact name with JSON arguments matching its inputSchema."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Exact upstream tool name (from `search_tools` / `describe_tool`).",
                    },
                    "arguments": {
                        "type": "object",
                        "description": "Tool arguments object matching the tool's inputSchema.",
                        "default": {},
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            "annotations": {
                "openWorldHint": True,
            },
        },
    ]


class ProxyConfig:
    def __init__(
        self,
        public_url: str,
        upstream_url: str,
        db_path: str,
        admin_password: str,
        profile_tokens: dict[str, str],
        server_ids: dict[str, str],
        catalog_ttl: int = 60,
    ) -> None:
        self.public_url = public_url.rstrip("/")
        self.upstream_url = upstream_url.rstrip("/")
        self.db_path = db_path
        self.admin_password = admin_password
        self.profile_tokens = profile_tokens
        self.server_ids = server_ids
        self.catalog_ttl = catalog_ttl
        self.csrf_key = hashlib.sha256(f"cfp-csrf:{admin_password}".encode("utf-8")).digest()

    @classmethod
    def from_env(cls) -> "ProxyConfig":
        admin_pw = os.environ.get("CF_PROXY_ADMIN_PASSWORD") or read_secret_file(
            os.environ.get("CF_PROXY_ADMIN_PASSWORD_FILE")
        )
        gen_tok = os.environ.get("CF_PROXY_GENERAL_TOKEN") or read_secret_file(
            os.environ.get("CF_PROXY_GENERAL_TOKEN_FILE")
        )
        full_tok = os.environ.get("CF_PROXY_FULL_TOKEN") or read_secret_file(
            os.environ.get("CF_PROXY_FULL_TOKEN_FILE")
        )
        if not admin_pw:
            raise RuntimeError("CF_PROXY_ADMIN_PASSWORD or CF_PROXY_ADMIN_PASSWORD_FILE must be set")
        return cls(
            public_url=os.environ.get("CF_PROXY_PUBLIC_URL", "https://mcp.conao3.com"),
            upstream_url=os.environ.get("CF_PROXY_UPSTREAM_URL", "http://127.0.0.1:4446"),
            db_path=os.environ.get("CF_PROXY_DB_PATH", "/var/lib/contextforge-proxy/oauth.db"),
            admin_password=admin_pw,
            profile_tokens={"general": gen_tok, "full": full_tok},
            server_ids={
                "general": os.environ.get("CF_PROXY_GENERAL_SERVER_ID", "538486d28d054fc08c9cd23374f8e8db"),
                "full": os.environ.get("CF_PROXY_FULL_SERVER_ID", "360a1ac9a777476bbdd33af4835446fe"),
            },
            catalog_ttl=int(os.environ.get("CF_PROXY_CATALOG_TTL", "60")),
        )

    def make_csrf(self) -> str:
        ts = str(int(time.time()))
        nonce = secrets.token_urlsafe(12)
        payload = f"{ts}.{nonce}"
        sig = hmac.new(self.csrf_key, payload.encode("ascii"), hashlib.sha256).hexdigest()[:32]
        return f"{payload}.{sig}"

    def verify_csrf(self, token: str) -> bool:
        parts = (token or "").split(".")
        if len(parts) != 3:
            return False
        ts_s, nonce, sig = parts
        if not ts_s.isdigit():
            return False
        age = int(time.time()) - int(ts_s)
        if age < -30 or age > CSRF_TTL:
            return False
        expected = hmac.new(
            self.csrf_key, f"{ts_s}.{nonce}".encode("ascii"), hashlib.sha256
        ).hexdigest()[:32]
        return hmac.compare_digest(sig, expected)


class ProxyApp:
    def __init__(self, config: ProxyConfig, upstream: UpstreamClient | None = None) -> None:
        self.config = config
        self.store = OAuthStore(config.db_path)
        self.upstream = upstream or UpstreamClient(
            config.upstream_url, config.server_ids, config.catalog_ttl
        )

    def allowed_resources(self) -> set[str]:
        base = self.config.public_url
        return {
            base,
            f"{base}/p/mcp",
            f"{base}/p/general/mcp",
            f"{base}/p/full/mcp",
        }

    def validate_resource(self, resource: str | None) -> bool:
        if not resource or not resource.strip():
            return True
        return resource.strip().rstrip("/") in self.allowed_resources()

    def resource_for_profile(self, profile: str) -> str:
        return f"{self.config.public_url}/p/{profile}/mcp"

    def protected_resource_metadata(self, path: str) -> dict[str, Any]:
        profile = "full" if "/p/full" in path else "general"
        return {
            "resource": self.resource_for_profile(profile),
            "authorization_servers": [self.config.public_url],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [f"mcp:{profile}", "offline_access"],
        }

    def authorization_server_metadata(self) -> dict[str, Any]:
        base = self.config.public_url
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/mcp-oauth/authorize",
            "token_endpoint": f"{base}/mcp-oauth/token",
            "registration_endpoint": f"{base}/mcp-oauth/register",
            "revocation_endpoint": f"{base}/mcp-oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": [
                "none",
                "client_secret_post",
                "client_secret_basic",
            ],
            "revocation_endpoint_auth_methods_supported": [
                "none",
                "client_secret_post",
                "client_secret_basic",
            ],
            "scopes_supported": ["mcp:general", "mcp:full", "offline_access"],
        }

    def resolve_profile_from_request(self, resource: str | None, scope: str | None) -> str:
        if resource and "/p/full" in resource:
            return "full"
        if resource and ("/p/general" in resource or "/p/mcp" in resource):
            return "general"
        if scope and "mcp:full" in scope.split():
            return "full"
        return "general"

    def resolve_upstream_bearer(self, profile: str, raw_bearer: str) -> tuple[str | None, int, str]:
        """Returns (upstream_bearer_token, http_status, error_msg)."""
        if not raw_bearer:
            return None, 401, "missing bearer token"
        if raw_bearer.startswith("cfp_at_"):
            rec = self.store.validate_access_token(raw_bearer)
            if not rec:
                return None, 401, "invalid or expired access token"
            if profile == "full" and rec["profile"] != "full":
                return None, 403, f"token scope is '{rec['profile']}', cannot access '{profile}'"
            tok = self.config.profile_tokens.get(profile, "")
            if not tok:
                return None, 500, f"upstream token for profile '{profile}' not configured"
            return tok, 200, ""
        # Static ContextForge scoped Bearer JWT pass-through
        return raw_bearer, 200, ""

    def handle_mcp_rpc(
        self, profile: str, upstream_token: str, payload: Any
    ) -> tuple[int, dict[str, Any] | None]:
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            return 400, {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
            }
        method = payload.get("method", "")
        req_id = payload.get("id")
        params = payload.get("params") or {}

        # Notifications have no id -> 202 Accepted
        if "id" not in payload or req_id is None and method.startswith("notifications/"):
            return 202, None

        if method == "initialize":
            # Verify upstream token is valid on initialize so invalid static tokens get 401 immediately
            self.upstream.list_tools(profile, upstream_token)
            requested_ver = params.get("protocolVersion", "2025-03-26")
            proto = requested_ver if requested_ver in SUPPORTED_PROTOCOL_VERSIONS else "2025-03-26"
            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": f"contextforge-progressive-{profile}",
                        "version": "1.0.0",
                    },
                    "instructions": (
                        f"This is the progressive-disclosure ContextForge MCP gateway (profile: {profile}). "
                        "Core `sanmemory` tools (`memory_decide`, `memory_search`, `memory_read`, `memory_list`, "
                        "`memory_apply`, `memory_propose`, `memory_check`, `memory_log`, `memory_restore`, `memory_purge`) "
                        "are pinned directly at the top level for immediate 1-hop memory access. "
                        "For all other services (Google, ClickUp, T3 Code, Devin, Flovia, Sellaite, Shell, freee, Sanchoris), "
                        "use `list_services` or `search_tools` to find tools, `describe_tool` to inspect exact inputSchema, "
                        "and `call_tool` to run any discovered tool."
                    ),
                },
            }

        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            # Ensure upstream token is valid (cached after first call)
            tools = self.upstream.list_tools(profile, upstream_token)
            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": meta_tools_spec(profile) + pinned_tools_spec(profile, tools)},
            }

        if method == "tools/call":
            tool_name = params.get("name", "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "arguments must be an object"}],
                        "isError": True,
                    },
                }

            if tool_name == "list_services":
                tools = self.upstream.list_tools(
                    profile, upstream_token, force_refresh=bool(args.get("refresh"))
                )
                summary = {
                    "profile": profile,
                    "total_tools": len(tools),
                    "services": summarize_services(tools),
                }
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(summary, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }

            if tool_name == "search_tools":
                tools = self.upstream.list_tools(profile, upstream_token)
                matches = search_catalog(
                    tools,
                    query=str(args.get("query") or ""),
                    service=str(args.get("service") or ""),
                    limit=int(args.get("limit") or 20),
                )
                body = {
                    "profile": profile,
                    "match_count": len(matches),
                    "total_tools": len(tools),
                    "tools": matches,
                }
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }

            if tool_name == "describe_tool":
                tools = self.upstream.list_tools(profile, upstream_token)
                by_name = {t.get("name"): t for t in tools}
                req_names: list[str] = []
                if isinstance(args.get("name"), str) and args["name"].strip():
                    req_names.append(args["name"].strip())
                if isinstance(args.get("names"), list):
                    for n in args["names"][:10]:
                        if isinstance(n, str) and n.strip() and n.strip() not in req_names:
                            req_names.append(n.strip())
                if not req_names:
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": "Provide `name` or `names`."}],
                            "isError": True,
                        },
                    }
                found = []
                missing = []
                for n in req_names[:10]:
                    t = by_name.get(n)
                    if t:
                        found.append(
                            {
                                "name": t.get("name"),
                                "service": infer_service(t.get("name", "")),
                                "description": t.get("description") or "",
                                "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
                            }
                        )
                    else:
                        missing.append(
                            {
                                "name": n,
                                "suggestions": [m["name"] for m in search_catalog(tools, query=n, limit=5)],
                            }
                        )
                return 200, {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"tools": found, "not_found": missing}, ensure_ascii=False, indent=2
                                ),
                            }
                        ],
                        "isError": len(found) == 0,
                    },
                }

            if tool_name == "call_tool":
                target = str(args.get("name") or "").strip()
                target_args = args.get("arguments")
                if target_args is None:
                    target_args = {}
                if not target:
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": "`name` is required."}],
                            "isError": True,
                        },
                    }
                if not isinstance(target_args, dict):
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": "`arguments` must be a JSON object."}],
                            "isError": True,
                        },
                    }
                tools = self.upstream.list_tools(profile, upstream_token)
                valid_names = {t.get("name") for t in tools}
                if target not in valid_names:
                    # Retry once with refreshed catalog in case a tool was just added
                    tools = self.upstream.list_tools(profile, upstream_token, force_refresh=True)
                    valid_names = {t.get("name") for t in tools}
                if target not in valid_names:
                    suggestions = [m["name"] for m in search_catalog(tools, query=target, limit=5)]
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            "error": f"Unknown tool '{target}' in profile '{profile}'",
                                            "suggestions": suggestions,
                                        },
                                        ensure_ascii=False,
                                    ),
                                }
                            ],
                            "isError": True,
                        },
                    }
                result = self.upstream.call_tool(profile, upstream_token, target, target_args)
                return 200, {"jsonrpc": "2.0", "id": req_id, "result": result}

            # Direct dispatch for pinned sanmemory tools (e.g. `memory_read`, `memory_decide`)
            tools = self.upstream.list_tools(profile, upstream_token)
            pinned = pinned_sanmemory_map(profile, tools)
            if tool_name in pinned:
                target = str(pinned[tool_name].get("name") or "")
                result = self.upstream.call_tool(profile, upstream_token, target, args)
                return 200, {"jsonrpc": "2.0", "id": req_id, "result": result}

            return 200, {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }

        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def decode_basic_auth(header_val: str | None) -> tuple[str, str] | None:
    if not header_val or not header_val.startswith("Basic "):
        return None
    try:
        raw = base64.b64decode(header_val[6:].strip()).decode("utf-8")
    except Exception:
        return None
    if ":" not in raw:
        return None
    cid, csec = raw.split(":", 1)
    return urllib.parse.unquote_plus(cid), urllib.parse.unquote_plus(csec)


def render_consent_html(
    *,
    client_name: str,
    redirect_uri: str,
    client_id: str,
    state: str,
    code_challenge: str,
    resource: str,
    default_profile: str,
    csrf_token: str,
    error_message: str = "",
) -> str:
    err_html = (
        f'<p style="color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;padding:10px;border-radius:6px;">'
        f"{html.escape(error_message)}</p>"
        if error_message
        else ""
    )
    gen_sel = "checked" if default_profile != "full" else ""
    full_sel = "checked" if default_profile == "full" else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Authorize MCP Access — mcp.conao3.com</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:24px; }}
    .card {{ max-width:460px; margin:40px auto; background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:24px; box-shadow:0 4px 16px rgba(15,23,42,.06); }}
    h1 {{ font-size:20px; margin:0 0 8px; }}
    .meta {{ font-size:13px; color:#475569; margin:0 0 16px; word-break:break-all; }}
    label {{ display:block; font-size:14px; font-weight:600; margin:12px 0 6px; }}
    input[type=password] {{ width:100%; box-sizing:border-box; padding:10px; border:1px solid #cbd5e1; border-radius:8px; font-size:14px; }}
    .radio {{ display:flex; align-items:center; gap:8px; font-weight:400; margin:6px 0; }}
    .actions {{ display:flex; gap:10px; margin-top:20px; }}
    button {{ flex:1; padding:10px 14px; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; border:1px solid #cbd5e1; background:#fff; }}
    button.primary {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Authorize ContextForge MCP</h1>
    <p class="meta">
      <strong>Client:</strong> {html.escape(client_name)}<br>
      <strong>Redirect:</strong> {html.escape(redirect_uri)}
    </p>
    {err_html}
    <form method="POST" action="/mcp-oauth/authorize">
      <input type="hidden" name="csrf" value="{html.escape(csrf_token)}">
      <input type="hidden" name="client_id" value="{html.escape(client_id)}">
      <input type="hidden" name="redirect_uri" value="{html.escape(redirect_uri)}">
      <input type="hidden" name="state" value="{html.escape(state)}">
      <input type="hidden" name="code_challenge" value="{html.escape(code_challenge)}">
      <input type="hidden" name="code_challenge_method" value="S256">
      <input type="hidden" name="resource" value="{html.escape(resource)}">
      <label>Access Scope</label>
      <label class="radio"><input type="radio" name="profile" value="general" {gen_sel}> <span><strong>general</strong> — sanmemory (no clients/**), personal Google, ClickUp, T3 Code, Devin, Flovia</span></label>
      <label class="radio"><input type="radio" name="profile" value="full" {full_sel}> <span><strong>full</strong> — all gateways including work Google, freee, Sanchoris, full sanmemory</span></label>
      <label for="pw">Owner Password</label>
      <input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>
      <div class="actions">
        <button type="submit" name="decision" value="deny" formnovalidate>Deny</button>
        <button type="submit" name="decision" value="approve" class="primary">Approve</button>
      </div>
    </form>
  </div>
</body>
</html>"""


def make_handler(app: ProxyApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            log.info("%s - %s", self.address_string(), fmt % args)

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
            )
            self.send_header("Access-Control-Expose-Headers", "WWW-Authenticate, Mcp-Session-Id")

        def _send_json(
            self, status: int, body: Any, extra_headers: dict[str, str] | None = None
        ) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, status: int, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(raw)

        def _send_empty(self, status: int, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Length", "0")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()

        def _read_body(self, max_bytes: int = 2 * 1024 * 1024) -> bytes:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > max_bytes:
                raise ValueError("request body too large")
            return self.rfile.read(length) if length else b""

        def _parse_profile_path(self, path: str) -> str | None:
            if path in ("/p/mcp", "/p/general/mcp"):
                return "general"
            if path == "/p/full/mcp":
                return "full"
            return None

        def _www_authenticate(self, profile: str) -> str:
            meta_url = f"{app.config.public_url}/.well-known/oauth-protected-resource/p/{profile}/mcp"
            return f'Bearer resource_metadata="{meta_url}"'

        def _extract_bearer(self) -> str:
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer "):
                return auth[7:].strip()
            return ""

        def do_OPTIONS(self) -> None:
            self._send_empty(HTTPStatus.NO_CONTENT)

        def do_HEAD(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if (
                path == "/p/health"
                or path == "/.well-known/oauth-protected-resource"
                or path.startswith("/.well-known/oauth-protected-resource/")
                or path == "/.well-known/oauth-authorization-server"
                or path.startswith("/.well-known/oauth-authorization-server/")
                or path == "/.well-known/openid-configuration"
                or path.startswith("/.well-known/openid-configuration/")
            ):
                self._send_empty(200)
                return
            profile = self._parse_profile_path(path)
            if profile:
                raw_bearer = self._extract_bearer()
                if not raw_bearer:
                    self._send_empty(401, {"WWW-Authenticate": self._www_authenticate(profile)})
                    return
                self._send_empty(200)
                return
            self._send_empty(404)

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if self._parse_profile_path(parsed.path):
                self._send_empty(HTTPStatus.NO_CONTENT)
                return
            self._send_json(404, {"error": "not_found"})

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if path == "/p/health":
                self._send_json(200, {"status": "ok", "service": "contextforge-progressive-proxy"})
                return

            if path == "/.well-known/oauth-protected-resource" or path.startswith(
                "/.well-known/oauth-protected-resource/"
            ):
                self._send_json(200, app.protected_resource_metadata(path))
                return

            if (
                path == "/.well-known/oauth-authorization-server"
                or path.startswith("/.well-known/oauth-authorization-server/")
                or path == "/.well-known/openid-configuration"
                or path.startswith("/.well-known/openid-configuration/")
            ):
                self._send_json(200, app.authorization_server_metadata())
                return

            if path == "/mcp-oauth/authorize":
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                self._handle_authorize_get({k: v[0] for k, v in qs.items()})
                return

            profile = self._parse_profile_path(path)
            if profile:
                raw_bearer = self._extract_bearer()
                if not raw_bearer:
                    self._send_json(
                        401,
                        {"error": "unauthorized"},
                        {"WWW-Authenticate": self._www_authenticate(profile)},
                    )
                    return
                self._send_empty(405, {"Allow": "POST, DELETE, OPTIONS"})
                return

            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if path == "/mcp-oauth/register":
                self._handle_register()
                return
            if path == "/mcp-oauth/authorize":
                self._handle_authorize_post()
                return
            if path == "/mcp-oauth/token":
                self._handle_token()
                return
            if path == "/mcp-oauth/revoke":
                self._handle_revoke()
                return

            profile = self._parse_profile_path(path)
            if profile:
                self._handle_mcp_post(profile)
                return

            self._send_json(404, {"error": "not_found"})

        def _handle_register(self) -> None:
            try:
                body = json.loads(self._read_body().decode("utf-8") or "{}")
            except Exception:
                self._send_json(400, {"error": "invalid_client_metadata", "error_description": "invalid JSON"})
                return
            try:
                meta, secret = app.store.register_client(
                    client_name=str(body.get("client_name") or ""),
                    redirect_uris=list(body.get("redirect_uris") or []),
                    auth_method=str(body.get("token_endpoint_auth_method") or "none"),
                )
            except ValueError as exc:
                self._send_json(400, {"error": "invalid_client_metadata", "error_description": str(exc)})
                return
            if secret is not None:
                meta["client_secret"] = secret
                meta["client_secret_expires_at"] = 0
            self._send_json(201, meta, {"Cache-Control": "no-store"})

        def _validate_authorize_params(self, params: dict[str, str]) -> tuple[dict[str, Any] | None, str | None]:
            if params.get("response_type") != "code":
                return None, "unsupported response_type (must be 'code')"
            client_id = params.get("client_id", "")
            client = app.store.get_client(client_id)
            if not client:
                return None, "unknown client_id"
            redirect_uri = params.get("redirect_uri", "")
            if redirect_uri not in client["redirect_uris"]:
                return None, "redirect_uri does not match registered client"
            if not params.get("code_challenge") or params.get("code_challenge_method", "S256") != "S256":
                return None, "PKCE S256 code_challenge is required"
            if not app.validate_resource(params.get("resource")):
                return None, "invalid resource indicator"
            return client, None

        def _handle_authorize_get(self, params: dict[str, str]) -> None:
            client, err = self._validate_authorize_params(params)
            if err or not client:
                self._send_json(400, {"error": "invalid_request", "error_description": err or "invalid"})
                return
            default_profile = app.resolve_profile_from_request(params.get("resource"), params.get("scope"))
            page = render_consent_html(
                client_name=client["client_name"],
                redirect_uri=params["redirect_uri"],
                client_id=client["client_id"],
                state=params.get("state", ""),
                code_challenge=params["code_challenge"],
                resource=params.get("resource", ""),
                default_profile=default_profile,
                csrf_token=app.config.make_csrf(),
            )
            self._send_html(200, page)

        def _handle_authorize_post(self) -> None:
            try:
                raw = self._read_body().decode("utf-8")
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
            except Exception:
                self._send_json(400, {"error": "invalid_request"})
                return
            form.setdefault("response_type", "code")
            client, err = self._validate_authorize_params(form)
            if err or not client:
                self._send_json(400, {"error": "invalid_request", "error_description": err or "invalid"})
                return
            redirect_uri = form["redirect_uri"]
            state = form.get("state", "")
            profile = form.get("profile", "general")
            if profile not in PROFILES:
                profile = "general"

            def redirect_with(extra: dict[str, str]) -> None:
                parts = urllib.parse.urlsplit(redirect_uri)
                q = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
                q.extend((k, v) for k, v in extra.items() if v != "")
                target = urllib.parse.urlunsplit(
                    (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(q), parts.fragment)
                )
                self._send_empty(302, {"Location": target, "Cache-Control": "no-store"})

            if not app.config.verify_csrf(form.get("csrf", "")):
                self._send_html(
                    400,
                    render_consent_html(
                        client_name=client["client_name"],
                        redirect_uri=redirect_uri,
                        client_id=client["client_id"],
                        state=state,
                        code_challenge=form["code_challenge"],
                        resource=form.get("resource", ""),
                        default_profile=profile,
                        csrf_token=app.config.make_csrf(),
                        error_message="Form expired. Please try again.",
                    ),
                )
                return

            if form.get("decision") != "approve":
                redirect_with({"error": "access_denied", "state": state})
                return

            password = form.get("password", "")
            if not hmac.compare_digest(password, app.config.admin_password):
                self._send_html(
                    401,
                    render_consent_html(
                        client_name=client["client_name"],
                        redirect_uri=redirect_uri,
                        client_id=client["client_id"],
                        state=state,
                        code_challenge=form["code_challenge"],
                        resource=form.get("resource", ""),
                        default_profile=profile,
                        csrf_token=app.config.make_csrf(),
                        error_message="Invalid password.",
                    ),
                )
                return

            scope = f"mcp:{profile} offline_access"
            code = app.store.create_auth_code(
                client_id=client["client_id"],
                redirect_uri=redirect_uri,
                code_challenge=form["code_challenge"],
                profile=profile,
                resource=form.get("resource") or app.resource_for_profile(profile),
                scope=scope,
            )
            redirect_with({"code": code, "state": state})

        def _parse_oauth_form_or_json(self) -> dict[str, str]:
            raw = self._read_body().decode("utf-8")
            ct = (self.headers.get("Content-Type") or "").lower()
            if "application/json" in ct:
                data = json.loads(raw or "{}")
                return {str(k): "" if v is None else str(v) for k, v in data.items()}
            return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

        def _authenticate_client(self, params: dict[str, str]) -> tuple[dict[str, Any] | None, str | None]:
            basic = decode_basic_auth(self.headers.get("Authorization"))
            client_id = basic[0] if basic else params.get("client_id", "")
            client_secret = basic[1] if basic else params.get("client_secret", "")
            client = app.store.get_client(client_id)
            if not client:
                return None, "invalid_client"
            method = client["token_endpoint_auth_method"]
            if method == "none":
                return client, None
            expected_hash = client.get("client_secret_sha256") or ""
            if not client_secret or not hmac.compare_digest(sha256_hex(client_secret), expected_hash):
                return None, "invalid_client"
            return client, None

        def _handle_token(self) -> None:
            no_store = {"Cache-Control": "no-store", "Pragma": "no-cache"}
            try:
                params = self._parse_oauth_form_or_json()
            except Exception:
                self._send_json(400, {"error": "invalid_request"}, no_store)
                return

            client, err = self._authenticate_client(params)
            if err or not client:
                self._send_json(401, {"error": "invalid_client"}, no_store)
                return

            grant_type = params.get("grant_type", "")
            if grant_type == "authorization_code":
                code = params.get("code", "")
                verifier = params.get("code_verifier", "")
                redirect_uri = params.get("redirect_uri", "")
                if not app.validate_resource(params.get("resource")):
                    self._send_json(400, {"error": "invalid_target"}, no_store)
                    return
                rec = app.store.consume_auth_code(code)
                if not rec or rec["client_id"] != client["client_id"] or rec["redirect_uri"] != redirect_uri:
                    self._send_json(400, {"error": "invalid_grant"}, no_store)
                    return
                if not verify_pkce_s256(verifier, rec["code_challenge"]):
                    self._send_json(400, {"error": "invalid_grant", "error_description": "PKCE verification failed"}, no_store)
                    return
                pair = app.store.issue_token_pair(
                    client_id=client["client_id"],
                    profile=rec["profile"],
                    resource=rec["resource"],
                    scope=rec["scope"],
                )
                self._send_json(200, pair, no_store)
                return

            if grant_type == "refresh_token":
                rt = params.get("refresh_token", "")
                pair = app.store.rotate_refresh_token(rt, client["client_id"])
                if not pair:
                    self._send_json(400, {"error": "invalid_grant"}, no_store)
                    return
                self._send_json(200, pair, no_store)
                return

            self._send_json(400, {"error": "unsupported_grant_type"}, no_store)

        def _handle_revoke(self) -> None:
            try:
                params = self._parse_oauth_form_or_json()
            except Exception:
                self._send_json(400, {"error": "invalid_request"})
                return
            tok = params.get("token", "")
            if tok:
                app.store.revoke_token(tok)
            self._send_empty(200, {"Cache-Control": "no-store"})

        def _handle_mcp_post(self, profile: str) -> None:
            # Always drain request body before returning early so HTTP/1.1 keep-alive stays synchronized.
            try:
                raw_body = self._read_body()
            except ValueError:
                self.close_connection = True
                self._send_json(413, {"error": "payload_too_large"})
                return

            raw_bearer = self._extract_bearer()
            upstream_tok, status, err_msg = app.resolve_upstream_bearer(profile, raw_bearer)
            if status != 200 or not upstream_tok:
                hdrs = {"WWW-Authenticate": self._www_authenticate(profile)} if status == 401 else None
                self._send_json(status, {"error": "unauthorized" if status == 401 else "forbidden", "detail": err_msg}, hdrs)
                return

            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self._send_json(
                    400,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                )
                return

            try:
                code, resp = app.handle_mcp_rpc(profile, upstream_tok, payload)
            except UpstreamError as exc:
                if exc.status in (401, 403):
                    hdrs = {"WWW-Authenticate": self._www_authenticate(profile)} if exc.status == 401 else None
                    self._send_json(exc.status, {"error": "unauthorized" if exc.status == 401 else "forbidden"}, hdrs)
                    return
                req_id = payload.get("id") if isinstance(payload, dict) else None
                self._send_json(
                    200,
                    {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": exc.message}},
                )
                return

            if code == 202 or resp is None:
                self._send_empty(202)
            else:
                self._send_json(code, resp)

    return Handler


def main() -> None:
    config = ProxyConfig.from_env()
    app = ProxyApp(config)
    host = os.environ.get("CF_PROXY_HOST", "127.0.0.1")
    port = int(os.environ.get("CF_PROXY_PORT", "4445"))
    server = ThreadingHTTPServer((host, port), make_handler(app))
    log.info("contextforge-progressive-proxy listening on %s:%d (public=%s)", host, port, config.public_url)
    server.serve_forever()


if __name__ == "__main__":
    main()
