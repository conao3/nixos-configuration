#!/usr/bin/env python3
"""Show the configured, requested, and applied model, effort, and speed of an agent session.

Read-only. Never prints tokens, headers, environment values, or payload dumps.

Layers:
  config    the provider's config files (Codex config.toml layers, Claude settings.json)
  requested what T3 Code asked for in the thread's latest run (statev2.sqlite)
  applied   what the provider recorded for the turn (Codex rollout turn_context and
            thread_settings_applied, Claude transcript model and usage.speed).
            Missing evidence is shown as 未確認.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

UNKNOWN = "未確認"
UNSET = "未設定"
HOME = Path(os.path.expanduser("~"))
TOKEN_DIRS = ("contextforge", *filter(None, os.environ.get("AGENT_EFFECTIVE_TOKEN_DIRS", "").split(":")))


def tilde(path) -> str:
    s = str(path)
    h = str(HOME)
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def describe_path(path: Path) -> str:
    real = path.resolve()
    if real != path.absolute():
        return f"{tilde(path)} -> {tilde(real)}"
    return tilde(path)


def safe_url(url: str) -> str:
    """Drop userinfo, query, and fragment."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return UNKNOWN
    if not parts.scheme:
        return UNKNOWN
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{parts.path}"


def load_toml(path: Path):
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# --- MCP scope ---------------------------------------------------------------


def known_tokens(home: Path | None = None) -> dict[str, str]:
    """Map token value -> '<service>:<scope>' from ~/.config/<service>/<scope>-token."""
    home = home or HOME
    out = {}
    for service in TOKEN_DIRS:
        for f in sorted((home / ".config" / service).glob("*-token")):
            try:
                value = "".join(f.read_text().split())
            except OSError:
                continue
            if value:
                out[value] = f"{service}:{f.name[: -len('-token')]}"
    return out


def token_scope(token: str | None, tokens: dict[str, str]) -> str:
    if not token:
        return UNKNOWN
    return tokens.get(token.strip(), "一致する既知トークンなし")


def bearer(value) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.match(r"\s*Bearer\s+(\S+)", value)
    return m.group(1) if m else None


def mcp_entry(name: str, spec: dict, source: str, tokens: dict[str, str]) -> dict:
    url = spec.get("url") if isinstance(spec.get("url"), str) else None
    entry = {"name": name, "source": source, "url": safe_url(url) if url else None}
    if url:
        m = re.search(r"/p/([^/]+)/mcp", urlsplit(url).path)
        if m:
            entry["profile"] = m.group(1)
    headers = spec.get("http_headers") or spec.get("headers") or {}
    auth = None
    if isinstance(headers, dict):
        auth = next((v for k, v in headers.items() if k.lower() == "authorization"), None)
    helper = spec.get("headersHelper")
    if auth is not None:
        entry["auth"] = token_scope(bearer(auth), tokens)
    elif isinstance(helper, str):
        m = re.search(r"\.config/([\w.-]+)/([\w.-]+)-token", helper)
        entry["auth"] = f"{m.group(1)}:{m.group(2)} (headersHelper)" if m else "headersHelper (" + UNKNOWN + ")"
    elif isinstance(spec.get("bearer_token_env_var"), str):
        env = spec["bearer_token_env_var"]
        entry["auth"] = f"env {env}: " + token_scope(os.environ.get(env), tokens)
    elif spec.get("command"):
        entry["auth"] = "stdio"
    else:
        entry["auth"] = UNSET
    return entry


def add_mcp(mcp: dict[str, dict], entry: dict) -> None:
    prev = mcp.get(entry["name"])
    if prev is not None:
        entry["shadows"] = prev.get("shadows", []) + [f"{prev['auth']} [{prev['source']}]"]
    mcp[entry["name"]] = entry


# --- Codex config ------------------------------------------------------------


def codex_layers(codex_home: Path, cwd: Path | None, profile: str | None) -> list[dict]:
    """Config layers in increasing precedence: user < profile < project (outer..inner)."""
    layers = []
    user_path = codex_home / "config.toml"
    user = load_toml(user_path)
    layers.append({"kind": "user", "path": user_path, "data": user})
    trust = (user or {}).get("projects", {}) if isinstance(user, dict) else {}
    if profile:
        p = codex_home / f"{profile}.config.toml"
        layers.append({"kind": f"profile {profile}", "path": p, "data": load_toml(p)})
    if cwd is not None:
        # Codex reads .codex/config.toml from cwd up to the project root (.git marker).
        dirs = [cwd]
        for d in [cwd, *cwd.parents]:
            if (d / ".git").exists():
                dirs = [cwd, *[p for p in cwd.parents if d == p or d in p.parents]]
                break
        for d in reversed(dirs):
            p = d / ".codex" / "config.toml"
            if not p.is_file() or p.resolve() == user_path.resolve():
                continue
            level = next((trust[str(parent)].get("trust_level") for parent in (d, *d.parents) if str(parent) in trust), None)
            layers.append(
                {
                    "kind": "project",
                    "path": p,
                    "data": load_toml(p) if level == "trusted" else None,
                    "trust": level or UNSET,
                }
            )
    return layers


def pick(layers: list[dict], key: str) -> tuple[str, str]:
    value, source = None, None
    for layer in layers:
        data = layer.get("data")
        if isinstance(data, dict) and key in data:
            value, source = data[key], f"{layer['kind']}: {describe_path(layer['path'])}"
    if value is None:
        return f"{UNSET} (Codex 既定値は{UNKNOWN})", "-"
    return str(value), source


def codex_config(codex_home: Path, cwd: Path | None, profile: str | None, tokens) -> dict:
    layers = codex_layers(codex_home, cwd, profile)
    model, model_src = pick(layers, "model")
    effort, effort_src = pick(layers, "model_reasoning_effort")
    speed, speed_src = pick(layers, "service_tier")
    provider, _ = pick(layers, "model_provider")
    mcp: dict[str, dict] = {}
    for layer in layers:
        data = layer.get("data")
        if not isinstance(data, dict):
            continue
        for name, spec in (data.get("mcp_servers") or {}).items():
            if isinstance(spec, dict):
                src = f"{layer['kind']}: {tilde(layer['path'])}"
                add_mcp(mcp, mcp_entry(name, spec, src, tokens))
    trust = UNKNOWN
    user = layers[0].get("data")
    if cwd is not None and isinstance(user, dict):
        projects = user.get("projects") or {}
        match = max((p for p in projects if cwd == Path(p) or Path(p) in cwd.parents), key=len, default=None)
        trust = f"{projects[match].get('trust_level')} ({tilde(match)})" if match else UNSET
    return {
        "model": model,
        "model_source": model_src,
        "effort": effort,
        "effort_source": effort_src,
        "speed": speed,
        "speed_source": speed_src,
        "provider": provider,
        "trust": trust,
        "layers": [
            {
                "kind": layer["kind"],
                "path": describe_path(layer["path"]),
                "loaded": isinstance(layer.get("data"), dict),
                **({"trust": layer["trust"]} if "trust" in layer else {}),
            }
            for layer in layers
        ],
        "mcp": list(mcp.values()),
    }


def codex_applied(codex_home: Path, native_id: str | None) -> dict:
    if not native_id:
        return {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": "ネイティブセッション ID なし"}
    files = sorted(
        [
            *glob.glob(str(codex_home / "sessions" / "**" / f"rollout-*{native_id}.jsonl"), recursive=True),
            *glob.glob(str(codex_home / "archived_sessions" / "**" / f"rollout-*{native_id}.jsonl"), recursive=True),
        ],
        key=lambda p: (os.path.basename(p), p),
    )
    if not files:
        return {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": f"rollout なし ({native_id})"}
    last_tc = None
    last_ts = None
    with open(files[-1], encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"turn_context"' not in line and '"thread_settings_applied"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            payload = d.get("payload")
            if not isinstance(payload, dict):
                continue
            if d.get("type") == "turn_context":
                last_tc = (d.get("timestamp"), payload)
            elif (
                d.get("type") == "event_msg"
                and payload.get("type") == "thread_settings_applied"
                and isinstance(payload.get("thread_settings"), dict)
            ):
                last_ts = (d.get("timestamp"), payload["thread_settings"])
    if last_tc is None and last_ts is None:
        return {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": f"turn_context なし: {tilde(files[-1])}"}
    tc_time, tc = last_tc or (None, {})
    ts_time, ts = last_ts or (None, {})
    kind = "turn_context" if last_tc is not None else "thread_settings_applied"
    stamp = tc_time if last_tc is not None else ts_time
    return {
        "model": tc.get("model") or ts.get("model") or UNKNOWN,
        "effort": tc.get("effort") or ts.get("reasoning_effort") or UNKNOWN,
        "speed": tc.get("service_tier") or ts.get("service_tier") or UNKNOWN,
        "cwd": tc.get("cwd") or ts.get("cwd"),
        "source": f"rollout {kind} {stamp or ''}: {tilde(files[-1])}".strip(),
    }


# --- Claude config -----------------------------------------------------------


def claude_config(claude_home: Path, cwd: Path | None, tokens) -> dict:
    settings_path = claude_home / "settings.json"
    settings = load_json(settings_path) or {}
    state_path = claude_home / ".claude.json"
    state = load_json(state_path) or {}
    model = settings.get("model")
    effort = settings.get("effortLevel")
    fast_mode = settings.get("fastMode")
    if isinstance(fast_mode, bool):
        speed = "fast" if fast_mode else "standard"
        speed_source = describe_path(settings_path)
    else:
        speed = UNSET
        speed_source = "-"
    mcp: dict[str, dict] = {}
    for path, data in ((settings_path, settings), (state_path, state)):
        for name, spec in (data.get("mcpServers") or {}).items():
            if isinstance(spec, dict):
                add_mcp(mcp, mcp_entry(name, spec, f"user: {tilde(path)}", tokens))
    if cwd is not None:
        proj_path = cwd / ".mcp.json"
        proj = load_json(proj_path) or {}
        for name, spec in (proj.get("mcpServers") or {}).items():
            if isinstance(spec, dict):
                add_mcp(mcp, mcp_entry(name, spec, f"project: {tilde(proj_path)}", tokens))
        local = ((state.get("projects") or {}).get(str(cwd)) or {}).get("mcpServers") or {}
        for name, spec in local.items():
            if isinstance(spec, dict):
                add_mcp(mcp, mcp_entry(name, spec, f"local: {tilde(state_path)} projects[cwd]", tokens))
    return {
        "model": str(model) if model else UNSET,
        "model_source": describe_path(settings_path) if model else "-",
        "effort": str(effort) if effort else UNSET,
        "effort_source": describe_path(settings_path) if effort else "-",
        "speed": speed,
        "speed_source": speed_source,
        "mcp": list(mcp.values()),
    }


def claude_applied(claude_home: Path, native_id: str | None, thread_id: str) -> dict:
    out = {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": "ネイティブセッション ID なし"}
    if native_id:
        files = glob.glob(str(claude_home / "projects" / "*" / f"{native_id}.jsonl"))
        out["source"] = f"transcript なし ({native_id})"
        if files:
            model = None
            speed = None
            with open(files[0], encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"model"' not in line and '"cwd"' not in line and '"speed"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d.get("cwd"), str):
                        out["cwd"] = d["cwd"]
                    msg = d.get("message")
                    if isinstance(msg, dict):
                        if isinstance(msg.get("model"), str):
                            model = msg["model"]
                        usage = msg.get("usage")
                        if isinstance(usage, dict) and isinstance(usage.get("speed"), str):
                            speed = usage["speed"]
            if model:
                out["model"] = model
                out["source"] = f"transcript: {tilde(files[0])}"
            if speed:
                out["speed"] = speed
                out["source"] = f"transcript: {tilde(files[0])}"
    same_session = (
        os.environ.get("T3CODE_THREAD_ID") == thread_id
        and os.environ.get("CLAUDE_EFFORT")
        and Path(os.environ.get("CLAUDE_CONFIG_DIR", "/nonexistent")).resolve() == claude_home.resolve()
    )
    if same_session:
        out["effort"] = os.environ["CLAUDE_EFFORT"]
        out["effort_source"] = "CLAUDE_EFFORT (呼び出し元セッション)"
    return out


# --- T3 thread ---------------------------------------------------------------


def open_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


EFFORT_OPTION_IDS = ("reasoningEffort", "effort", "thought_level", "variant", "thinking")
SPEED_OPTION_IDS = ("serviceTier", "fastMode", "speed")


def selection_values(sel: dict | None) -> tuple[str, str, str]:
    if not isinstance(sel, dict):
        return UNKNOWN, UNKNOWN, UNKNOWN
    options = [o for o in sel.get("options") or [] if isinstance(o, dict)]
    effort = None
    speed = UNSET
    other_ids = []
    for opt in options:
        opt_id = opt.get("id")
        val = opt.get("value")
        if opt_id in EFFORT_OPTION_IDS:
            effort = str(val).lower() if isinstance(val, bool) else str(val)
        elif opt_id == "fastMode":
            speed = ("fast" if val else "standard") if isinstance(val, bool) else str(val)
        elif opt_id in SPEED_OPTION_IDS:
            speed = str(val)
        else:
            other_ids.append(str(opt_id))
    if effort is None:
        effort = f"{UNKNOWN} (options: {','.join(other_ids)})" if other_ids else UNSET
    return str(sel.get("model") or UNKNOWN), effort, speed


def t3_thread(t3_dir: Path, thread_id: str) -> dict:
    conn = open_db(t3_dir / "userdata" / "statev2.sqlite")
    try:
        run = conn.execute(
            "select ordinal, provider_instance_id, payload_json from orchestration_v2_projection_runs "
            "where thread_id = ? order by ordinal desc limit 1",
            (thread_id,),
        ).fetchone()
        if run is None:
            raise SystemExit(f"thread not found in T3 state: {thread_id}")
        payload = json.loads(run["payload_json"])
        pthread = conn.execute(
            "select payload_json from orchestration_v2_projection_provider_threads "
            "where thread_id = ? order by last_run_ordinal desc limit 1",
            (thread_id,),
        ).fetchone()
        native_id, session_id = None, None
        if pthread is not None:
            pt = json.loads(pthread["payload_json"])
            native_id = (pt.get("nativeThreadRef") or {}).get("nativeId")
            session_id = pt.get("providerSessionId")
        cwd, cwd_source = None, UNKNOWN
        trow = conn.execute(
            "select payload_json from orchestration_v2_projection_threads where thread_id = ?", (thread_id,)
        ).fetchone()
        worktree = json.loads(trow["payload_json"]).get("worktreePath") if trow is not None else None
        if isinstance(worktree, str):
            cwd, cwd_source = Path(worktree), "T3 thread worktreePath"
        elif session_id and not session_id.endswith(":shared"):
            row = conn.execute(
                "select payload_json from orchestration_v2_projection_provider_sessions where provider_session_id = ?",
                (session_id,),
            ).fetchone()
            if row is not None:
                c = json.loads(row["payload_json"]).get("cwd")
                if isinstance(c, str):
                    cwd, cwd_source = Path(c), "T3 provider session"
    finally:
        conn.close()
    model, effort, speed = selection_values(payload.get("modelSelection"))
    return {
        "thread_id": thread_id,
        "instance": run["provider_instance_id"],
        "run": run["ordinal"],
        "requested": {
            "model": model,
            "effort": effort,
            "speed": speed,
            "source": f"statev2.sqlite run #{run['ordinal']}",
        },
        "native_id": native_id,
        "cwd": cwd,
        "cwd_source": cwd_source,
    }


def t3_instance(t3_dir: Path, instance_id: str) -> tuple[str | None, Path | None]:
    settings = load_json(t3_dir / "userdata" / "settings.json") or {}
    inst = (settings.get("providerInstances") or {}).get(instance_id) or {}
    home = (inst.get("config") or {}).get("homePath")
    return inst.get("driver"), Path(home) if isinstance(home, str) else None


# --- report ------------------------------------------------------------------


def report_thread(thread_id: str, t3_dir: Path) -> dict:
    info = t3_thread(t3_dir, thread_id)
    driver, home = t3_instance(t3_dir, info["instance"])
    tokens = known_tokens()
    cwd = info["cwd"]
    rep = {
        "thread": thread_id,
        "instance": info["instance"],
        "driver": driver or UNKNOWN,
        "home": tilde(home) if home else UNKNOWN,
        "cwd": str(cwd) if cwd else UNKNOWN,
        "cwd_source": info["cwd_source"],
        "requested": info["requested"],
    }
    def use_applied_cwd(applied: dict) -> Path | None:
        if isinstance(applied.get("cwd"), str):
            rep["cwd"], rep["cwd_source"] = applied["cwd"], "applied (provider record)"
            return Path(applied["cwd"])
        return cwd

    if driver == "codex":
        h = home or HOME / ".codex"
        rep["profile"] = f"{UNSET} (T3 は -p を渡さない)"
        rep["applied"] = codex_applied(h, info["native_id"])
        rep["config"] = codex_config(h, use_applied_cwd(rep["applied"]), None, tokens)
    elif driver == "claudeAgent" and home:
        rep["profile"] = "-"
        rep["applied"] = claude_applied(home, info["native_id"], thread_id)
        rep["config"] = claude_config(home, use_applied_cwd(rep["applied"]), tokens)
    else:
        rep["profile"] = UNKNOWN
        rep["config"] = {
            "model": UNKNOWN,
            "effort": UNKNOWN,
            "speed": UNKNOWN,
            "model_source": "未対応のドライバー",
            "effort_source": "-",
            "speed_source": "-",
            "mcp": [],
        }
        rep["applied"] = {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": "未対応のドライバー"}
    rep["mcp_note"] = "T3 Code が注入する t3-code MCP は設定ファイルに現れない"
    return rep


def report_codex(codex_home: Path, cwd: Path, profile: str | None, session: str | None) -> dict:
    return {
        "home": tilde(codex_home),
        "cwd": str(cwd),
        "cwd_source": "--cwd",
        "profile": profile or UNSET,
        "config": codex_config(codex_home, cwd, profile, known_tokens()),
        "applied": codex_applied(codex_home, session)
        if session
        else {"model": UNKNOWN, "effort": UNKNOWN, "speed": UNKNOWN, "source": "--session 未指定"},
    }


def render(rep: dict) -> str:
    lines = []
    if "thread" in rep:
        lines.append(f"thread    {rep['thread']}")
        lines.append(f"instance  {rep['instance']} (driver {rep['driver']})")
    lines.append(f"home      {rep['home']}")
    lines.append(f"cwd       {rep['cwd']}  [{rep['cwd_source']}]")
    lines.append(f"profile   {rep['profile']}")
    cfg = rep["config"]
    if "trust" in cfg:
        lines.append(f"trust     {cfg['trust']}")
    lines.append("")
    rows = [("layer", "model", "effort", "speed", "source")]
    src_pairs = [
        ("model", cfg["model_source"]),
        ("effort", cfg["effort_source"]),
        ("speed", cfg.get("speed_source", "-")),
    ]
    non_empty_srcs = list(dict.fromkeys(s for _, s in src_pairs if s != "-"))
    if len({s for _, s in src_pairs}) == 1:
        cfg_src = cfg["model_source"]
    elif len(non_empty_srcs) == 1:
        cfg_src = non_empty_srcs[0]
    else:
        cfg_src = " / ".join(f"{k}: {s}" for k, s in src_pairs if s != "-")
    rows.append(("config", cfg["model"], cfg["effort"], cfg.get("speed", UNKNOWN), cfg_src))
    if "requested" in rep:
        r = rep["requested"]
        rows.append(("requested", r["model"], r["effort"], r.get("speed", UNKNOWN), r["source"]))
    a = rep["applied"]
    src = a["source"] + (f" / effort: {a['effort_source']}" if a.get("effort_source") else "")
    rows.append(("applied", a["model"], a["effort"], a.get("speed", UNKNOWN), src))
    w = [max(len(str(r[i])) for r in rows) for i in range(4)]
    for r in rows:
        lines.append(f"{r[0]:<{w[0]}}  {r[1]:<{w[1]}}  {r[2]:<{w[2]}}  {r[3]:<{w[3]}}  {r[4]}")
    if cfg.get("layers"):
        lines.append("")
        lines.append("config layers (低 → 高、user < profile < trusted project):")
        for layer in cfg["layers"]:
            extra = f" trust={layer['trust']}" if "trust" in layer else ""
            state = "loaded" if layer["loaded"] else "not loaded"
            lines.append(f"  {layer['kind']:<10} {state:<10}{extra}  {layer['path']}")
    lines.append("")
    lines.append("MCP:")
    if not cfg["mcp"]:
        lines.append(f"  {UNKNOWN}")
    for m in cfg["mcp"]:
        prof = f" profile={m['profile']}" if m.get("profile") else ""
        lines.append(f"  {m['name']:<14} auth={m['auth']}{prof}  {m['url'] or ''}  [{m['source']}]")
        for shadow in m.get("shadows", []):
            lines.append(f"  {'':<14} (上書き: auth={shadow})")
    if rep.get("mcp_note"):
        lines.append(f"  ({rep['mcp_note']})")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agent-effective", description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--t3-dir", default=str(HOME / ".t3"))
    sub = parser.add_subparsers(dest="command")
    th = sub.add_parser("thread", help="a T3 Code thread (default: $T3CODE_THREAD_ID)")
    th.add_argument("thread_id", nargs="?")
    cx = sub.add_parser("codex", help="Codex CLI config for a CODEX_HOME / cwd / profile")
    cx.add_argument("--home", default=os.environ.get("CODEX_HOME", str(HOME / ".codex")))
    cx.add_argument("--cwd", default=os.getcwd())
    cx.add_argument("-p", "--profile")
    cx.add_argument("--session", help="Codex native session id to read the applied turn_context")
    args = parser.parse_args(argv)

    if args.command == "codex":
        rep = report_codex(Path(args.home).expanduser(), Path(args.cwd).expanduser().absolute(), args.profile, args.session)
    else:
        thread_id = getattr(args, "thread_id", None) or os.environ.get("T3CODE_THREAD_ID")
        if not thread_id:
            parser.error("thread id required (or run inside a T3 Code session)")
        rep = report_thread(thread_id, Path(args.t3_dir).expanduser())
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
