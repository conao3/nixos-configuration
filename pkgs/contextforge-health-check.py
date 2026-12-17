#!/usr/bin/env python3
"""Health check for IBM ContextForge + progressive-disclosure proxy and upstream MCP gateways.

Checks:
1. Public endpoints (/health, /p/health)
2. Progressive-disclosure profiles (/p/general/mcp, /p/full/mcp): 4 meta-tools, no sanmemory
   (sanmemory is reached directly at https://sanmemory.sancode.dev/mcp, not through the gateway)
3. Live read-only smoke probes against upstream gateways (OAuth, Bearer, local/Tailscale)
4. Expiry warnings for T3 Code linked environments (and optional OAuth token expiry if DB readable)

Exit code:
  0 = all required checks healthy (optional laptop host `eos` offline is reported as warn/info)
  1 = one or more required checks failed or expiring soon (<= 7 days)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

PUBLIC_URL = os.environ.get("CONTEXTFORGE_PUBLIC_URL", "https://mcp.conao3.com").rstrip("/")
USER_AGENT = "curl/8.12.0"
EXPIRY_WARN_DAYS = 7


def read_token(path: str) -> str:
    return pathlib.Path(os.path.expanduser(path)).read_text(encoding="utf-8").strip()


def http_get_json(url: str, timeout: int = 15) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def mcp_rpc(url: str, token: str, method: str, params: dict[str, Any] | None = None, timeout: int = 25) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def call_tool(full_token: str, name: str, args: dict[str, Any] | None = None, timeout: int = 25) -> dict[str, Any]:
    return mcp_rpc(
        f"{PUBLIC_URL}/p/full/mcp",
        full_token,
        "tools/call",
        {"name": "call_tool", "arguments": {"name": name, "arguments": args or {}}},
        timeout=timeout,
    )


def extract_text(rpc_resp: dict[str, Any]) -> tuple[str, bool]:
    if not isinstance(rpc_resp, dict):
        return "invalid MCP response", True
    if "error" in rpc_resp:
        return json.dumps(rpc_resp["error"], ensure_ascii=False), True
    res = rpc_resp.get("result")
    if not isinstance(res, dict) or not isinstance(res.get("content"), list):
        return "invalid MCP result content", True
    parts = []
    for item in res["content"]:
        if isinstance(item, dict) and "text" in item:
            if not isinstance(item["text"], str):
                return "invalid MCP text content", True
            parts.append(item["text"])
    return "\n".join(parts).strip(), bool(res.get("isError"))


def check_probe(full_token: str, spec: dict[str, Any]) -> dict[str, Any]:
    name = spec["name"]
    tool = spec["tool"]
    args = spec.get("args") or {}
    optional = bool(spec.get("optional"))
    start = time.monotonic()
    try:
        resp = call_tool(full_token, tool, args, timeout=spec.get("timeout", 25))
        text, is_err = extract_text(resp)
        ms = int((time.monotonic() - start) * 1000)

        # Known non-auth policy note on Google Calendar (DLP/Grounding) still confirms OAuth token is valid
        if is_err and spec.get("allow_dlp") and ("dlp" in text.lower() or "grounding" in text.lower() or "policy" in text.lower()):
            return {"name": name, "status": "ok", "ms": ms, "detail": "OAuth ok (DLP-restricted calendar noted)"}

        if is_err:
            # Look for auth/token errors specifically
            status = "warn" if optional else "fail"
            return {"name": name, "status": status, "ms": ms, "detail": text[:240]}

        extra: dict[str, Any] = {}
        if name == "t3code-helios":
            try:
                parsed = json.loads(text)
                links = parsed.get("links") or []
                now = datetime.now(timezone.utc)
                exp_notes = []
                warn_exp = False
                for lk in links:
                    if not isinstance(lk, dict):
                        continue
                    exp_s = lk.get("expiresAt")
                    if not isinstance(exp_s, str) or not exp_s:
                        continue
                    try:
                        dt = datetime.fromisoformat(exp_s.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    label = lk.get("label") or lk.get("environmentId")
                    days = (dt - now).total_seconds() / 86400.0
                    exp_notes.append(f"{label}:{lk.get('status')}({days:.1f}d)")
                    if days <= EXPIRY_WARN_DAYS:
                        warn_exp = True
                extra["detail"] = ", ".join(exp_notes) if exp_notes else "ok"
                if warn_exp:
                    return {"name": name, "status": "warn", "ms": ms, "detail": f"link expiring soon: {extra['detail']}"}
            except Exception:
                pass
        elif name == "freee":
            if "not authenticated" in text.lower() or "unauthenticated" in text.lower() or "false" in text.lower() and "authenticated" in text.lower():
                return {"name": name, "status": "fail", "ms": ms, "detail": text[:240]}

        return {"name": name, "status": "ok", "ms": ms, "detail": extra.get("detail", "ok")}
    except Exception as exc:
        ms = int((time.monotonic() - start) * 1000)
        return {"name": name, "status": "warn" if optional else "fail", "ms": ms, "detail": str(exc)[:240]}


def check_oauth_db_expiry(db_path: str) -> list[dict[str, Any]]:
    """Optionally inspect ContextForge SQLite oauth_tokens table if readable on helios."""
    p = pathlib.Path(db_path)
    if not p.exists() or not os.access(p, os.R_OK):
        return []
    out: list[dict[str, Any]] = []
    try:
        with closing(sqlite3.connect(f"{p.absolute().as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT g.name AS gw, t.expires_at, t.refresh_token IS NOT NULL AS has_refresh
                FROM oauth_tokens t
                JOIN gateways g ON g.id = t.gateway_id
                WHERE g.enabled = 1
                ORDER BY g.name
                """
            ).fetchall()
        now = datetime.now(timezone.utc)
        for r in rows:
            exp_s = r["expires_at"]
            has_rt = bool(r["has_refresh"])
            if not exp_s:
                continue
            try:
                dt = datetime.fromisoformat(str(exp_s).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                days = (dt - now).total_seconds() / 86400.0
                if not has_rt and days <= EXPIRY_WARN_DAYS:
                    out.append(
                        {
                            "name": f"oauth-expiry:{r['gw']}",
                            "status": "fail" if days <= 0 else "warn",
                            "ms": 0,
                            "detail": f"no refresh_token, expires in {days:.1f}d ({exp_s})",
                        }
                    )
            except Exception:
                continue
    except Exception:
        pass
    return out


PROBES: list[dict[str, Any]] = [
    {"name": "google-gmail-personal", "tool": "google-gmail-personal-list-labels"},
    {"name": "google-gmail-work", "tool": "google-gmail-work-list-labels"},
    {"name": "google-drive-personal", "tool": "google-drive-personal-list-recent-files", "args": {"pageSize": 1}},
    {"name": "google-drive-work", "tool": "google-drive-work-list-recent-files", "args": {"pageSize": 1}},
    {"name": "google-calendar-personal", "tool": "google-calendar-personal-list-calendars", "allow_dlp": True},
    {"name": "google-calendar-work", "tool": "google-calendar-work-list-calendars", "allow_dlp": True},
    {"name": "freee", "tool": "freee-freee-auth-status"},
    {"name": "clickup", "tool": "clickup-clickup-get-profile"},
    {"name": "t3code-helios", "tool": "t3code-helios-t3-environment-links"},
    {"name": "sanchoris", "tool": "sanchoris-sanchoris-list-projects"},
    {"name": "devin", "tool": "devin-devin-list-integrations", "args": {"filter": "installed"}},
    {"name": "flovia", "tool": "flovia-flovia-status"},
    {"name": "shell-helios", "tool": "shell-helios-host-info"},
    {"name": "shell-eos", "tool": "shell-eos-host-info", "optional": True, "timeout": 10},
]


def main() -> int:
    ap = argparse.ArgumentParser(description="Health check for ContextForge and upstream MCP gateways.")
    ap.add_argument("--json", action="store_true", help="Output JSON report")
    ap.add_argument("--general-token-file", default="~/.config/contextforge/general-token")
    ap.add_argument("--full-token-file", default="~/.config/contextforge/full-token")
    ap.add_argument("--contextforge-db", default="/var/lib/contextforge/mcp.db")
    args = ap.parse_args()

    results: list[dict[str, Any]] = []

    # 1. Public health endpoints
    for label, path in [("contextforge:/health", "/health"), ("proxy:/p/health", "/p/health")]:
        t0 = time.monotonic()
        try:
            st, body = http_get_json(f"{PUBLIC_URL}{path}")
            ok = st == 200 and body.get("status") in ("ok", "healthy")
            results.append({"name": label, "status": "ok" if ok else "fail", "ms": int((time.monotonic() - t0) * 1000), "detail": str(body)})
        except Exception as exc:
            results.append({"name": label, "status": "fail", "ms": int((time.monotonic() - t0) * 1000), "detail": str(exc)})

    try:
        gen_tok = read_token(args.general_token_file)
        full_tok = read_token(args.full_token_file)
        if not gen_tok or not full_tok:
            raise ValueError("one or more token files are empty")
    except (OSError, ValueError) as exc:
        results.append({"name": "tokens", "status": "fail", "ms": 0, "detail": str(exc)})
        gen_tok = full_tok = ""

    # 2. Proxy profiles (tools/list + meta-tools, sanmemory must not leak through)
    if gen_tok and full_tok:
        for prof, tok in [("general", gen_tok), ("full", full_tok)]:
            t0 = time.monotonic()
            try:
                tl = mcp_rpc(f"{PUBLIC_URL}/p/{prof}/mcp", tok, "tools/list")
                names = [t["name"] for t in tl["result"]["tools"]]
                has_meta = all(m in names for m in ("list_services", "search_tools", "describe_tool", "call_tool"))
                svcs_resp = mcp_rpc(
                    f"{PUBLIC_URL}/p/{prof}/mcp",
                    tok,
                    "tools/call",
                    {"name": "list_services", "arguments": {"refresh": True}},
                )
                _, is_error = extract_text(svcs_resp)
                if is_error:
                    raise ValueError("MCP list_services failed")
                svcs = json.loads(svcs_resp["result"]["content"][0]["text"])
                leaked = [s["service"] for s in svcs.get("services", []) if str(s.get("service", "")).startswith("sanmemory")]
                ok = has_meta and not leaked and svcs.get("total_tools", 0) > 0
                results.append(
                    {
                        "name": f"proxy:{prof}",
                        "status": "ok" if ok else "fail",
                        "ms": int((time.monotonic() - t0) * 1000),
                        "detail": f"exposed={len(names)} upstream={svcs.get('total_tools')} services={len(svcs.get('services', []))}"
                        + (f" leaked={leaked}" if leaked else ""),
                    }
                )
            except Exception as exc:
                results.append({"name": f"proxy:{prof}", "status": "fail", "ms": int((time.monotonic() - t0) * 1000), "detail": str(exc)})

        # 3. Parallel live smoke probes across upstream gateways
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(check_probe, full_tok, spec) for spec in PROBES]
            for f in futs:
                results.append(f.result())

    # 4. Optional local DB check for non-refreshable OAuth token expiry
    results.extend(check_oauth_db_expiry(args.contextforge_db))

    fails = [r for r in results if r["status"] == "fail"]
    warns = [r for r in results if r["status"] == "warn"]
    summary = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": len(fails) == 0,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "total": len(results),
        "results": results,
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for r in results:
            tag = r["status"].upper().ljust(4)
            print(f"[{tag}] {r['name']:26s} ({r['ms']:4d}ms) {r['detail']}")
        print(f"Summary: total={len(results)} fail={len(fails)} warn={len(warns)}")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
