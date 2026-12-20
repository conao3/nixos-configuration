#!/usr/bin/env nix
#! nix shell nixpkgs#python3 --command python3
"""Pick the launch target of a capability class from pkgs/pick-model/model-routes.toml.

    pick-model.py list
    pick-model.py pick sonnet [--capabilities caps.json] [--skip ROUTE_ID ...]
    pick-model.py resolve [CLASS] [--effort medium] [--t3-dir DIR] [--skip ROUTE_ID ...] [--all]
    pick-model.py prefer TARGET [--class CLASS|all] [--effort medium] [--t3-dir DIR] [--no-sync]
    pick-model.py prompt [--class opus] [--effort medium] [--t3-dir DIR]
    pick-model.py board opus --harness t3 [--effort medium]
    pick-model.py board opus --harness bb --bb /path/to/bb [--effort medium]
    pick-model.py board opus --harness claudecodeweb
    pick-model.py mark opus-codex limited --until 2026-11-19T21:02:00Z --note '...'
    pick-model.py mark opus-codex available [--no-sync]

`pick` prints JSON for the first usable route of the class: status "available",
or a status whose `until` has passed. A route with `launch = "agent"` gives the
series name for Claude Code's Agent `model`. A route with `launch = "delegate"`
gives `target` for T3 Code's delegate_task; its `series` is resolved to the
highest version among the provider's models in the orchestrator_capabilities
JSON passed with --capabilities (`search` the series name when calling it).
A delegate route with `fixed_effort` pins its reasoning level even when
--effort is supplied. Other routes keep the requested level.
A route with `launch = "dots"` gives the model and reasoning_effort for a Dots subagent.
A route with `launch = "cli"` gives `command`, the argv of the headless CLI named
by `provider` with its `model`; append the instruction as the last argument.
A route with `launch = "api"` gives `endpoint`, `key_file` and `model` for an
HTTP API named by `provider`; send the request with the key file's value as the
Bearer token.
`board` prints {"route", "provider", "model"} for a Vercel Board worker thread of
the harness in table order: `provider` is the T3 Code provider instance (`provider`) or the bb
provider (`bb_provider`), and a series is resolved without the orchestrator.
T3 Code passes a Claude series name through as the model, and a Codex series
is resolved from the instance's models_cache.json. bb resolves from `bb provider
models`, and adds `effort` (default medium) when the model lists that level.
Claude Code web (`claudecodeweb`) takes only the Claude routes, with `provider`
`claude` and the series name as the alias for `claude --model`.
`resolve` deterministically picks the highest-priority usable T3 Code delegate
target for a capability class (strictly following model-routes.toml order,
without round-robin state) and resolves its model and reasoning option from
local T3 Code caches (`~/.t3/caches/` and `~/.t3/userdata/settings.json`).
`prefer` reorders routes in model-routes.toml to put matching provider/route
targets first (by default across `fable`, `opus`, and `sonnet`, keeping `haiku`
intact unless `--class all` or `--class haiku` is passed) and prints the
resulting `resolve` JSON with `updatedClasses`.
`prompt` renders a concise instruction snippet for T3 Code's dynamic system
prompt based on `resolve`.
`mark` rewrites the status of one route in place.
`prefer` and `mark` commit changes to the route table in its Git worktree and
sync with ghq-sync. Pass `--no-sync` to keep the commit local.
"""
import argparse
import datetime
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True

ROUTES = pathlib.Path(__file__).resolve().parent / "model-routes.toml"
LAST = pathlib.Path(os.environ.get("XDG_STATE_HOME") or pathlib.Path.home() / ".local/state") / "pick-model/last.json"
STATUSES = ("available", "limited", "no-balance")
CLI_COMMANDS = {
    "opencode": lambda model: ["opencode", "run", "--auto", "--archived", "-m", model],
    "devin": lambda model: ["devin", "-p", "--yolo", "--model", model, "--"],
}
API_ENDPOINTS = {
    "opencode-systemone": {
        "endpoint": "https://opencode.ai/inference/systemone/v1/systemone",
        "key_file": "~/.config/opencode-zen/agent001-jev.key",
    },
}
FIELDS = ("id", "class", "provider", "bb_provider", "launch", "series", "model", "fixed_effort", "status", "until", "note")
HEADER = (
    "# 能力クラスごとのモデルの経路。同じ class の中では上の行から使う。\n"
    "# 説明は [REDACTED-APP] の personal/notes/model-selection.md、読み書きは pkgs/pick-model/pick-model.py。\n"
)

spec = importlib.util.spec_from_file_location("latest_model", pathlib.Path(__file__).resolve().parent / "latest-model.py")
latest_model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(latest_model)


def load():
    return tomllib.loads(ROUTES.read_text())["route"]


def save(routes):
    blocks = []
    for route in routes:
        lines = ["[[route]]"]
        for key in FIELDS:
            if key in route:
                lines.append(f"{key} = {json.dumps(route[key], ensure_ascii=False)}")
        blocks.append("\n".join(lines))
    content = HEADER + "\n" + "\n\n".join(blocks) + "\n"
    ROUTES.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=ROUTES.parent, prefix=".model-routes.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(content)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, ROUTES)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def sync_repo(command, host):
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as error:
        print(f"warning: ghq-sync on {host}: {error}", file=sys.stderr)
        return
    if result.returncode:
        lines = result.stdout.strip().splitlines()
        detail = lines[-1] if lines else f"exit {result.returncode}"
        print(f"warning: ghq-sync on {host}: {detail}", file=sys.stderr)
    elif result.stdout:
        print(result.stdout, file=sys.stderr, end="")


def commit_routes(message, *, no_sync):
    worktree = subprocess.run(
        ["git", "-C", str(ROUTES.parent), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if worktree.returncode:
        return
    repo = pathlib.Path(worktree.stdout.rstrip("\n"))
    route_path = str(ROUTES.relative_to(repo))
    git = ["git", "-C", str(repo)]
    status = subprocess.run(git + ["status", "--porcelain", "--", route_path], check=True, capture_output=True, text=True)
    if status.stdout:
        result = subprocess.run(
            git + ["commit", "--only", "-m", message, "--", route_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if result.stdout:
            print(result.stdout, file=sys.stderr, end="")
        if result.returncode:
            sys.exit(result.returncode)

    if no_sync:
        return
    if ghq_sync := shutil.which("ghq-sync"):
        sync_repo([ghq_sync, f"--repo={repo}"], "local host")
    peers = {"conao-nixos-eos": "conao-nixos-helios", "conao-nixos-helios": "conao-nixos-eos"}
    if peer := peers.get(socket.gethostname()):
        sync_repo(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", peer,
                "ghq-sync", '--repo="$HOME/ghq/github.com/conao3/nixos-configuration"',
            ],
            peer,
        )


def group(route):
    return f"{route['class']}:{route.get('series') or route['model']}"


def ordered(routes):
    last = json.loads(LAST.read_text()) if LAST.exists() else {}
    members = {}
    for route in routes:
        members.setdefault(group(route), []).append(route)
    result = []
    for key, rs in members.items():
        ids = [r["id"] for r in rs]
        start = ids.index(last[key]) + 1 if last.get(key) in ids else 0
        result += rs[start:] + rs[:start]
    return result


def remember(route):
    last = json.loads(LAST.read_text()) if LAST.exists() else {}
    last[group(route)] = route["id"]
    LAST.parent.mkdir(parents=True, exist_ok=True)
    LAST.write_text(json.dumps(last, indent=2) + "\n")


def usable(route, now):
    if route["status"] == "available":
        return True
    until = route.get("until", "")
    if not until:
        return False
    dt = datetime.datetime.fromisoformat(until)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt <= now


def resolve(route, capabilities):
    if "model" in route:
        return route["model"]
    if capabilities is None:
        sys.exit(f"route {route['id']} needs --capabilities to resolve series {route['series']!r}")
    provider = next(
        (p for p in capabilities.get("providers", []) if p.get("providerInstanceId") == route["provider"]),
        None,
    )
    if provider is None or not provider.get("canRunChildTask"):
        return None
    ids = [m["id"] for m in provider.get("models", [])]
    versions = {i: v for i in ids if (v := latest_model.version(i, route["series"]))}
    return max(versions, key=versions.get) if versions else None


def latest(ids, series):
    versions = {i: v for i in ids if (v := latest_model.version(i, series))}
    return max(versions, key=lambda i: (versions[i], -len(i), i)) if versions else None


T3_EFFORT = {
    "antigravity": ("thought_level", ["low", "medium", "high", "xhigh"]),
    "claude": ("effort", ["low", "medium", "high", "xhigh", "max"]),
    "codex": ("reasoningEffort", None),
    "opencode": ("variant", ["low", "medium", "high"]),
}
REASONING_DESCRIPTOR_IDS = ("reasoningEffort", "effort", "thought_level", "variant")


def _load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _select_t3_reasoning_option(entry, effort):
    descriptors = entry.get("capabilities", {}).get("optionDescriptors", [])
    for descriptor in descriptors:
        if descriptor.get("type") != "select":
            continue
        if descriptor.get("role") != "reasoning" and descriptor.get("id") not in REASONING_DESCRIPTOR_IDS:
            continue
        option_ids = [o["id"] for o in descriptor.get("options", []) if isinstance(o, dict) and "id" in o]
        if effort and effort in option_ids:
            return {descriptor["id"]: effort}
        default_id = next(
            (o["id"] for o in descriptor.get("options", []) if isinstance(o, dict) and o.get("isDefault") and "id" in o),
            None,
        )
        if default_id:
            return {descriptor["id"]: default_id}
        return None
    return None


def _resolve_route_from_cache(route, cache, effort):
    if cache.get("enabled") is False:
        return None, None, "disabled in T3 cache"
    if cache.get("status") != "ready":
        return None, None, f"provider status={cache.get('status')}"
    models = cache.get("models", [])
    if "model" in route:
        entry = next((m for m in models if m.get("slug") == route["model"]), None)
    else:
        slugs = [m["slug"] for m in models if isinstance(m.get("slug"), str)]
        best_slug = latest(slugs, route["series"])
        entry = next((m for m in models if m.get("slug") == best_slug), None) if best_slug else None
    if entry is None:
        wanted = route.get("model") or route.get("series")
        return None, None, f"no matching model for {wanted} in T3 cache"
    return entry["slug"], _select_t3_reasoning_option(entry, effort), None


def resolve_t3_routes(cls, effort="medium", t3_dir=None, skip=(), now=None, home_dir=None):
    t3_path = pathlib.Path(t3_dir) if t3_dir is not None else pathlib.Path.home() / ".t3"
    home_path = pathlib.Path(home_dir) if home_dir is not None else pathlib.Path.home()
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    skip_set = set(skip)
    settings = _load_json(t3_path / "userdata/settings.json")
    provider_instances = settings.get("providerInstances") if isinstance(settings, dict) else None

    usable_entries = []
    evaluated = []
    for route in load():
        if route["class"] != cls:
            continue
        provider = route["provider"]
        record = {"route": route["id"], "provider": provider, "launch": route["launch"]}
        if route["launch"] in ("cli", "api", "dots"):
            evaluated.append({**record, "usable": False, "reason": "not a T3 Code delegate route"})
            continue
        if route["id"] in skip_set:
            evaluated.append({**record, "usable": False, "reason": "skipped"})
            continue
        if not usable(route, current_time):
            until = f" until {route['until']}" if route.get("until") else ""
            evaluated.append({**record, "usable": False, "reason": f"status={route['status']}{until}"})
            continue
        if isinstance(provider_instances, dict) and provider_instances.get(provider, {}).get("enabled") is False:
            evaluated.append({**record, "usable": False, "reason": "disabled in T3 settings"})
            continue

        route_effort = route.get("fixed_effort", effort)
        resolved_model = None
        options = None
        fail_reason = None
        cache_path = t3_path / "caches" / f"{provider}.json"
        if cache_path.exists():
            cache = _load_json(cache_path)
            if not isinstance(cache, dict):
                fail_reason = "invalid T3 cache"
            else:
                resolved_model, options, fail_reason = _resolve_route_from_cache(route, cache, route_effort)
        else:
            driver, _, name = provider.partition("_")
            if driver == "codex":
                codex_cache = _load_json(home_path / f".agents/.codex.{name}/models_cache.json")
                if not isinstance(codex_cache, dict):
                    fail_reason = "T3 cache not found"
                else:
                    efforts_by_slug = {
                        m["slug"]: [e["effort"] for e in m.get("supported_reasoning_levels", []) if isinstance(e, dict) and "effort" in e]
                        for m in codex_cache.get("models", [])
                        if isinstance(m, dict) and isinstance(m.get("slug"), str)
                    }
                    if "model" in route:
                        resolved_model = route["model"] if route["model"] in efforts_by_slug else None
                    else:
                        resolved_model = latest(list(efforts_by_slug), route["series"])
                    if resolved_model is None:
                        wanted = route.get("model") or route.get("series")
                        fail_reason = f"no matching model for {wanted} in codex models_cache"
                    elif route_effort and route_effort in efforts_by_slug.get(resolved_model, []):
                        options = {"reasoningEffort": route_effort}
            elif driver == "claude":
                resolved_model = route.get("model") or route.get("series")
                if route_effort and route_effort in T3_EFFORT["claude"][1]:
                    options = {"effort": route_effort}
            elif "model" in route:
                resolved_model = route["model"]
                if driver in T3_EFFORT and T3_EFFORT[driver][1] and route_effort in T3_EFFORT[driver][1]:
                    options = {T3_EFFORT[driver][0]: route_effort}
            else:
                fail_reason = "T3 cache not found"

        if resolved_model and "fixed_effort" in route and route_effort not in (options or {}).values():
            fail_reason = f"{resolved_model} does not support fixed effort {route_effort!r}"
        if fail_reason or not resolved_model:
            evaluated.append({**record, "usable": False, "reason": fail_reason or "unresolved model"})
            continue

        target = {"providerInstanceId": provider, "model": resolved_model}
        if options:
            target["options"] = options
        evaluated.append({**record, "usable": True, "reason": "ready", "target": target})
        usable_entries.append({"route": route["id"], "target": target})

    return usable_entries, evaluated


def build_resolve_payload(cls, effort="medium", t3_dir=None, skip=(), include_all=False):
    usable_entries, evaluated = resolve_t3_routes(cls, effort=effort, t3_dir=t3_dir, skip=skip)
    if not usable_entries:
        payload = {"class": cls, "route": None, "target": None, "fallbacks": []}
        if include_all:
            payload["evaluated"] = evaluated
        return payload, False
    primary = usable_entries[0]
    payload = {
        "class": cls,
        "route": primary["route"],
        "target": primary["target"],
        "fallbacks": usable_entries[1:],
    }
    if include_all:
        payload["evaluated"] = evaluated
    return payload, True


def matches_target(route, target):
    provider = route["provider"]
    route_id = route["id"]
    provider_short = provider.split("_", 1)[0]
    id_suffix = route_id.split("-", 1)[-1]
    return target in (route_id, provider, provider_short, id_suffix)


def board_t3(route):
    driver, _, name = route["provider"].partition("_")
    if driver == "codex":
        cache = pathlib.Path.home() / f".agents/.codex.{name}/models_cache.json"
        models = {m["slug"]: [e["effort"] for e in m.get("supported_reasoning_levels", [])] for m in json.loads(cache.read_text())["models"]}
        model = route.get("model") or latest(list(models), route["series"])
        return model, models.get(model, [])
    model = route.get("model") or (route["series"] if route["launch"] == "agent" else None)
    return model, T3_EFFORT[driver][1] if driver in T3_EFFORT else []


def board_bb(route, bb):
    out = subprocess.run([bb, "provider", "models", route["bb_provider"], "--json"], capture_output=True, text=True, check=True).stdout
    efforts = {m["id"]: [e["reasoningEffort"] for e in m.get("supportedReasoningEfforts", [])] for m in json.loads(out)}
    model = route["model"] if "model" in route else latest(list(efforts), route["series"])
    if model not in efforts:
        return None, []
    return model, efforts[model]


def cmd_board(args):
    if args.harness == "bb" and not args.bb:
        sys.exit("--harness bb needs --bb")
    now = datetime.datetime.now(datetime.timezone.utc)
    routes = [r for r in load() if r["class"] == args.cls]
    if not routes:
        sys.exit(f"no route of the class {args.cls!r}")
    for route in routes:
        if route["launch"] in ("cli", "api", "dots") or not usable(route, now) or route["provider"] in args.skip_provider:
            continue
        if args.harness == "claudecodeweb":
            if route["provider"].startswith("claude_"):
                remember(route)
                print(json.dumps({"route": route["id"], "provider": "claude", "model": route.get("model", route["series"])}))
                return
            continue
        if args.harness == "t3":
            model, efforts = board_t3(route)
            if not model:
                continue
            result = {"route": route["id"], "provider": route["provider"], "model": model}
            option = T3_EFFORT.get(route["provider"].partition("_")[0], (None,))[0]
        else:
            if "bb_provider" not in route:
                continue
            model, efforts = board_bb(route, args.bb)
            if not model:
                continue
            result = {"route": route["id"], "provider": route["bb_provider"], "model": model}
            option = None
        effort = route.get("fixed_effort", args.effort or "medium")
        if effort in efforts:
            result["effort"] = effort
            if option:
                result["option"] = f"{option}={effort}"
        elif args.effort or "fixed_effort" in route:
            sys.exit(f"{model} has no reasoning level {effort!r} (it lists {', '.join(efforts) or 'none'})")
        remember(route)
        print(json.dumps(result))
        return
    sys.exit(f"no usable route of the class {args.cls!r} for {args.harness}")


def cmd_list(_args):
    for route in load():
        name = route.get("model") or route.get("series")
        if "fixed_effort" in route:
            name += f" ({route['fixed_effort']})"
        until = f" until {route['until']}" if route.get("until") else ""
        print(f"{route['class']:7} {route['id']:24} {route['provider']:18} {name:32} {route['status']}{until}")


def cmd_pick(args):
    capabilities = json.loads(pathlib.Path(args.capabilities).read_text()) if args.capabilities else None
    now = datetime.datetime.now(datetime.timezone.utc)
    routes = ordered([r for r in load() if r["class"] == args.cls])
    if not routes:
        sys.exit(f"no route of the class {args.cls!r}")
    for route in routes:
        if route["id"] in args.skip or not usable(route, now):
            continue
        if route["launch"] == "agent":
            remember(route)
            print(json.dumps({"route": route["id"], "launch": "agent", "model": route["series"]}))
            return
        if route["launch"] == "dots":
            print(json.dumps({
                "route": route["id"],
                "launch": "dots",
                "model": route["model"],
                "reasoning_effort": route["fixed_effort"],
            }))
            return
        if route["launch"] == "cli":
            command = CLI_COMMANDS[route["provider"]](route["model"])
            remember(route)
            print(json.dumps({"route": route["id"], "launch": "cli", "command": command}))
            return
        if route["launch"] == "api":
            remember(route)
            print(json.dumps({"route": route["id"], "launch": "api", "model": route["model"], **API_ENDPOINTS[route["provider"]]}))
            return
        model = resolve(route, capabilities)
        if model:
            target = {"providerInstanceId": route["provider"], "model": model}
            if "fixed_effort" in route:
                option = T3_EFFORT[route["provider"].partition("_")[0]][0]
                target["options"] = {option: route["fixed_effort"]}
            remember(route)
            print(json.dumps({"route": route["id"], "launch": "delegate", "target": target}))
            return
    sys.exit(f"no usable route of the class {args.cls!r}")


def cmd_resolve(args):
    payload, ok = build_resolve_payload(
        args.cls,
        effort=args.effort,
        t3_dir=args.t3_dir,
        skip=args.skip,
        include_all=args.all,
    )
    if not ok:
        if args.all:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            sys.exit(1)
        sys.exit(f"no usable T3 route of the class {args.cls!r}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


PREFER_DEFAULT_CLASSES = ("fable", "opus", "sonnet")


def cmd_prefer(args):
    routes = load()
    all_classes = list(dict.fromkeys(r["class"] for r in routes))
    if args.cls is None:
        scope_classes = [c for c in PREFER_DEFAULT_CLASSES if c in all_classes]
        target_classes = [c for c in scope_classes if any(r["class"] == c and matches_target(r, args.target) for r in routes)]
    elif args.cls == "all":
        scope_classes = all_classes
        target_classes = [c for c in all_classes if any(r["class"] == c and matches_target(r, args.target) for r in routes)]
    else:
        if args.cls not in all_classes:
            sys.exit(f"no route of the class {args.cls!r}")
        scope_classes = [args.cls]
        target_classes = [args.cls]

    updated_classes = []
    for cls in target_classes:
        indices = [i for i, r in enumerate(routes) if r["class"] == cls]
        cls_routes = [routes[i] for i in indices]
        matched = [r for r in cls_routes if matches_target(r, args.target)]
        if not matched:
            continue
        updated_classes.append(cls)
        unmatched = [r for r in cls_routes if not matches_target(r, args.target)]
        for idx, route in zip(indices, matched + unmatched):
            routes[idx] = route

    if not updated_classes:
        candidates = [f"{r['id']} ({r['provider']})" for r in routes if r["class"] in scope_classes]
        scope_label = ",".join(PREFER_DEFAULT_CLASSES) if args.cls is None else args.cls
        sys.exit(f"no route matching {args.target!r} in class {scope_label!r}; valid routes: {', '.join(candidates)}")

    save(routes)
    commit_routes(f"pick-model: prefer {args.target} ({','.join(updated_classes)})", no_sync=args.no_sync)
    resolve_cls = "opus" if "opus" in updated_classes else updated_classes[0]
    payload, ok = build_resolve_payload(resolve_cls, effort=args.effort, t3_dir=args.t3_dir)
    payload["updatedClasses"] = updated_classes
    if not ok:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        sys.exit(f"no usable T3 route of the class {resolve_cls!r}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def render_prompt(cls="opus", effort="medium", t3_dir=None):
    usable_entries, _ = resolve_t3_routes(cls, effort=effort, t3_dir=t3_dir)
    if not usable_entries:
        return "\n".join([
            "### Active Opus-class Delegation Policy",
            "",
            '- Prefer Opus-class delegation for substantial work when available, unless you are already running as a delegated child or subagent.',
            "- No usable Opus-class T3 route is currently available in `pkgs/pick-model/model-routes.toml` and `~/.t3/caches`. Run `pick-model resolve --all` to inspect skipped routes or `pick-model prefer <target>` to adjust priority.",
        ])
    primary = usable_entries[0]
    primary_effort = next(iter(primary["target"].get("options", {}).values()), effort)
    primary_json = json.dumps(primary["target"], ensure_ascii=False)
    lines = [
        "### Active Opus-class Delegation Policy",
        "",
        '- For substantial work (multi-file edits, implementation, architecture, debugging, deep investigation, or code review), proactively delegate to an Opus-class model with `delegate_task`.',
        "- Anti-recursion rule: if you are already running as a delegated child or subagent, execute the task directly and do not re-delegate unless your task explicitly instructs otherwise.",
        f"- Deterministic target (`class={cls}`, `effort={primary_effort}`, route `{primary['route']}`):",
        f"  Primary: `{primary_json}`",
    ]
    fallbacks = usable_entries[1:]
    if fallbacks:
        lines.append("- Fallbacks (in priority order if Primary is unavailable or hits usage limits):")
        for fb in fallbacks:
            fb_json = json.dumps(fb["target"], ensure_ascii=False)
            lines.append(f"  - `{fb['route']}`: `{fb_json}`")
    lines.extend([
        "- If your current thread already runs on the Primary provider and model, you may work directly or use native same-provider subagents unless you need worktree isolation or background execution.",
        "- Switch priority (`codex`, `claude`, `antigravity`, etc.) with `pick-model prefer <target>` (the route table `pkgs/pick-model/model-routes.toml` is the only place that names concrete models; never copy model names or versions into `[REDACTED-APP]`); do not change T3 Code thread, app, or scheduled-task model selections (`t3_thread_configure`, `settings.json`, `statev2.sqlite`) unless explicitly asked. Inspect candidates with `pick-model resolve`.",
    ])
    return "\n".join(lines)


def cmd_prompt(args):
    print(render_prompt(cls=args.cls, effort=args.effort, t3_dir=args.t3_dir))


def cmd_mark(args):
    routes = load()
    route = next((r for r in routes if r["id"] == args.id), None)
    if route is None:
        sys.exit(f"no route {args.id!r}")
    if args.status == "limited" and not args.until:
        sys.exit("limited needs --until")
    if args.until:
        datetime.datetime.fromisoformat(args.until)
    route["status"] = args.status
    route["until"] = args.until if args.status == "limited" else ""
    route["note"] = args.note if args.status != "available" else ""
    save(routes)
    commit_routes(f"pick-model: mark {args.id} {args.status}", no_sync=args.no_sync)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list").set_defaults(func=cmd_list)
    pick = sub.add_parser("pick")
    pick.add_argument("cls", metavar="CLASS")
    pick.add_argument("--capabilities")
    pick.add_argument("--skip", action="append", default=[])
    pick.set_defaults(func=cmd_pick)
    resolve_cmd = sub.add_parser("resolve")
    resolve_cmd.add_argument("cls", metavar="CLASS", nargs="?", default="opus")
    resolve_cmd.add_argument("--effort", default="medium")
    resolve_cmd.add_argument("--t3-dir")
    resolve_cmd.add_argument("--skip", action="append", default=[])
    resolve_cmd.add_argument("--all", action="store_true")
    resolve_cmd.set_defaults(func=cmd_resolve)
    prefer = sub.add_parser("prefer")
    prefer.add_argument("target", metavar="TARGET")
    prefer.add_argument("--class", dest="cls", default=None)
    prefer.add_argument("--effort", default="medium")
    prefer.add_argument("--t3-dir")
    prefer.add_argument("--no-sync", action="store_true", help="commit locally without syncing")
    prefer.set_defaults(func=cmd_prefer)
    prompt = sub.add_parser("prompt")
    prompt.add_argument("--class", dest="cls", default="opus")
    prompt.add_argument("--effort", default="medium")
    prompt.add_argument("--t3-dir")
    prompt.set_defaults(func=cmd_prompt)
    board = sub.add_parser("board")
    board.add_argument("cls", metavar="CLASS")
    board.add_argument("--harness", choices=("t3", "bb", "claudecodeweb"), required=True)
    board.add_argument("--bb")
    board.add_argument("--effort")
    board.add_argument("--skip-provider", action="append", default=[])
    board.set_defaults(func=cmd_board)
    mark = sub.add_parser("mark")
    mark.add_argument("id")
    mark.add_argument("status", choices=STATUSES)
    mark.add_argument("--until", default="")
    mark.add_argument("--note", default="")
    mark.add_argument("--no-sync", action="store_true", help="commit locally without syncing")
    mark.set_defaults(func=cmd_mark)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
