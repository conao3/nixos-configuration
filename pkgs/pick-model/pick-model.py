#!/usr/bin/env nix
#! nix shell nixpkgs#python3 --command python3
"""Pick the launch target of a capability class from ~/.config/pick-model/model-routes.toml.

    pick-model.py serve [--bind 127.0.0.1] [--port 18767] [--t3-dir DIR] [--no-sync]
    pick-model.py list
    pick-model.py pick sonnet [--capabilities caps.json] [--skip ROUTE_ID ...]
    pick-model.py resolve [CLASS] [--effort medium] [--harness t3|bb] [--bb PATH] [--bb-models PATH] [--t3-dir DIR] [--skip ROUTE_ID ...] [--all]
    pick-model.py route TASK [--effort low|medium|high] [--classes ...] [--default-class opus] [--min-confidence 0.55] [--decision-route ROUTE_ID] [--harness t3|bb] [--bb PATH] [--bb-models PATH] [--t3-dir DIR] [--skip ROUTE_ID ...] [--all] [--source SRC] [--parent-thread-id ID] [--title TITLE] [--role ROLE] [--history-file PATH | --no-history]
    pick-model.py history [--limit 20] [--summary] [--class CLASS] [--source SRC] [--host HOST] [--all-hosts] [--json] [--history-file PATH]
    pick-model.py prefer TARGET [--class CLASS|all] [--effort medium] [--t3-dir DIR] [--no-sync]
    pick-model.py prompt [--class opus] [--effort medium] [--t3-dir DIR]
    pick-model.py board opus --harness t3 [--effort medium]
    pick-model.py board opus --harness bb --bb /path/to/bb [--effort medium]
    pick-model.py board opus --harness claudecodeweb
    pick-model.py board opus --harness codexcloud
    pick-model.py mark opus-codex limited --until 2026-11-19T21:02:00Z --note '...'
    pick-model.py mark --provider cwire_gemini limited --until 2026-11-19T21:02:00Z --note '...'
    pick-model.py mark opus-codex available [--no-sync]
    pick-model.py prune [--no-sync]

`pick` prints JSON for the first usable route of the class: status "available",
or a status whose `until` has passed. A route with `launch = "agent"` gives the
series name for Claude Code's Agent `model`. A route with `launch = "delegate"`
gives `target` for T3 Code's delegate_task; its `series` is resolved to the
highest version among the provider's models in the orchestrator_capabilities
JSON passed with --capabilities (`search` the series name when calling it).
A delegate route with `fixed_effort` pins its reasoning level even when
--effort is supplied. Other routes keep the requested level. A route with
`fast = true` enables the model's T3 Code fast option (`fastMode`,
`serviceTier`, or `speed`) when advertised.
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
Codex Cloud (`codexcloud`) takes only the Codex routes, resolving the model from
the instance's models_cache.json for `codex exec --cloud -m`.
`resolve` deterministically picks the highest-priority usable T3 Code delegate
target for a capability class (strictly following model-routes.toml order,
without round-robin state) and resolves its model and reasoning option from
local T3 Code caches (`~/.t3/caches/` and `~/.t3/userdata/settings.json`).
With `--harness bb`, `resolve` and `route` pick from bb delegate routes using the
models of each route's `bb_provider` from the `--bb-models` JSON catalog or
`bb provider models` (`--bb` or `BB_CLI`), and return a target with `providerId`,
`model`, and optional `reasoningLevel`.
`prefer` reorders routes in model-routes.toml to put matching provider/route
targets first (by default across `fable`, `opus`, and `sonnet`, keeping `haiku`
intact unless `--class all` or `--class haiku` is passed) and prints the
resulting `resolve` JSON with `updatedClasses`.
`prompt` renders a concise instruction snippet for T3 Code's dynamic system
prompt based on `resolve`.
`mark` rewrites the status of one route in place, or every route of a provider
with `--provider` in one atomic update; repeating a mark that makes no effective
change skips saving and committing.
`prune` resets expired `limited` routes (`until <= now`) back to `available`.
`prefer`, `mark`, and `prune` commit changes to the route table in its Git
worktree and sync with ghq-sync. Pass `--no-sync` to keep the commit local.

The route table may be a symlink into a Git worktree, which then receives the
commits. Start from model-routes.example.toml next to this file. PICK_MODEL_ROUTES
names another table. `~/.config/pick-model/prompt.toml` adds personal lines to
`prompt`: `advisor` (a bullet) and `memory` (where the prompt says not to copy model
names). `vertex-decision` runs in the project of the service account unless
PICK_MODEL_GCP_PROJECT names one.
"""
import argparse
import base64
import datetime
import difflib
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True

CONFIG_DIR = pathlib.Path.home() / ".config/pick-model"
ROUTES = pathlib.Path(os.environ.get("PICK_MODEL_ROUTES") or CONFIG_DIR / "model-routes.toml").expanduser().resolve()
PROMPT_CONFIG = CONFIG_DIR / "prompt.toml"
LAST = pathlib.Path(os.environ.get("XDG_STATE_HOME") or pathlib.Path.home() / ".local/state") / "pick-model/last.json"
VERTEX_TOKEN_CACHE = LAST.parent / "vertex-token.json"
ROUTE_HISTORY = LAST.parent / "route-history.jsonl"
ROUTE_HISTORY_MAX_BYTES = 10 * 1024 * 1024
ROUTE_HISTORY_DAYS = 190
PEERS = {"conao-nixos-eos": "conao-nixos-helios", "conao-nixos-helios": "conao-nixos-eos"}
_DEFAULT_HISTORY = object()
LAUNCHES = ("delegate", "agent", "cli", "api", "dots")
STATUSES = ("available", "limited", "no-balance")
CLI_COMMANDS = {
    "opencode": lambda model: ["opencode", "run", "--auto", "--archived", "-m", model],
    "devin": lambda model: ["devin", "-p", "--yolo", "--model", model, "--"],
}
API_ENDPOINTS = {
    "vertex-decision": {
        "endpoint": "https://aiplatform.googleapis.com/v1beta1/projects/{project}/locations/global/decisions",
        "key_file": "~/.config/gcp/pick-model-decision-sa.json",
        "auth": "gcp_service_account",
        "input_field": "input",
    },
    "opencode-systemone": {
        "endpoint": "https://opencode.ai/inference/systemone/v1/systemone",
        "key_file": "~/.config/opencode-zen/agent001-jev.key",
        "auth": "bearer",
        "input_field": "state",
    },
}
ROUTE_CLASS_CRITERIA = {
    "fable": "High-stakes architecture or design review, critical security/system audit, or explicit user request for Fable-class top-tier review.",
    "opus": "Deep or ambiguous software engineering: novel architecture/design, complex multi-module implementation, hard root-cause debugging, subtle performance optimization, or complex data aggregation (excluding prose writing).",
    "sonnet": "Routine or well-scoped engineering and operations: dependency updates, deployments, CI/release workflow edits, straightforward feature or UI tweaks, codebase exploration, web search, browser operations, and routine auditing.",
    "haiku": "Mechanical, repetitive, or low-complexity edits: typo fixes, simple renames, boilerplate updates, or applying the same template change across multiple files or repositories.",
    "write": "Writing or rewriting blog posts, README, documentation, public UI labels/copy, or polished Japanese prose.",
    "proofread": "Proofreading, copy-editing, or checking readability of existing documentation, specs, reports, or UI copy.",
    "image-gen": "Generating, illustrating, or editing images, sprites, icons, artwork, covers, or visual assets using provider image generation tools (Nano Banana or Codex image_gen).",
    "media-inspect": "Inspecting, analyzing, or reviewing local audio, video, PDF, presentation, spreadsheet, or rich visual media files with native multimodal file tools.",
    "deep-research": "Multi-source deep research, market or competitive analysis, literature synthesis, or comprehensive web investigation requiring cited reports.",
    "doc-office": "Creating, formatting, or visualizing Office documents, slide decks (PPTX), spreadsheets (XLSX), formatted PDFs, or rich data charts.",
}
ROUTE_EFFORT_CRITERIA = {
    "low": "Trivial or straightforward task needing minimal reasoning.",
    "medium": "Standard task needing normal reasoning and verification.",
    "high": "Complex, subtle, or high-stakes task needing deep reasoning and thorough edge-case analysis.",
}
FIELDS = ("id", "class", "provider", "bb_provider", "launch", "series", "model", "fixed_effort", "fast", "status", "until", "note")
HEADER = (
    "# 能力クラスごとのモデルの経路。同じ class の中では上の行から使う。\n"
    "# 読み書きは nixos-configuration の pkgs/pick-model/pick-model.py。\n"
)

spec = importlib.util.spec_from_file_location("latest_model", pathlib.Path(__file__).resolve().parent / "latest-model.py")
latest_model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(latest_model)


def load():
    try:
        text = ROUTES.read_text()
    except FileNotFoundError:
        sys.exit(f"no route table at {ROUTES}; copy {pathlib.Path(__file__).resolve().parent / 'model-routes.example.toml'}")
    return tomllib.loads(text)["route"]


def validate_routes(routes) -> tuple[list[dict], list[str]]:
    if not isinstance(routes, list) or not routes:
        return [], ["routes must be a non-empty list"]
    normalized, errors = [], []
    seen = set()
    for index, item in enumerate(routes, 1):
        prefix = f"#{index}: "
        if not isinstance(item, dict):
            errors.append(prefix + "expected a route object")
            continue
        for key in item.keys() - set(FIELDS):
            errors.append(prefix + f"unknown field {key}")
        route = {}
        for key in FIELDS:
            if key == "fast":
                if "fast" not in item:
                    continue
                value = item["fast"]
                if not isinstance(value, bool):
                    errors.append(prefix + "fast must be a boolean")
                elif value:
                    route["fast"] = True
                continue
            value = item.get(key, "")
            if not isinstance(value, str) or any(0xd800 <= ord(c) <= 0xdfff for c in value):
                errors.append(prefix + f"{key} must be a valid string")
                value = ""
            if key != "note":
                value = value.strip()
            if value or key in ("until", "note"):
                route[key] = value
        for key in ("id", "class", "provider"):
            if not route.get(key):
                errors.append(prefix + f"{key} is required")
        if "id" in route:
            if route["id"] in seen:
                errors.append(prefix + f"duplicate id {route['id']}")
            seen.add(route["id"])
        if route.get("launch") not in LAUNCHES:
            errors.append(prefix + "invalid launch")
        if ("series" in route) == ("model" in route):
            errors.append(prefix + "specify exactly one of series or model")
        if route.get("status") not in STATUSES:
            errors.append(prefix + "invalid status")
        if route["until"]:
            try:
                datetime.datetime.fromisoformat(route["until"])
            except ValueError:
                errors.append(prefix + "until must be an ISO 8601 timestamp")
        elif route.get("status") == "limited":
            errors.append(prefix + "limited requires until")
        normalized.append(route)
    return normalized, errors


def render_routes(routes) -> str:
    blocks = []
    for route in routes:
        lines = ["[[route]]"]
        for key in FIELDS:
            if key in route:
                value = json.dumps(route[key], ensure_ascii=False).replace("\x7f", "\\u007f")
                lines.append(f"{key} = {value}")
        blocks.append("\n".join(lines))
    return HEADER + "\n" + "\n\n".join(blocks) + "\n"


def save(routes):
    content = render_routes(routes)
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


def sync_repo(command, host, report):
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as error:
        report["warnings"].append(f"ghq-sync on {host}: {error}")
        return
    if result.returncode:
        lines = result.stdout.strip().splitlines()
        detail = lines[-1] if lines else f"exit {result.returncode}"
        report["warnings"].append(f"ghq-sync on {host}: {detail}")
    elif result.stdout:
        report["output"] += result.stdout


def commit_routes_result(message, *, no_sync):
    report = {"committed": False, "output": "", "warnings": [], "error": None}
    try:
        _commit_routes(message, no_sync, report)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        report["error"] = str(error)
        report["exitCode"] = getattr(error, "returncode", 1)
    return report


def commit_routes(message, *, no_sync):
    report = commit_routes_result(message, no_sync=no_sync)
    print(report["output"], file=sys.stderr, end="")
    for warning in report["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    if report["error"]:
        sys.exit(report["exitCode"])


def _commit_routes(message, no_sync, report):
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
            report["output"] += result.stdout
        if result.returncode:
            report.update(error=result.stdout.strip() or "git commit failed", exitCode=result.returncode)
            return
        report["committed"] = True

    if no_sync:
        return
    if ghq_sync := shutil.which("ghq-sync"):
        sync_repo([ghq_sync, f"--repo={repo}"], "local host", report)
    peer = PEERS.get(socket.gethostname())
    home = pathlib.Path.home().resolve()
    if peer and repo.is_relative_to(home):
        # The remote shell expands $HOME, so both hosts keep the repository at the same place.
        sync_repo(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", peer,
                "ghq-sync", f'--repo="$HOME"/{shlex.quote(str(repo.relative_to(home)))}',
            ],
            peer, report,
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


def _parse_until_utc(value):
    if not value:
        return None
    dt = datetime.datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _mark_state(status, until, note):
    normalized_until = _parse_until_utc(until) if status == "limited" else None
    normalized_note = "" if status == "available" else note
    return status, normalized_until, normalized_note


def _route_mark_state(route):
    status = route.get("status", "")
    until = route.get("until", "") if status == "limited" else ""
    note = route.get("note", "") if status != "available" else ""
    try:
        return _mark_state(status, until, note)
    except ValueError:
        return status, until, note


def usable(route, now):
    if route["status"] == "available":
        return True
    dt = _parse_until_utc(route.get("until", ""))
    return dt is not None and dt <= now


def clear_expired_limits(routes, now=None, *, skip_ids=()):
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    skipped = set(skip_ids)
    cleared = []
    for route in routes:
        if route.get("id") in skipped or route.get("status") != "limited":
            continue
        try:
            dt = _parse_until_utc(route.get("until", ""))
        except ValueError:
            continue
        if dt is not None and dt <= current_time:
            route["status"] = "available"
            route["until"] = ""
            route["note"] = ""
            cleared.append(route["id"])
    return cleared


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


def _pick_fast_choice_id(choices, *, label_key="label"):
    items = [c for c in choices if isinstance(c, dict) and isinstance(c.get("id"), str)]
    for wanted_id, wanted_label in (("fast", "Fast"), ("priority", "Fast"), ("ultrafast", "Ultrafast")):
        for choice in items:
            if choice["id"] == wanted_id or choice.get(label_key) == wanted_label:
                return choice["id"]
    return None


def _select_t3_fast_option(entry):
    descriptors = entry.get("capabilities", {}).get("optionDescriptors", [])
    for descriptor in descriptors:
        if not isinstance(descriptor, dict):
            continue
        did = descriptor.get("id")
        dtype = descriptor.get("type")
        if did == "fastMode" and dtype == "boolean":
            return {"fastMode": True}
        if did in ("serviceTier", "speed") and dtype == "select":
            choice_id = _pick_fast_choice_id(descriptor.get("options", []))
            if choice_id:
                return {did: choice_id}
    return None


def _select_capabilities_fast_option(route, model, capabilities):
    if not capabilities:
        return None
    provider = next(
        (p for p in capabilities.get("providers", []) if p.get("providerInstanceId") == route["provider"]),
        None,
    )
    if not provider:
        return None
    entry = next((m for m in provider.get("models", []) if m.get("id") == model), None)
    if not entry:
        return None
    for opt in entry.get("options", []):
        if not isinstance(opt, dict):
            continue
        oid = opt.get("id")
        values = opt.get("values") if isinstance(opt.get("values"), list) else []
        if oid == "fastMode" and any(v is True for v in values):
            return {"fastMode": True}
        if oid in ("serviceTier", "speed"):
            for wanted in ("fast", "priority", "ultrafast"):
                if any(v == wanted and isinstance(v, str) for v in values):
                    return {oid: wanted}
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
    options = _select_t3_reasoning_option(entry, effort)
    if "fixed_effort" in route and effort not in (options or {}).values():
        return None, None, f"{entry['slug']} does not support fixed effort {effort!r}"
    if route.get("fast"):
        if fast_opt := _select_t3_fast_option(entry):
            options = {**(options or {}), **fast_opt}
    return entry["slug"], options, None


def resolve_t3_routes(cls, effort="medium", t3_dir=None, skip=(), now=None, home_dir=None, *, routes=None):
    t3_path = pathlib.Path(t3_dir) if t3_dir is not None else pathlib.Path.home() / ".t3"
    home_path = pathlib.Path(home_dir) if home_dir is not None else pathlib.Path.home()
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    skip_set = set(skip)
    settings = _load_json(t3_path / "userdata/settings.json")
    provider_instances = settings.get("providerInstances") if isinstance(settings, dict) else None

    usable_entries = []
    evaluated = []
    for route in (load() if routes is None else routes):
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
        if "/" in provider or "\x00" in provider or len(provider.encode()) > 250:
            evaluated.append({**record, "usable": False, "reason": "invalid provider name"})
            continue
        cache_path = t3_path / "caches" / f"{provider}.json"
        if cache_path.exists():
            cache = _load_json(cache_path)
            if not isinstance(cache, dict):
                fail_reason = "invalid T3 cache"
            else:
                resolved_model, options, fail_reason = _resolve_route_from_cache(route, cache, route_effort)
        else:
            driver, _, name = provider.partition("_")
            fast_opt = None
            if driver == "codex":
                codex_cache = _load_json(home_path / f".agents/.codex.{name}/models_cache.json")
                if not isinstance(codex_cache, dict):
                    fail_reason = "T3 cache not found"
                else:
                    models_by_slug = {
                        m["slug"]: m
                        for m in codex_cache.get("models", [])
                        if isinstance(m, dict) and isinstance(m.get("slug"), str)
                    }
                    efforts_by_slug = {
                        slug: [e["effort"] for e in m.get("supported_reasoning_levels", []) if isinstance(e, dict) and "effort" in e]
                        for slug, m in models_by_slug.items()
                    }
                    if "model" in route:
                        resolved_model = route["model"] if route["model"] in efforts_by_slug else None
                    else:
                        resolved_model = latest(list(efforts_by_slug), route["series"])
                    if resolved_model is None:
                        wanted = route.get("model") or route.get("series")
                        fail_reason = f"no matching model for {wanted} in codex models_cache"
                    else:
                        if route_effort and route_effort in efforts_by_slug.get(resolved_model, []):
                            options = {"reasoningEffort": route_effort}
                        if route.get("fast"):
                            tier_id = _pick_fast_choice_id(
                                models_by_slug[resolved_model].get("service_tiers", []),
                                label_key="name",
                            )
                            if tier_id:
                                fast_opt = {"serviceTier": tier_id}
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
            elif fast_opt:
                options = {**(options or {}), **fast_opt}

        if fail_reason or not resolved_model:
            evaluated.append({**record, "usable": False, "reason": fail_reason or "unresolved model"})
            continue

        target = {"providerInstanceId": provider, "model": resolved_model}
        if options:
            target["options"] = options
        evaluated.append({**record, "usable": True, "reason": "ready", "target": target})
        usable_entries.append({"route": route["id"], "target": target})

    return usable_entries, evaluated


def build_resolve_payload(cls, effort="medium", t3_dir=None, skip=(), include_all=False, *, routes=None):
    usable_entries, evaluated = resolve_t3_routes(cls, effort=effort, t3_dir=t3_dir, skip=skip, routes=routes)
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


def _bb_models_catalog(bb_models):
    if isinstance(bb_models, dict):
        return bb_models, None
    try:
        data = json.loads(pathlib.Path(bb_models).expanduser().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, f"invalid bb models catalog: {error}"
    if not isinstance(data, dict):
        return None, "invalid bb models catalog: expected a JSON object"
    return data, None


def _bb_provider_models(bb, bb_provider, cache):
    if bb_provider in cache:
        return cache[bb_provider]
    try:
        result = subprocess.run(
            [bb, "provider", "models", bb_provider, "--json"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        outcome = (None, f"bb provider models timed out for {bb_provider}")
    except OSError as error:
        outcome = (None, f"bb provider models failed for {bb_provider}: {error}")
    else:
        if result.returncode:
            lines = (result.stderr or result.stdout or "").strip().splitlines()
            detail = lines[-1] if lines else f"exit {result.returncode}"
            outcome = (None, f"bb provider models failed for {bb_provider}: {detail}")
        else:
            try:
                data = json.loads(result.stdout)
            except json.JSONDecodeError as error:
                outcome = (None, f"invalid bb models JSON for {bb_provider}: {error}")
            else:
                if isinstance(data, list):
                    outcome = (data, None)
                else:
                    outcome = (None, f"invalid bb models JSON for {bb_provider}: expected a list")
    cache[bb_provider] = outcome
    return outcome


def resolve_bb_routes(cls, effort="medium", bb=None, bb_models=None, skip=(), now=None, *, routes=None):
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    skip_set = set(skip)
    catalog = None
    catalog_error = None
    if bb_models is not None:
        catalog, catalog_error = _bb_models_catalog(bb_models)
    provider_cache = {}

    usable_entries = []
    evaluated = []
    for route in (load() if routes is None else routes):
        if route["class"] != cls:
            continue
        bb_provider = route.get("bb_provider")
        record = {"route": route["id"], "provider": bb_provider or route.get("provider"), "launch": route["launch"]}
        if route["launch"] in ("cli", "api", "dots"):
            evaluated.append({**record, "usable": False, "reason": "not a bb delegate route"})
            continue
        if route["id"] in skip_set:
            evaluated.append({**record, "usable": False, "reason": "skipped"})
            continue
        if not usable(route, current_time):
            until = f" until {route['until']}" if route.get("until") else ""
            evaluated.append({**record, "usable": False, "reason": f"status={route['status']}{until}"})
            continue
        if not bb_provider:
            evaluated.append({**record, "usable": False, "reason": "no bb_provider configured"})
            continue

        if bb_models is not None:
            if catalog_error:
                evaluated.append({**record, "usable": False, "reason": catalog_error})
                continue
            models = catalog.get(bb_provider)
            if not isinstance(models, list):
                evaluated.append({**record, "usable": False, "reason": "provider unavailable in bb models catalog"})
                continue
        else:
            if not bb:
                evaluated.append({**record, "usable": False, "reason": "--bb or --bb-models is required"})
                continue
            models, error = _bb_provider_models(bb, bb_provider, provider_cache)
            if error:
                evaluated.append({**record, "usable": False, "reason": error})
                continue

        efforts_by_id = {}
        for model_entry in models:
            if not isinstance(model_entry, dict):
                continue
            model_id = model_entry.get("id") or model_entry.get("model")
            if not isinstance(model_id, str):
                continue
            efforts = []
            for item in model_entry.get("supportedReasoningEfforts") or []:
                if isinstance(item, dict) and isinstance(item.get("reasoningEffort"), str):
                    efforts.append(item["reasoningEffort"])
            efforts_by_id[model_id] = efforts

        if "model" in route:
            resolved_model = route["model"] if route["model"] in efforts_by_id else None
        else:
            resolved_model = latest(list(efforts_by_id), route.get("series", ""))
        if resolved_model is None:
            wanted = route.get("model") or route.get("series")
            evaluated.append({**record, "usable": False, "reason": f"no matching model for {wanted} in bb provider {bb_provider}"})
            continue

        route_effort = route.get("fixed_effort", effort)
        supported_efforts = efforts_by_id.get(resolved_model, [])
        if "fixed_effort" in route and route_effort not in supported_efforts:
            evaluated.append({**record, "usable": False, "reason": f"{resolved_model} does not support fixed effort {route_effort!r}"})
            continue

        target = {"providerId": bb_provider, "model": resolved_model}
        if route_effort and route_effort in supported_efforts:
            target["reasoningLevel"] = route_effort
        evaluated.append({**record, "usable": True, "reason": "ready", "target": target})
        usable_entries.append({"route": route["id"], "target": target})

    return usable_entries, evaluated


def build_bb_resolve_payload(cls, effort="medium", bb=None, bb_models=None, skip=(), include_all=False, now=None, *, routes=None):
    usable_entries, evaluated = resolve_bb_routes(
        cls, effort=effort, bb=bb, bb_models=bb_models, skip=skip, now=now, routes=routes
    )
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


def _asn1_read(buf, pos):
    tag = buf[pos]
    pos += 1
    length = buf[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    return tag, buf[pos:pos + length], pos + length


def _parse_pkcs8_rsa(pem_text):
    b64 = "".join(line.strip() for line in pem_text.splitlines() if not line.startswith("-----"))
    der = base64.b64decode(b64)
    _, seq, _ = _asn1_read(der, 0)
    _, _, pos = _asn1_read(seq, 0)
    _, _, pos = _asn1_read(seq, pos)
    _, pk_octets, _ = _asn1_read(seq, pos)
    _, rsa_seq, _ = _asn1_read(pk_octets, 0)
    pos = 0
    ints = []
    for _ in range(4):
        _, val, pos = _asn1_read(rsa_seq, pos)
        ints.append(int.from_bytes(val, "big"))
    return ints[1], ints[3]


def _rs256_sign(pem_text, message):
    n, d = _parse_pkcs8_rsa(pem_text)
    k = (n.bit_length() + 7) // 8
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    ps = b"\xff" * (k - len(digest_info) - 3)
    em = b"\x00\x01" + ps + b"\x00" + digest_info
    sig = pow(int.from_bytes(em, "big"), d, n)
    return sig.to_bytes(k, "big")


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _get_gcp_access_token(sa_path, timeout=15):
    sa = json.loads(pathlib.Path(sa_path).expanduser().read_text(encoding="utf-8"))
    now = int(time.time())
    cached = _load_json(VERTEX_TOKEN_CACHE)
    if (
        isinstance(cached, dict)
        and cached.get("client_email") == sa.get("client_email")
        and isinstance(cached.get("access_token"), str)
        and isinstance(cached.get("expires_at"), (int, float))
        and cached["expires_at"] > now + 60
    ):
        return cached["access_token"]

    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {
                "iss": sa["client_email"],
                "scope": "https://www.googleapis.com/auth/cloud-platform",
                "aud": sa["token_uri"],
                "iat": now,
                "exp": now + 3600,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signature = _b64url(_rs256_sign(sa["private_key"], f"{header}.{claims}".encode("ascii")))
    req = urllib.request.Request(
        sa["token_uri"],
        data=urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": f"{header}.{claims}.{signature}",
            }
        ).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        token_data = json.loads(resp.read().decode("utf-8"))
    access_token = token_data["access_token"]
    expires_at = now + int(token_data.get("expires_in", 3600))
    try:
        VERTEX_TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=VERTEX_TOKEN_CACHE.parent, prefix=".vertex-token.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(
                    {
                        "client_email": sa["client_email"],
                        "access_token": access_token,
                        "expires_at": expires_at,
                    },
                    fp,
                )
                fp.write("\n")
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, VERTEX_TOKEN_CACHE)
        except BaseException:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
    except OSError:
        pass
    return access_token


def api_endpoint(api_cfg):
    endpoint = api_cfg["endpoint"]
    if "{project}" not in endpoint:
        return endpoint
    project = os.environ.get("PICK_MODEL_GCP_PROJECT")
    if not project:
        project = json.loads(pathlib.Path(api_cfg["key_file"]).expanduser().read_text(encoding="utf-8"))["project_id"]
    return endpoint.replace("{project}", urllib.parse.quote(project, safe=""))


def call_decision_api(route, task, questions, timeout=15):
    api_cfg = API_ENDPOINTS[route["provider"]]
    key_path = pathlib.Path(api_cfg["key_file"]).expanduser()
    if not key_path.exists():
        raise FileNotFoundError(f"credential file not found: {key_path}")
    auth_kind = api_cfg.get("auth", "bearer")
    if auth_kind == "gcp_service_account":
        token = _get_gcp_access_token(key_path, timeout=timeout)
    else:
        token = key_path.read_text(encoding="utf-8").strip()
    body = {
        "model": route["model"],
        api_cfg.get("input_field", "input"): task,
        "questions": questions,
    }
    req = urllib.request.Request(
        api_endpoint(api_cfg),
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latency_ms = round((time.monotonic() - t0) * 1000)
    return data, latency_ms


def _short_host(host):
    if not host:
        return "-"
    return host.removeprefix("conao-nixos-")


def _rotate_route_history(path, now=None):
    if ROUTE_HISTORY_MAX_BYTES <= 0 or not path.exists():
        return
    if path.stat().st_size < ROUTE_HISTORY_MAX_BYTES:
        return
    current = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    fmt = "%Y%m%dT%H%M%S%fZ"
    stamp = current
    rotated = path.with_name(f"{path.stem}.{stamp:{fmt}}{path.suffix}")
    while rotated.exists():
        stamp += datetime.timedelta(microseconds=1)
        rotated = path.with_name(f"{path.stem}.{stamp:{fmt}}{path.suffix}")
    path.rename(rotated)
    cutoff = current - datetime.timedelta(days=ROUTE_HISTORY_DAYS)
    for old in path.parent.glob(f"{path.stem}.*{path.suffix}"):
        try:
            date = datetime.datetime.strptime(old.stem[len(path.stem) + 1:], fmt)
        except ValueError:
            continue
        if date.replace(tzinfo=datetime.timezone.utc) < cutoff:
            try:
                old.unlink(missing_ok=True)
            except OSError as error:
                print(f"warning: route history cleanup: {error}", file=sys.stderr)


def append_route_history(history_path, record, *, now=None):
    if history_path is None:
        return
    path = pathlib.Path(history_path).expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            _rotate_route_history(path, now=now)
            line = json.dumps(record, ensure_ascii=False) + "\n"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
    except OSError:
        pass


def _read_jsonl_file(path, *, default_host=None):
    records = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return records
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if default_host:
            ctx = rec.get("context")
            if not isinstance(ctx, dict):
                rec["context"] = {"host": default_host}
            elif not ctx.get("host"):
                ctx["host"] = default_host
        records.append(rec)
    return records


def _sync_peer_history(history_path, peer):
    peer_dir = history_path.parent / "peers"
    peer_file = peer_dir / f"{peer}.jsonl"
    try:
        result = subprocess.run(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", peer,
                "cat ~/.local/state/pick-model/route-history*.jsonl 2>/dev/null || true",
            ],
            capture_output=True,
            text=True,
        )
    except OSError as error:
        print(f"warning: peer history sync ({peer}): {error}", file=sys.stderr)
        return peer_file
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        msg = detail[-1] if detail else f"exit {result.returncode}"
        print(f"warning: peer history sync ({peer}): {msg}", file=sys.stderr)
        return peer_file
    try:
        peer_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=peer_dir, prefix=f".{peer}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                fp.write(result.stdout)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, peer_file)
        except BaseException:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
    except OSError as error:
        print(f"warning: peer history cache ({peer}): {error}", file=sys.stderr)
    return peer_file


def load_route_history(history_path=None, *, all_hosts=False):
    path = pathlib.Path(history_path).expanduser() if history_path is not None else ROUTE_HISTORY
    local_host = socket.gethostname()
    records = []
    if path.parent.exists():
        for rotated in sorted(path.parent.glob(f"{path.stem}.*{path.suffix}")):
            records.extend(_read_jsonl_file(rotated, default_host=local_host))
    if path.exists():
        records.extend(_read_jsonl_file(path, default_host=local_host))
    if all_hosts:
        if peer := PEERS.get(local_host):
            _sync_peer_history(path, peer)
        peer_dir = path.parent / "peers"
        if peer_dir.exists():
            for peer_file in sorted(peer_dir.glob("*.jsonl")):
                records.extend(_read_jsonl_file(peer_file, default_host=peer_file.stem))
    seen = set()
    unique = []
    for rec in records:
        ctx = rec.get("context") if isinstance(rec.get("context"), dict) else {}
        key = (rec.get("timestamp"), ctx.get("host"), rec.get("task"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(rec)
    unique.sort(key=lambda r: str(r.get("timestamp") or ""))
    return unique


def summarize_route_history(records):
    by_class = {}
    by_effort = {}
    by_decision_route = {}
    by_source = {}
    by_host = {}
    latencies = []
    fallbacks = 0
    total_input_tokens = 0
    for rec in records:
        res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
        dec = rec.get("decision") if isinstance(rec.get("decision"), dict) else {}
        ctx = rec.get("context") if isinstance(rec.get("context"), dict) else {}
        cls = res.get("class") or "unknown"
        eff = res.get("effort") or "unknown"
        d_route = dec.get("decisionRoute") or "none"
        src = ctx.get("source") or "unknown"
        host = _short_host(ctx.get("host"))
        by_class[cls] = by_class.get(cls, 0) + 1
        by_effort[eff] = by_effort.get(eff, 0) + 1
        by_decision_route[d_route] = by_decision_route.get(d_route, 0) + 1
        by_source[src] = by_source.get(src, 0) + 1
        by_host[host] = by_host.get(host, 0) + 1
        if dec.get("fallback"):
            fallbacks += 1
        if isinstance(dec.get("latencyMs"), (int, float)):
            latencies.append(dec["latencyMs"])
        usage = dec.get("usage") if isinstance(dec.get("usage"), dict) else {}
        tokens = usage.get("total_input_tokens")
        if isinstance(tokens, int):
            total_input_tokens += tokens
    latencies.sort()

    def _pct(values, p):
        if not values:
            return None
        idx = min(len(values) - 1, max(0, int(round((len(values) - 1) * p))))
        return values[idx]

    return {
        "total": len(records),
        "fallbacks": fallbacks,
        "fallbackRate": round(fallbacks / len(records), 4) if records else 0.0,
        "byClass": by_class,
        "byEffort": by_effort,
        "byDecisionRoute": by_decision_route,
        "bySource": by_source,
        "byHost": by_host,
        "latencyMs": {
            "avg": round(sum(latencies) / len(latencies)) if latencies else None,
            "p50": _pct(latencies, 0.5),
            "p95": _pct(latencies, 0.95),
        },
        "totalInputTokens": total_input_tokens,
    }


def build_route_payload(
    task,
    *,
    classes=None,
    effort=None,
    default_class="opus",
    min_confidence=0.55,
    decision_route_id=None,
    t3_dir=None,
    skip=(),
    include_all=False,
    timeout=15,
    now=None,
    history_path=_DEFAULT_HISTORY,
    context=None,
    harness="t3",
    bb=None,
    bb_models=None,
):
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    if classes:
        unknown = [c for c in classes if c not in ROUTE_CLASS_CRITERIA]
        if unknown:
            sys.exit(f"unknown route class(es): {', '.join(unknown)}")
        class_criteria = {c: ROUTE_CLASS_CRITERIA[c] for c in classes}
    else:
        class_criteria = dict(ROUTE_CLASS_CRITERIA)

    questions = {
        "class": {
            "type": "choice",
            "instructions": "Select the best capability class for this task.",
            "criteria": class_criteria,
        }
    }
    if effort is None:
        questions["effort"] = {
            "type": "choice",
            "instructions": "Select the appropriate reasoning effort level for this task.",
            "criteria": dict(ROUTE_EFFORT_CRITERIA),
        }

    decision_routes = [
        r for r in load()
        if r["class"] == "decision"
        and r["launch"] == "api"
        and r["provider"] in API_ENDPOINTS
        and (decision_route_id is None or r["id"] == decision_route_id)
        and usable(r, current_time)
    ]

    decision_errors = []
    decision_result = None
    used_decision_route = None
    latency_ms = None
    for d_route in decision_routes:
        try:
            decision_result, latency_ms = call_decision_api(d_route, task, questions, timeout=timeout)
            used_decision_route = d_route
            break
        except (OSError, urllib.error.URLError, ValueError, KeyError) as exc:
            decision_errors.append({"route": d_route["id"], "error": str(exc)})

    chosen_class = default_class
    chosen_effort = effort or "medium"
    fallback = False
    fallback_reason = None
    decision_meta = {}

    if decision_result is None:
        fallback = True
        fallback_reason = "no decision route succeeded" if decision_routes else "no usable decision route"
        decision_meta = {
            "decisionRoute": None,
            "decisionModel": None,
            "fallback": True,
            "fallbackReason": fallback_reason,
            "errors": decision_errors,
        }
    else:
        answers = decision_result.get("answers", {})
        cls_ans = answers.get("class", {})
        selected_cls = cls_ans.get("choice")
        cls_conf = cls_ans.get("confidence")
        cls_probs = cls_ans.get("probabilities")
        if selected_cls in class_criteria and (cls_conf is None or cls_conf >= min_confidence):
            chosen_class = selected_cls
        else:
            fallback = True
            if selected_cls not in class_criteria:
                fallback_reason = f"invalid class choice {selected_cls!r}"
                chosen_class = default_class
            else:
                sonnet_haiku_prob = (
                    (cls_probs.get("sonnet", 0.0) if isinstance(cls_probs.get("sonnet"), (int, float)) else 0.0)
                    + (cls_probs.get("haiku", 0.0) if isinstance(cls_probs.get("haiku"), (int, float)) else 0.0)
                    if isinstance(cls_probs, dict)
                    else 0.0
                )
                if (
                    selected_cls in ("sonnet", "haiku")
                    and "sonnet" in class_criteria
                    and sonnet_haiku_prob >= min_confidence
                ):
                    fallback_reason = (
                        f"class confidence {cls_conf:.3f} < {min_confidence}; "
                        f"routed to sonnet (sonnet+haiku={sonnet_haiku_prob:.3f})"
                    )
                    chosen_class = "sonnet"
                else:
                    fallback_reason = f"class confidence {cls_conf:.3f} < {min_confidence}"
                    chosen_class = default_class

        eff_ans = answers.get("effort", {}) if effort is None else {}
        if effort is None and eff_ans.get("choice") in ROUTE_EFFORT_CRITERIA:
            chosen_effort = eff_ans["choice"]

        decision_meta = {
            "decisionRoute": used_decision_route["id"],
            "decisionModel": used_decision_route["model"],
            "selectedClass": selected_cls,
            "classConfidence": cls_conf,
            "classProbabilities": cls_ans.get("probabilities"),
            "selectedEffort": eff_ans.get("choice") if effort is None else effort,
            "effortConfidence": eff_ans.get("confidence") if effort is None else None,
            "effortProbabilities": eff_ans.get("probabilities") if effort is None else None,
            "fallback": fallback,
            "fallbackReason": fallback_reason,
            "latencyMs": latency_ms,
            "usage": decision_result.get("usage"),
        }
        if decision_errors:
            decision_meta["errors"] = decision_errors

    if harness == "bb":
        payload, ok = build_bb_resolve_payload(
            chosen_class,
            effort=chosen_effort,
            bb=bb,
            bb_models=bb_models,
            skip=skip,
            include_all=include_all,
            now=current_time,
        )
    else:
        payload, ok = build_resolve_payload(
            chosen_class,
            effort=chosen_effort,
            t3_dir=t3_dir,
            skip=skip,
            include_all=include_all,
        )
    payload["decision"] = decision_meta
    record_context = {"host": socket.gethostname(), "source": "cli"}
    if isinstance(context, dict):
        for key in ("host", "source", "parentThreadId", "title", "role"):
            val = context.get(key)
            if isinstance(val, str) and val.strip():
                record_context[key] = val.strip()
    resolved_history_path = ROUTE_HISTORY if history_path is _DEFAULT_HISTORY else history_path
    append_route_history(
        resolved_history_path,
        {
            "timestamp": current_time.isoformat(),
            "context": record_context,
            "task": task,
            "request": {
                "questions": questions,
                "classes": list(class_criteria),
                "requestedEffort": effort,
                "defaultClass": default_class,
                "minConfidence": min_confidence,
                "decisionRoute": decision_route_id,
                "harness": harness,
            },
            "decision": decision_meta,
            "rawResponse": decision_result,
            "result": {
                "ok": ok,
                "class": payload["class"],
                "effort": chosen_effort,
                "route": payload["route"],
                "target": payload["target"],
            },
        },
        now=current_time,
    )
    return payload, ok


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
        if args.harness == "codexcloud":
            if route["provider"].startswith("codex_"):
                model, _ = board_t3(route)
                if not model:
                    continue
                remember(route)
                print(json.dumps({"route": route["id"], "provider": route["provider"], "model": model}))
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
    routes = load()
    clear_expired_limits(routes)
    for route in routes:
        name = route.get("model") or route.get("series")
        tags = []
        if "fixed_effort" in route:
            tags.append(route["fixed_effort"])
        if route.get("fast"):
            tags.append("fast")
        if tags:
            name += f" ({', '.join(tags)})"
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
            print(json.dumps({"route": route["id"], "launch": "api", "model": route["model"], **api_cfg, "endpoint": api_endpoint(api_cfg)}))
            return
        model = resolve(route, capabilities)
        if model:
            target = {"providerInstanceId": route["provider"], "model": model}
            options = {}
            if "fixed_effort" in route:
                option = T3_EFFORT[route["provider"].partition("_")[0]][0]
                options[option] = route["fixed_effort"]
            if route.get("fast"):
                if fast_opt := _select_capabilities_fast_option(route, model, capabilities):
                    options.update(fast_opt)
            if options:
                target["options"] = options
            remember(route)
            print(json.dumps({"route": route["id"], "launch": "delegate", "target": target}))
            return
    sys.exit(f"no usable route of the class {args.cls!r}")


def _bb_cli_path(args):
    if args.bb:
        return args.bb
    if args.bb_models:
        return None
    return os.environ.get("BB_CLI")


def cmd_resolve(args):
    bb = _bb_cli_path(args) if args.harness == "bb" else None
    if args.harness == "bb":
        payload, ok = build_bb_resolve_payload(
            args.cls,
            effort=args.effort,
            bb=bb,
            bb_models=args.bb_models,
            skip=args.skip,
            include_all=args.all,
        )
    else:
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
        label = "T3" if args.harness == "t3" else args.harness
        sys.exit(f"no usable {label} route of the class {args.cls!r}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_route(args):
    task = sys.stdin.read() if args.task == "-" else args.task
    if not task.strip():
        sys.exit("task description must not be empty")
    classes = [c.strip() for c in args.classes.split(",") if c.strip()] if args.classes else None
    if args.no_history:
        history_path = None
    elif args.history_file is not None:
        raw_history = args.history_file.strip()
        history_path = pathlib.Path(raw_history).expanduser() if raw_history else None
    else:
        history_path = _DEFAULT_HISTORY
    context = {
        "source": args.source,
        "parentThreadId": args.parent_thread_id,
        "title": args.title,
        "role": args.role,
    }
    bb = _bb_cli_path(args) if args.harness == "bb" else None
    payload, ok = build_route_payload(
        task,
        classes=classes,
        effort=args.effort,
        default_class=args.default_class,
        min_confidence=args.min_confidence,
        decision_route_id=args.decision_route,
        t3_dir=args.t3_dir,
        skip=args.skip,
        include_all=args.all,
        timeout=args.timeout,
        history_path=history_path,
        context=context,
        harness=args.harness,
        bb=bb,
        bb_models=args.bb_models,
    )
    if not ok:
        if args.all:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            sys.exit(1)
        label = "T3" if args.harness == "t3" else args.harness
        sys.exit(f"no usable {label} route of the class {payload['class']!r}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_history(args):
    history_path = pathlib.Path(args.history_file).expanduser() if args.history_file else None
    records = load_route_history(history_path, all_hosts=args.all_hosts)
    filtered = []
    for rec in records:
        res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
        ctx = rec.get("context") if isinstance(rec.get("context"), dict) else {}
        if args.cls and res.get("class") != args.cls:
            continue
        if args.source and ctx.get("source") != args.source:
            continue
        if args.host:
            host = ctx.get("host") or ""
            if args.host not in (host, _short_host(host)):
                continue
        filtered.append(rec)

    if args.summary:
        summary = summarize_route_history(filtered)
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return
        lat = summary["latencyMs"]
        print(f"total: {summary['total']}  fallbacks: {summary['fallbacks']} ({summary['fallbackRate'] * 100:.1f}%)  input_tokens: {summary['totalInputTokens']}")
        if lat["avg"] is not None:
            print(f"latency_ms: avg={lat['avg']} p50={lat['p50']} p95={lat['p95']}")
        for label, key in (
            ("class", "byClass"),
            ("effort", "byEffort"),
            ("decision_route", "byDecisionRoute"),
            ("source", "bySource"),
            ("host", "byHost"),
        ):
            items = sorted(summary[key].items(), key=lambda kv: (-kv[1], kv[0]))
            if items:
                formatted = ", ".join(f"{k}={v}" for k, v in items)
                print(f"{label}: {formatted}")
        return

    shown = filtered[-args.limit:] if args.limit > 0 else filtered
    if args.json:
        print(json.dumps(shown, ensure_ascii=False, indent=2))
        return
    for rec in shown:
        ts = str(rec.get("timestamp") or "")[:19].replace("T", " ")
        ctx = rec.get("context") if isinstance(rec.get("context"), dict) else {}
        dec = rec.get("decision") if isinstance(rec.get("decision"), dict) else {}
        res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
        host = _short_host(ctx.get("host"))
        src = ctx.get("source") or "-"
        cls = res.get("class") or "-"
        eff = res.get("effort") or "-"
        conf = dec.get("classConfidence")
        conf_s = f"{conf:.2f}" if isinstance(conf, (int, float)) else "-"
        fb_s = "!" if dec.get("fallback") else ""
        route = res.get("route") or "-"
        lat = dec.get("latencyMs")
        lat_s = f"{lat}ms" if isinstance(lat, (int, float)) else "-"
        label = ctx.get("title") or " ".join(str(rec.get("task") or "").split())
        if len(label) > 64:
            label = label[:61] + "..."
        print(f"{ts}  {host:7}  {src:11}  {cls}/{eff}({conf_s}){fb_s:1}  {route:20}  {lat_s:6}  {label}")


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

    clear_expired_limits(routes)
    save(routes)
    commit_routes(f"pick-model: prefer {args.target} ({','.join(updated_classes)})", no_sync=args.no_sync)
    resolve_cls = "opus" if "opus" in updated_classes else updated_classes[0]
    payload, ok = build_resolve_payload(resolve_cls, effort=args.effort, t3_dir=args.t3_dir)
    payload["updatedClasses"] = updated_classes
    if not ok:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        sys.exit(f"no usable T3 route of the class {resolve_cls!r}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def prompt_config():
    try:
        return tomllib.loads(PROMPT_CONFIG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def render_prompt(cls="opus", effort="medium", t3_dir=None, *, routes=None, now=None):
    current_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    route_list = load() if routes is None else routes
    gemini_routes = [r for r in route_list if r.get("provider") == "cwire_gemini"]
    gemini_notice = ""
    if gemini_routes and not any(usable(r, current_time) for r in gemini_routes):
        limited = []
        for route in gemini_routes:
            if route.get("status") != "limited":
                continue
            until = route.get("until", "")
            if not until:
                continue
            try:
                dt = _parse_until_utc(until)
            except ValueError:
                continue
            if dt is not None and dt > current_time:
                limited.append((dt, until))
        if limited:
            _, until = min(limited, key=lambda item: item[0])
            gemini_notice = (
                f" Currently unavailable: Gemini app quota is limited until {until};"
                " skip cwire gemini until reset."
            )
    config = prompt_config()
    advisor = [f"- {config['advisor'].strip()}{gemini_notice}"] if config.get("advisor") else []
    memory = config.get("memory", "shared notes")
    lines = [
        "### Automatic Delegation Routing Policy",
        "",
        "- As the user-facing interface model, proactively delegate implementation and other substantial work (multi-file edits, architecture, debugging, deep investigation, code review, or parallel subtasks) with `delegate_task` to save your own context and tokens. However, if delegating would consume more tokens overall than doing the task directly (for example, tiny local edits or brief serial checks), do it yourself.",
        "- Do not choose a model yourself for `delegate_task`: omit `target` (`providerInstanceId`, `model`, `options`) and skip `orchestrator_capabilities` unless the user explicitly names a model, provider, or reasoning setting. T3 Code automatically runs `pick-model route` (decision model) on `task` to choose the capability class, model, and reasoning effort.",
        "- Anti-recursion rule: if you are already running as a delegated child or subagent, execute the task directly and do not re-delegate unless your task explicitly instructs otherwise.",
        "- Child threads (`t3_thread_launch`): MUST use `t3_thread_launch` (not `delegate_task`) for expanded independent deliverables/PRs or cross-repo rollouts (2+ repos, 2-stage shared-lib -> downstream, multi-product deploys). Omit `modelSelection` unless the user names another model (inherits current model). Pass `notifyOnCompletion: true`; child summarizes and self-settles via `t3_thread_organize(action=\"settle\")` when clean.",
        "- Cross-provider specialist and media tools: any model can invoke tools it lacks natively. Call `delegate_task` (omitting `target`) for image generation (`image-gen`: Nano Banana or Codex), multimodal audio/video/PDF inspection (`media-inspect`), deep research (`deep-research`), and Office/PDF decks (`doc-office`). For voice/TTS, sound effects (SFX), music, audio transcription, audio mixing, or image post-processing, call the `media-tools` service via ContextForge MCP (`search_tools` / `call_tool`) or the `t3-media` CLI; see the `media-tools` skill for presets and browser Lyria/Flow workflows.",
        *advisor,
        f"- Switch route priority (`codex`, `claude`, `antigravity`, etc.) with `pick-model prefer <target>` (the route table `model-routes.toml` is the only place that names concrete models; never copy model names or versions into {memory}); do not change T3 Code thread, app, or scheduled-task model selections (`t3_thread_configure`, `settings.json`, `statev2.sqlite`) unless explicitly asked. Inspect candidates with `pick-model resolve`.",
        "",
        "### Completion and Writing Rules",
        "",
        "- Write only the current valid specification or ideal state in docs, code, PRs, and reports, without change history or narrative.",
        "- Before reporting completion, check once for in-scope leftovers and fix anything within your authority.",
        "- Do not use U+00B7, U+30FB, or U+2014 in replies or documents. Keep URLs clickable, not wrapped in inline code.",
    ]
    return "\n".join(lines)


def cmd_prompt(args):
    print(render_prompt(cls=args.cls, effort=args.effort, t3_dir=args.t3_dir))


def cmd_mark(args):
    provider = getattr(args, "provider", None)
    route_id = getattr(args, "id", None)
    status = getattr(args, "status", None)
    if provider is not None:
        if status is not None:
            sys.exit("mark --provider takes a single status argument")
        status = route_id
        route_id = None
        if not status:
            sys.exit("mark --provider needs a status")
    elif route_id is None or status is None:
        sys.exit("mark needs <id> <status> or --provider <provider> <status>")
    if status not in STATUSES:
        sys.exit(f"invalid status {status!r}; choose from {', '.join(STATUSES)}")
    if status == "limited" and not args.until:
        sys.exit("limited needs --until")
    if args.until:
        try:
            datetime.datetime.fromisoformat(args.until)
        except ValueError:
            sys.exit(f"invalid --until timestamp {args.until!r}")

    routes = load()
    if provider is not None:
        targets = [r for r in routes if r.get("provider") == provider]
        if not targets:
            sys.exit(f"no routes for provider {provider!r}")
    else:
        route = next((r for r in routes if r["id"] == route_id), None)
        if route is None:
            sys.exit(f"no route {route_id!r}")
        targets = [route]

    new_state = _mark_state(status, args.until, args.note)
    targets_changed = not all(_route_mark_state(route) == new_state for route in targets)
    cleared = clear_expired_limits(routes, skip_ids={route["id"] for route in targets})
    if not targets_changed and not cleared:
        return
    if targets_changed:
        new_until = args.until if status == "limited" else ""
        new_note = args.note if status != "available" else ""
        for route in targets:
            route["status"] = status
            route["until"] = new_until
            route["note"] = new_note
    save(routes)
    if targets_changed:
        if provider is not None:
            commit_routes(f"pick-model: mark provider {provider} {status}", no_sync=args.no_sync)
        else:
            commit_routes(f"pick-model: mark {route_id} {status}", no_sync=args.no_sync)
    else:
        commit_routes(f"pick-model: clear expired limits ({','.join(cleared)})", no_sync=args.no_sync)


def cmd_prune(args):
    routes = load()
    cleared = clear_expired_limits(routes)
    if cleared:
        save(routes)
        commit_routes(f"pick-model: clear expired limits ({','.join(cleared)})", no_sync=args.no_sync)
    print(json.dumps({"cleared": cleared}, ensure_ascii=False))


CLASS_INFO = {
    "fable": ("設計審査", "重要な設計判断や高度なレビュー"),
    "opus": ("開発", "複雑な実装や不具合の原因調査"),
    "sonnet": ("調査", "検索やコードの調査、中規模の編集"),
    "haiku": ("軽作業", "定型処理や小さな修正"),
    "write": ("執筆", "記事やドキュメントの作成"),
    "proofread": ("推敲", "文章の校正や読みやすさの確認"),
    "image-gen": ("画像生成", "Nano Banana や Codex による画像やイラストの生成"),
    "media-inspect": ("メディア解析", "音声や動画、PDF、表計算のマルチモーダル解析"),
    "deep-research": ("深掘り調査", "複数情報源の調査や比較レポートの作成"),
    "doc-office": ("資料作成", "PDF、スライド、表計算、可視化資料の作成"),
    "decision": ("判断", "依頼に適したクラスの選択"),
    "dots": ("個別作業", "Dots のサブエージェント向け設定"),
}


def resolve_for_ui(routes, t3_dir):
    result = {}
    for cls in dict.fromkeys(r["class"] for r in routes):
        members = [r for r in routes if r["class"] == cls]
        details = {}
        if any(r["launch"] == "delegate" for r in members):
            payload, _ = build_resolve_payload(cls, t3_dir=t3_dir, include_all=True, routes=members)
            for entry in payload["evaluated"]:
                target = entry.get("target", {})
                details[entry["route"]] = {
                    "usable": entry["usable"], "reason": entry["reason"],
                    "resolvedModel": target.get("model"), "options": target.get("options", {}),
                }
        else:
            now = datetime.datetime.now(datetime.timezone.utc)
            for route in members:
                ready = usable(route, now)
                details[route["id"]] = {
                    "usable": ready, "reason": "ready" if ready else route["status"],
                    "resolvedModel": route.get("model") or route.get("series"),
                    "options": {"effort": route["fixed_effort"]} if route.get("fixed_effort") else {},
                }
        first = next((key for key, info in details.items() if info["usable"]), None)
        primary = details.get(first, {})
        result[cls] = {"route": first, "resolvedModel": primary.get("resolvedModel"),
                       "options": primary.get("options", {}), "routes": details}
    return result


def routes_payload(t3_dir):
    raw = ROUTES.read_bytes()
    toml = raw.decode("utf-8")
    routes = tomllib.loads(toml)["route"]
    resolved = resolve_for_ui(routes, t3_dir)
    classes = []
    for cls in resolved:
        label, description = CLASS_INFO.get(cls, (cls, ""))
        classes.append({"id": cls, "label": label, "description": description})
    return {
        "routes": routes, "classes": classes, "resolved": resolved,
        "options": {"launches": LAUNCHES, "statuses": STATUSES,
                    "efforts": ["", "low", "medium", "high", "xhigh", "max", "persistent"]},
        "sha256": hashlib.sha256(raw).hexdigest(), "toml": toml,
    }


class RoutesServer(ThreadingHTTPServer):
    def __init__(self, address, *, t3_dir=None, no_sync=False):
        self.t3_dir = t3_dir
        self.no_sync = no_sync
        self.save_lock = threading.Lock()
        super().__init__(address, RoutesHandler)


class RoutesHandler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        html = isinstance(data, bytes)
        body = data if html else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path in ("/", "/index.html"):
            return self.reply(200, pathlib.Path(__file__).with_name("ui.html").read_bytes())
        if path == "/api/routes":
            try:
                return self.reply(200, routes_payload(self.server.t3_dir))
            except (ValueError, KeyError, OSError) as error:
                return self.reply(500, {"error": str(error)})
        self.reply(404, {"error": "Not found"})

    def same_site(self):
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        try:
            url = urllib.parse.urlsplit(origin)
            return (url.scheme in ("http", "https") and bool(url.netloc)
                    and url.netloc.lower() == self.headers.get("Host", "").lower())
        except ValueError:
            return False

    def do_POST(self):
        if not self.same_site():
            return self.reply(403, {"error": "Cross-site request denied"})
        path = self.path.partition("?")[0]
        if path not in ("/api/routes", "/api/preview"):
            return self.reply(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1024 * 1024:
                return self.reply(413, {"error": "Request exceeds 1 MiB"})
            if length <= 0:
                raise ValueError
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "Expected a JSON object"})
        try:
            with self.server.save_lock:
                status, payload = self.update(path, data)
        except (OSError, KeyError, ValueError) as error:
            return self.reply(500, {"error": str(error)})
        self.reply(status, payload)

    def update(self, path, data):
        raw = ROUTES.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if path == "/api/routes" and data.get("expectedSha256") != digest:
            return 409, {"error": "ファイルが更新されています。再読み込みしてください。", "currentSha256": digest}
        routes, errors = validate_routes(data.get("routes"))
        if errors:
            return 400, {"error": "入力内容を確認してください", "errors": errors}
        if path == "/api/preview":
            old = raw.decode("utf-8")
            new = render_routes(routes)
            diff = difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        "a/model-routes.toml", "b/model-routes.toml")
            return 200, {"toml": new, "diff": "".join(diff), "changed": old != new,
                         "resolved": resolve_for_ui(routes, self.server.t3_dir)}

        mode = data.get("mode", "commit_sync")
        if mode not in ("commit_sync", "commit_local", "save_only"):
            return 400, {"error": "Unknown save mode"}
        if mode == "commit_sync" and self.server.no_sync:
            mode = "commit_local"
        message = data.get("commitMessage", "")
        if not isinstance(message, str) or (message and not message.isprintable()):
            return 400, {"error": "Expected a single-line commit message"}
        save(routes)
        commit = {"committed": False, "output": "", "warnings": [], "error": None}
        if mode != "save_only":
            commit = commit_routes_result(message.strip() or "pick-model: update routes via web UI",
                                          no_sync=mode == "commit_local")
        return 200, {**routes_payload(self.server.t3_dir), "saved": True, "mode": mode, "commit": commit}


def cmd_serve(args):
    with RoutesServer((args.bind, args.port), t3_dir=args.t3_dir, no_sync=args.no_sync) as server:
        print(f"Serving pick-model at http://{args.bind}:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="edit routes in a local browser")
    serve.add_argument("--bind", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=18767)
    serve.add_argument("--t3-dir")
    serve.add_argument("--no-sync", action="store_true")
    serve.set_defaults(func=cmd_serve)
    sub.add_parser("list").set_defaults(func=cmd_list)
    pick = sub.add_parser("pick")
    pick.add_argument("cls", metavar="CLASS")
    pick.add_argument("--capabilities")
    pick.add_argument("--skip", action="append", default=[])
    pick.set_defaults(func=cmd_pick)
    resolve_cmd = sub.add_parser("resolve")
    resolve_cmd.add_argument("cls", metavar="CLASS", nargs="?", default="opus")
    resolve_cmd.add_argument("--effort", default="medium")
    resolve_cmd.add_argument("--harness", choices=("t3", "bb"), default="t3")
    resolve_cmd.add_argument("--bb", help="path to the bb CLI")
    resolve_cmd.add_argument("--bb-models", help="path to a bb provider models JSON catalog")
    resolve_cmd.add_argument("--t3-dir")
    resolve_cmd.add_argument("--skip", action="append", default=[])
    resolve_cmd.add_argument("--all", action="store_true")
    resolve_cmd.set_defaults(func=cmd_resolve)
    route_cmd = sub.add_parser("route")
    route_cmd.add_argument("task", metavar="TASK", help="task description (or '-' to read from stdin)")
    route_cmd.add_argument("--effort", choices=("low", "medium", "high"))
    route_cmd.add_argument("--classes", help="comma-separated subset of classes to consider")
    route_cmd.add_argument("--default-class", default="opus")
    route_cmd.add_argument("--min-confidence", type=float, default=0.55)
    route_cmd.add_argument("--decision-route", help="pin a specific decision route id")
    route_cmd.add_argument("--harness", choices=("t3", "bb"), default="t3")
    route_cmd.add_argument("--bb", help="path to the bb CLI")
    route_cmd.add_argument("--bb-models", help="path to a bb provider models JSON catalog")
    route_cmd.add_argument("--t3-dir")
    route_cmd.add_argument("--skip", action="append", default=[])
    route_cmd.add_argument("--all", action="store_true")
    route_cmd.add_argument("--timeout", type=float, default=15.0)
    route_cmd.add_argument("--source", default="cli", help="caller source label (e.g. t3code, agent-board, cli)")
    route_cmd.add_argument("--parent-thread-id", help="caller thread id for history context")
    route_cmd.add_argument("--title", help="task title for history context")
    route_cmd.add_argument("--role", help="task role for history context")
    route_cmd.add_argument("--history-file", help="append JSONL routing history to PATH (empty string disables)")
    route_cmd.add_argument("--no-history", action="store_true", help="do not append to routing history")
    route_cmd.set_defaults(func=cmd_route)
    history_cmd = sub.add_parser("history")
    history_cmd.add_argument("-n", "--limit", type=int, default=20, help="number of latest entries to display (0 for all)")
    history_cmd.add_argument("--summary", action="store_true", help="print aggregated routing statistics")
    history_cmd.add_argument("--class", dest="cls", help="filter by resolved capability class")
    history_cmd.add_argument("--source", help="filter by caller source")
    history_cmd.add_argument("--host", help="filter by host name (full or short)")
    history_cmd.add_argument("--all-hosts", action="store_true", help="sync and merge peer host history over SSH")
    history_cmd.add_argument("--json", action="store_true", help="output JSON")
    history_cmd.add_argument("--history-file", help="read local history from PATH")
    history_cmd.set_defaults(func=cmd_history)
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
    board.add_argument("--harness", choices=("t3", "bb", "claudecodeweb", "codexcloud"), required=True)
    board.add_argument("--bb")
    board.add_argument("--effort")
    board.add_argument("--skip-provider", action="append", default=[])
    board.set_defaults(func=cmd_board)
    mark = sub.add_parser("mark")
    mark.add_argument("id", nargs="?")
    mark.add_argument("status", nargs="?", metavar="STATUS")
    mark.add_argument("--provider", help="mark every route of this provider")
    mark.add_argument("--until", default="")
    mark.add_argument("--note", default="")
    mark.add_argument("--no-sync", action="store_true", help="commit locally without syncing")
    mark.set_defaults(func=cmd_mark)
    prune = sub.add_parser("prune", help="reset expired limited routes to available")
    prune.add_argument("--no-sync", action="store_true", help="commit locally without syncing")
    prune.set_defaults(func=cmd_prune)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
