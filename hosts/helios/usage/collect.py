import argparse
import base64
import contextlib
import datetime
import fcntl
import functools
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path

from board_tasks import count_tasks
from meters import monthly_period
from settings import SETTINGS, path_setting, setting


def now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def get(*args, timeout=25):
    return json.loads(subprocess.check_output(args, timeout=timeout))


def remaining(window):
    for key in ("used_percent", "utilization", "percent_used"):
        if key in window:
            return round(100 - float(window[key]), 2)
    raise ValueError("Missing usage percentage")


DOTS_CAPACITY = 6  # cwire.dots.queue/capacity
DOTS_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def xdg_dir(variable, fallback):
    path = Path(os.environ.get(variable, ""))
    return path if path.is_absolute() else Path.home() / fallback


def lock_held(path):
    # Java's FileChannel locks are POSIX record locks, which flock(2) does not see.
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return True
    finally:
        os.close(fd)  # Closing also releases the lock.
    return False


def dots_status():
    """Return what `cwire dots status` prints, without starting a JVM for a local queue."""
    config = None
    try:
        config = json.loads((xdg_dir("XDG_CONFIG_HOME", ".config") / "cwire/dots-queue.json").read_text())
    except (OSError, ValueError):
        pass
    profile = config.get("Profile") if isinstance(config, dict) and config.get("Host") is None else None
    if not isinstance(profile, str) or not DOTS_PROFILE.fullmatch(profile):
        # cwire reads a remote queue over SSH and reports an invalid config itself.
        return get("cwire", "dots", "status")
    root = xdg_dir("XDG_DATA_HOME", ".local/share") / "cwire/dots" / profile / "queue"
    try:
        jobs = json.loads((root / "active.json").read_text())
    except FileNotFoundError:
        jobs = []
    if not isinstance(jobs, list):
        raise ValueError("Invalid Dots queue")
    return {
        "Capacity": DOTS_CAPACITY,
        "WorkerRunning": lock_held(root / "worker.lock"),
        "Jobs": [{key: value for key, value in job.items() if key not in ("Text", "Token", "DotId")}
                 for job in jobs],
    }


GITHUB_TOKEN_LOCK = threading.Lock()


@functools.cache
def github_token():
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        token = subprocess.check_output(["gh", "auth", "token"], timeout=5, text=True).strip()
    if not token:
        raise ValueError("Missing GitHub token")
    return token


def gist_json(gist, filename):
    with GITHUB_TOKEN_LOCK:
        token = github_token()
    file = api_json(f"https://api.github.com/gists/{gist}", token)["files"][filename]
    if file.get("truncated"):
        return api_json(file["raw_url"])
    return json.loads(file["content"])


def read(name, gist):
    if name == "dots":
        queue = dots_status()
        return {
            "time": now(),
            "capacity": int(queue["Capacity"]),
            "jobs": len(queue["Jobs"]),
            "running": queue["WorkerRunning"],
        }

    data = gist_json(gist, f"{name}-usage.json")
    week = data.get("weekly") or data["seven_day"]
    period = int(week.get("window_seconds") or 604800)
    if period <= 0:
        raise ValueError("Invalid usage period")
    item = {
        "time": data["updated_at"],
        "left": remaining(week),
        "reset": week["resets_at"],
        "period": period * 1000,
    }
    if short := data.get("five_hour"):
        item.update(short=remaining(short), shortReset=short["resets_at"])
    if name == "muse" and (tokens := data.get("additional_tokens")):
        item["tokens"] = int(tokens["tokens_left"])
    if name == "devin":
        item["end"] = data.get("plan_end")
    return item


def ms(text):
    return int(datetime.datetime.fromisoformat(text).timestamp() * 1000)


BOARD_HISTORY_PATH = Path.home() / ".local/share/board-history/history.json"
BOARD_GIST_ID = setting("gists", "board")


def _recorded_board(path):
    try:
        item = json.loads(Path(path).read_text())
        last = ms(item["time"])
        samples = {}
        for at, open_count, running_count in item["boardHistory"]:
            stamp = datetime.datetime.fromtimestamp(at / 1000, datetime.UTC).isoformat()
            samples[at] = (at, open_count, running_count, 0, stamp)
        samples[last] = (last, item["open"], item["running"], item["blocked"], item["time"])
        return samples
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


def fetch_board(history_path=BOARD_HISTORY_PATH, count=count_tasks, meter_path=None):
    recorded = _recorded_board(meter_path) if meter_path else {}
    try:
        data = json.loads(Path(history_path).read_text())
        field = "points"
    except json.JSONDecodeError:
        # board-history rewrites its file in place, so a frequent reader can see half of it.
        if not recorded:
            raise
        data, field = {"points": []}, "points"
    except FileNotFoundError:
        data = {"history": []}
        if BOARD_GIST_ID:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                data = get("gh", "gist", "view", BOARD_GIST_ID, "--raw", "--filename", "board-history.json")
        field = "history"
    points = data.get(field) if isinstance(data, dict) else None
    if not isinstance(points, list):
        raise ValueError("Invalid board history")

    samples = {}
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get("at"), str):
            raise ValueError("Invalid board timestamp")
        stamp = point["at"]
        counts = point.get("o"), point.get("r"), point.get("b", 0)
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError("Invalid board counts")
        at = ms(stamp)
        samples[at] = (at, *counts, stamp)
    samples = {**recorded, **samples}

    try:
        if count:
            waiting, ready, claimed, blocked = map(count, ("waiting", "ready", "claimed", "blocked"))
            stamp = now()
            at = ms(stamp)
            samples[at] = (at, waiting + ready, claimed, blocked, stamp)
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        pass  # Keep the latest complete snapshot if any state query failed.
    if not samples:
        raise ValueError("Empty board history")
    ordered = sorted(samples.values())
    at, open_count, running_count, blocked_count, stamp = ordered[-1]
    cutoff = at - 2 * 86400000
    first = next(i for i, row in enumerate(ordered) if row[0] >= cutoff)
    rows = [list(row[:3]) for row in ordered[max(0, first - 1):]]
    return {"board": dict(time=stamp, reset=None, period=86400000, open=open_count,
                          running=running_count, blocked=blocked_count, boardHistory=rows)}


T3_DB_PATH = Path.home() / ".t3/userdata/statev2.sqlite"
T3_ACTIVE_RUN_STATUSES = ("running", "starting", "preparing", "queued", "waiting")
T3_QUERY = """
WITH active_threads AS (
  SELECT t.thread_id,
         CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.snoozedUntil') END AS snoozed_until
  FROM orchestration_v2_projection_threads t
  WHERE t.deleted_at IS NULL
    AND t.archived_at IS NULL
    AND COALESCE(CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.settledOverride') END, '') <> 'settled'
    AND COALESCE(CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.lineage.relationshipToParent') END, '') <> 'subagent'
    AND COALESCE(CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.lineage.sideChat') END, 0) <> 1
    AND (CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.lineage.parentThreadId') END) IS NULL
)
SELECT a.thread_id,
       a.snoozed_until,
       CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.delegatedFrom') IS NOT NULL ELSE 0 END AS is_delegated,
       (SELECT r.status FROM orchestration_v2_projection_runs r
        WHERE r.thread_id = a.thread_id
        ORDER BY r.ordinal DESC LIMIT 1) AS last_run,
       EXISTS(SELECT 1 FROM orchestration_v2_projection_runtime_requests rq
              WHERE rq.thread_id = a.thread_id AND rq.status = 'pending') AS has_pending_req,
       EXISTS(SELECT 1 FROM orchestration_v2_projection_subagents sa
              WHERE sa.thread_id = a.thread_id
                AND sa.status IN ('running', 'queued', 'starting', 'preparing')) AS has_active_sub,
       EXISTS(SELECT 1 FROM orchestration_v2_projection_subagents sa
              JOIN orchestration_v2_projection_runtime_requests rq
                ON rq.thread_id = sa.child_thread_id AND rq.status = 'pending'
              WHERE sa.thread_id = a.thread_id) AS has_sub_req,
       EXISTS(SELECT 1 FROM orchestration_v2_projection_provider_threads pt
              WHERE pt.thread_id = a.thread_id
                AND json_valid(pt.payload_json)
                AND json_array_length(pt.payload_json, '$.pendingBackgroundTasks') > 0) AS has_bg,
        CASE WHEN json_valid(t.payload_json) THEN json_extract(t.payload_json, '$.lastVisitedAt') END AS last_visited,
        (SELECT r.completed_at FROM orchestration_v2_projection_runs r
         WHERE r.thread_id = a.thread_id
         ORDER BY r.ordinal DESC LIMIT 1) AS completed_at
FROM active_threads a
JOIN orchestration_v2_projection_threads t ON t.thread_id = a.thread_id
"""


def _recorded_t3(path):
    try:
        item = json.loads(Path(path).read_text())
        samples = {}
        for row in item.get("t3History", []):
            if len(row) == 3:
                at, running, done = row
                waiting = 0
            else:
                at, running, waiting, done = row
            if any(type(value) is not int for value in (at, running, waiting, done)):
                raise ValueError("Invalid T3 history")
            samples[at] = [at, running, waiting, done]
        last = ms(item["time"])
        samples[last] = [last, item["running"], item.get("waiting", 0), item["done"]]
        return samples
    except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        return {}


def _parse_ts(val):
    try:
        return ms(val)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _count_t3_rows(rows, at):
    running = waiting = done = 0
    for row in rows:
        (_, snoozed_until, is_delegated, last_run, has_pending_req,
         has_active_sub, has_sub_req, has_bg) = row[:8]
        if is_delegated:
            continue
        needs_user = bool(has_pending_req or has_sub_req)
        if snoozed_until is not None and not needs_user:
            try:
                snoozed = ms(snoozed_until) > at
            except (ValueError, TypeError, OverflowError):
                snoozed = False
            if snoozed:
                continue
        if needs_user:
            waiting += 1
        elif last_run in T3_ACTIVE_RUN_STATUSES or has_active_sub or has_bg:
            running += 1
        elif last_run is not None:
            last_visited = row[8] if len(row) > 8 else None
            completed_at = row[9] if len(row) > 9 else None
            comp_ms = _parse_ts(completed_at)
            visit_ms = _parse_ts(last_visited)
            # Matches Sidebar.logic.ts hasUnseenCompletion and hasUnseenFailure.
            unseen_completion = (comp_ms is not None and last_visited is not None
                                 and (visit_ms is None or comp_ms > visit_ms))
            unseen_failure = (last_run == "failed"
                              and (visit_ms is None or comp_ms is None or comp_ms > visit_ms))
            if unseen_completion or unseen_failure:
                waiting += 1
            else:
                done += 1
    return running, waiting, done


def _query_t3_local(db_path):
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(db_path)
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        conn.execute("PRAGMA query_only = ON")
        return conn.execute(T3_QUERY).fetchall()
    finally:
        if conn is not None:
            conn.close()


def _query_t3_eos():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    options = (
        "ControlMaster=auto", f"ControlPath={runtime}/sysmon-eos-%r@%h:%p", "ControlPersist=120",
        "ConnectTimeout=5", "BatchMode=yes", "ServerAliveInterval=15", "ServerAliveCountMax=3",
    )
    # The remote script opens its own T3 database strictly read-only and prints
    # the rows, so nothing but the command line ever crosses the connection.
    script = f"""
import json, sqlite3
from pathlib import Path
conn = None
try:
    conn = sqlite3.connect(f"file:{{Path.home() / '.t3/userdata/statev2.sqlite'}}?mode=ro", uri=True, timeout=2.0)
    conn.execute("PRAGMA query_only = ON")
    rows = conn.execute({T3_QUERY!r}).fetchall()
finally:
    if conn is not None:
        conn.close()
print(json.dumps(rows))
"""
    command = ["ssh", *(arg for option in options for arg in ("-o", option)), SYSMON_EOS,
               "python3", "-c", shlex.quote(script)]
    # The persistent master would hold an inherited stderr pipe open.
    output = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=8, check=True, text=True).stdout
    rows = json.loads(output)
    if not isinstance(rows, list):
        raise ValueError("Invalid T3 rows from Eos")
    return rows


def _previous_t3_eos(meter_path):
    try:
        counts = json.loads(Path(meter_path).read_text())["eos"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(counts, list) or not all(type(count) is int and count >= 0 for count in counts):
        return None
    if len(counts) == 2:
        return [counts[0], 0, counts[1]]
    if len(counts) == 3:
        return counts
    return None


class EosRows:
    def __init__(self):
        self.due = 0
        self.rows = None

    def __call__(self):
        now = time.monotonic()
        if now >= self.due:
            self.due = now + 60
            self.rows = None
            self.rows = _query_t3_eos()
        if self.rows is None:
            raise OSError("Eos offline")
        return self.rows


_eos_rows = EosRows()


def fetch_t3_threads(db_path=T3_DB_PATH, meter_path=None, now_iso=None, read_eos_rows=None):
    stamp = now_iso if now_iso is not None else now()
    at = ms(stamp)
    helios_running, helios_waiting, helios_done = _count_t3_rows(_query_t3_local(db_path), at)

    eos_offline = False
    try:
        eos_rows = (read_eos_rows or _eos_rows)()
        eos_running, eos_waiting, eos_done = _count_t3_rows(eos_rows, at)
    except FETCH_ERRORS:
        # Eos being unreachable must not fail the Helios reading.
        counts = _previous_t3_eos(meter_path) if meter_path else None
        eos_running, eos_waiting, eos_done = counts if counts is not None else (0, 0, 0)
        eos_offline = True
    running = helios_running + eos_running
    waiting = helios_waiting + eos_waiting
    done = helios_done + eos_done

    samples = _recorded_t3(meter_path) if meter_path else {}
    samples[at] = [at, running, waiting, done]
    previous = [row for row in sorted(samples.values(), key=lambda row: row[0]) if row[0] < at]
    cutoff = at - 86400000
    first = next((i for i, row in enumerate(previous) if row[0] >= cutoff), len(previous))
    history = [list(row) for row in previous[max(0, first - 1):]]
    history.append([at, running, waiting, done])
    item = {
        "time": stamp,
        "period": 86400000,
        "running": running,
        "waiting": waiting,
        "done": done,
        "helios": [helios_running, helios_waiting, helios_done],
        "eos": [eos_running, eos_waiting, eos_done],
        "t3History": history,
    }
    if eos_offline:
        item["eosOffline"] = True
    return {"t3Threads": item}


PICK_MODEL_STATE_DIR = Path.home() / ".local/state/pick-model"
PICK_PROVIDER_KEYS = ("claude", "codex", "boundless", "gemini", "other")
PICK_CLASS_KEYS = ("fable", "opus", "sonnet", "haiku", "write", "other")
PICK_CLASS_ALIASES = {"proofread": "write"}


def _route_event(line):
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict):
        return None
    result = entry.get("result")
    if not isinstance(result, dict) or result.get("ok") is not True:
        return None
    route = result.get("route")
    if not isinstance(route, str) or not route:
        return None
    if not isinstance(result.get("class"), str) or not result["class"]:
        return None
    try:
        ev_ms = ms(entry["timestamp"])
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    raw_prov = route.split("-", 1)[1].lower() if "-" in route else route.lower()
    prov = raw_prov if raw_prov in PICK_PROVIDER_KEYS[:-1] else "other"
    raw_cls = str(result.get("class") or "").lower()
    cls = PICK_CLASS_ALIASES.get(raw_cls, raw_cls)
    cls = cls if cls in PICK_CLASS_KEYS[:-1] else "other"
    p, c = PICK_PROVIDER_KEYS.index(prov), PICK_CLASS_KEYS.index(cls)
    decision = entry.get("decision")
    return ev_ms, route, p, c, isinstance(decision, dict) and bool(decision.get("fallback"))


class RouteTail:
    """Keep only widget fields and retry unfinished JSONL lines on the next tick."""

    def __init__(self):
        self.identity = None
        self.offset = 0
        self.anchor = b""
        self.events = []
        self.start = 0

    def read(self, path, start):
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            # A truncate and rewrite can grow beyond the previous offset.
            stream.seek(self.offset - len(self.anchor))
            if (identity != self.identity or start < self.start or stat.st_size < self.offset
                    or stream.read(len(self.anchor)) != self.anchor):
                stream.seek(0)
                self.events.clear()
                self.identity = identity
                self.offset = 0
                self.anchor = b""
            if start != self.start:
                self.events = [event for event in self.events if event[0] >= start]
                self.start = start
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                event = _route_event(line)
                if event and event[0] >= start:
                    self.events.append(event)
                self.offset = stream.tell()
                self.anchor = line[-128:]
        return self.events


@functools.lru_cache(maxsize=64)
def _route_tail(path):
    return RouteTail()


def fetch_pick_model(state_dir=PICK_MODEL_STATE_DIR, now_iso=None):
    """Count pick-model routing decisions from Helios and its peers, bucketed
    into the last 24 whole UTC hours."""
    root = Path(state_dir)
    paths = []
    history = root / "route-history.jsonl"
    if history.is_file():
        paths.append(history)
    peers = root / "peers"
    if peers.is_dir():
        paths.extend(sorted(peers.glob("*.jsonl")))

    stamp = now_iso if now_iso is not None else now()
    at = ms(stamp)
    end_hour = (at // 3600000) * 3600000
    start_hour = end_hour - 23 * 3600000
    provider_bins = [[start_hour + i * 3600000, *([0] * len(PICK_PROVIDER_KEYS))] for i in range(24)]
    class_bins = [[start_hour + i * 3600000, *([0] * len(PICK_CLASS_KEYS))] for i in range(24)]
    total = recent_total = fallback = 0
    provider_totals = [0] * len(PICK_PROVIDER_KEYS)
    provider_recent = [0] * len(PICK_PROVIDER_KEYS)
    class_totals = [0] * len(PICK_CLASS_KEYS)
    class_recent = [0] * len(PICK_CLASS_KEYS)
    route_counts = Counter()
    recent_route_counts = Counter()

    # Rotation timestamps are UTC. Older segments cannot affect this window.
    cutoff = datetime.datetime.fromtimestamp(start_hour / 1000, datetime.timezone.utc)
    for segment in root.glob("route-history.*.jsonl"):
        if segment.stem.split(".")[-1] >= cutoff.strftime("%Y%m%dT%H%M%S"):
            paths.append(segment)
    if not paths:
        raise FileNotFoundError(root)
    for path in paths:
        try:
            events = _route_tail(path).read(path, start_hour)
        except OSError:
            continue
        for ev_ms, route, p, c, used_fallback in events:
            if not start_hour <= ev_ms <= at:
                continue
            idx = min(23, (ev_ms - start_hour) // 3600000)
            provider_bins[idx][p + 1] += 1
            class_bins[idx][c + 1] += 1
            provider_totals[p] += 1
            class_totals[c] += 1
            route_counts[route] += 1
            total += 1
            if used_fallback:
                fallback += 1
            if at - 3600000 <= ev_ms <= at:
                recent_total += 1
                provider_recent[p] += 1
                class_recent[c] += 1
                recent_route_counts[route] += 1

    top_routes = [[route, count] for route, count
                  in sorted(route_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]]
    recent_routes = [[route, count] for route, count
                     in sorted(recent_route_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
    return {
        "pickModelProvider": {
            "time": stamp,
            "period": 86400000,
            "total": total,
            "recentTotal": recent_total,
            "fallback": fallback,
            "keys": list(PICK_PROVIDER_KEYS),
            "totals": provider_totals,
            "recentTotals": provider_recent,
            "topRoutes": top_routes,
            "recentRoutes": recent_routes,
            "pickHistory": provider_bins,
        },
        "pickModelClass": {
            "time": stamp,
            "period": 86400000,
            "total": total,
            "recentTotal": recent_total,
            "fallback": fallback,
            "keys": list(PICK_CLASS_KEYS),
            "totals": class_totals,
            "recentTotals": class_recent,
            "topRoutes": top_routes,
            "recentRoutes": recent_routes,
            "pickHistory": class_bins,
        },
    }


SYSMON_LATEST_PATH = Path.home() / ".local/share/sysmon/latest.json"
SYSMON_GIST_ID = setting("gists", "sysmon")
SYSMON_KEYS = ("eosMem", "eosCpu", "heliosMem", "heliosCpu")


def fetch_sysmon(latest_path=SYSMON_LATEST_PATH):
    try:
        data = json.loads(latest_path.read_text())
    except FileNotFoundError:
        if not SYSMON_GIST_ID:
            raise
        data = get("gh", "gist", "view", SYSMON_GIST_ID, "--raw", "--filename", "sysmon.json")
    if not isinstance(data, dict) or not isinstance(data.get("updated_at"), str):
        raise ValueError("Invalid sysmon timestamp")
    at = ms(data["updated_at"])
    hosts = data.get("hosts")
    if not isinstance(hosts, dict):
        raise ValueError("Invalid sysmon hosts")

    def headroom(value):
        used = float(value)
        if not math.isfinite(used) or not 0 <= used <= 100:
            raise ValueError("Invalid sysmon percentage")
        return round(100 - used, 2)

    samples = {}
    for host in ("eos", "helios"):
        entry = hosts.get(host)
        for field, suffix in (("mem", "Mem"), ("cpu", "Cpu")):
            key = host + suffix
            if not isinstance(entry, dict) or not entry.get("online"):
                samples[key] = {"offline": True}
                continue
            used = float(entry[field])
            left = headroom(used)
            values = entry.get(f"{field}_hist") or [used]
            if not isinstance(values, list):
                raise ValueError("Invalid sysmon history")
            history = [
                [at - (len(values) - 1 - i) * 60000, headroom(value), None]
                for i, value in enumerate(values)
            ][-60:]
            history[-1][1] = left
            samples[key] = dict(time=data["updated_at"], reset=None, period=3600000,
                                left=left, usedPercent=round(used, 1), history=history)
    return samples


def record(items, key, sample):
    # Each row keeps the reset collected with it, so past rows keep their cycle.
    at = ms(sample["time"])
    cutoff = at - 2 * sample["period"]
    # Keep the measured plan percentage or USD amount, including cents.
    # A rounded percentage of credit left cannot recover the original charge.
    if "balance" in sample and "left" not in sample:
        field, value = "balanceHistory", "balance"
    elif "spent" in sample:
        field, value = "spentHistory", "spent"
    elif "rate" in sample:
        field, value = "rateHistory", "rate"
    elif "used" in sample:
        field, value = "usageHistory", "used"
    else:
        field, value = "history", "left"
    points = items.get(key, {}).get(field, [])
    if points and points[-1][0] > at:
        return
    sample[field] = [row for row in points if cutoff <= row[0] < at]
    reset = ms(sample["reset"]) if sample.get("reset") else None
    sample[field].append([at, sample[value], reset])
    items[key] = sample


def api_json(url, key=None, body=None, headers=None):
    request = urllib.request.Request(url)
    if body is not None:
        request.data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    if key:
        request.add_unredirected_header("Authorization", f"Bearer {key}")
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    with urllib.request.urlopen(request, timeout=18) as response:
        return json.load(response)


GCP_SA_PATH = path_setting("gcp", "service_account", "~/.config/gcp/pick-model-decision-sa.json")
GCP_DATASET = setting("gcp", "dataset", "billing_export")
GCP_TABLE = setting("gcp", "table")
GCP_LOCATION = setting("gcp", "location", "US")
GCP_INTERVAL_SECONDS = 55 * 60
GCP_CREDIT_GRANT_JPY = float(setting("gcp", "credit_grant_jpy", 1))
GCP_CREDIT_START = setting("gcp", "credit_start", "1970-01-01T00:00:00Z")
GCP_CREDIT_RESET = setting("gcp", "credit_reset", "1970-01-31T00:00:00Z")
GCP_CREDIT_PERIOD = ms(GCP_CREDIT_RESET) - ms(GCP_CREDIT_START)


# Same stdlib RS256 signer as pkgs/pick-model (no openssl in the refresh service).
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


ASC_ENV_PATH = path_setting("app_store_connect", "env_file", "~/.config/app-store-connect/eas.env")
ASC_KEY_DIR = setting("app_store_connect", "key_dir", "~/.config/app-store-connect/keys")
ASC_API = "https://api.appstoreconnect.apple.com/v1"
_P256_P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_P256_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_P256_G = (
    0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
    0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5,
)


def _parse_pkcs8_ec(pem_text):
    def read(buf, pos, expected):
        tag, value, end = _asn1_read(buf, pos)
        if tag != expected or end > len(buf):
            raise ValueError("Invalid EC private key")
        return value, end

    b64 = "".join(line.strip() for line in pem_text.splitlines() if not line.strip().startswith("-----"))
    seq, _ = read(base64.b64decode(b64, validate=True), 0, 0x30)
    version, pos = read(seq, 0, 2)
    curve = bytes.fromhex("06082a8648ce3d030107")
    if version == bytes([0]):  # PKCS#8 wraps a SEC1 ECPrivateKey.
        algorithm, pos = read(seq, pos, 0x30)
        if algorithm != bytes.fromhex("06072a8648ce3d0201") + curve:
            raise ValueError("Expected P-256 key")
        wrapped, _ = read(seq, pos, 4)
        seq, _ = read(wrapped, 0, 0x30)
        version, pos = read(seq, 0, 2)
    scalar, pos = read(seq, pos, 4)
    if pos < len(seq) and seq[pos] == 0xa0 and read(seq, pos, 0xa0)[0] != curve:
        raise ValueError("Expected P-256 key")
    d = int.from_bytes(scalar, "big")
    if version != bytes([1]) or len(scalar) != 32 or not 0 < d < _P256_N:
        raise ValueError("Invalid P-256 private key")
    return d


def _p256_add(a, b):
    if a is None or b is None:
        return b if a is None else a
    p = _P256_P
    x, y = a
    u, v = b
    if x == u:
        if (y + v) % p == 0:
            return None
        slope = (3 * x * x - 3) * pow(2 * y, -1, p) % p
    else:
        slope = (v - y) * pow(u - x, -1, p) % p
    rx = (slope * slope - x - u) % p
    return rx, (slope * (x - rx) - y) % p


def _p256_mul(k, point=_P256_G):
    result = None
    while k:
        if k & 1:
            result = _p256_add(result, point)
        point = _p256_add(point, point)
        k >>= 1
    return result


def _es256_sign(pem_text, message):
    d = _parse_pkcs8_ec(pem_text)
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    n = _P256_N
    while True:
        k = secrets.randbelow(n - 1) + 1
        r = _p256_mul(k)[0] % n
        s = pow(k, -1, n) * (z + r * d) % n
        if r and s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def asc_access_token(env_path=ASC_ENV_PATH):
    env = {}
    for line in Path(env_path).read_text().splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key.strip().startswith("EXPO_ASC_"):
            env[key.strip()] = value.strip().strip("'\"")
    key_id = env["EXPO_ASC_KEY_ID"]
    configured = env.get("EXPO_ASC_API_KEY_PATH")
    if configured:
        path = Path(configured.replace("$HOME/", "~/").replace("${HOME}/", "~/")).expanduser()
    else:
        path = Path(ASC_KEY_DIR).expanduser() / f"AuthKey_{key_id}.p8"
    issued = int(time.time())
    header = _b64url(json.dumps({"alg": "ES256", "kid": key_id, "typ": "JWT"}).encode())
    claims = _b64url(json.dumps({
        "iss": env["EXPO_ASC_ISSUER_ID"], "iat": issued, "exp": issued + 900, "aud": "appstoreconnect-v1",
    }).encode())
    message = f"{header}.{claims}"
    signature = _es256_sign(path.read_text(), message.encode())
    return f"{message}.{_b64url(signature)}"


def _asc_rows(token, path, pages):
    url = ASC_API + path
    for _ in range(pages):
        if not url.startswith(ASC_API + "/"):
            raise ValueError("Unexpected App Store Connect pagination URL")
        page = api_json(url, token)
        yield from page["data"]
        url = page.get("links", {}).get("next")
        if not url:
            break


def _xcode_cache(path, current):
    cache = {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return cache, True
    if not isinstance(data, dict):
        return cache, True
    cutoff = current - datetime.timedelta(days=40)
    for key, entry in data.items():
        try:
            seconds = entry["seconds"]
            if (datetime.datetime.fromisoformat(entry["started"]) >= cutoff
                    and math.isfinite(seconds) and seconds >= 0):
                cache[key] = entry
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return cache, len(cache) != len(data)


def fetch_xcode_cloud(output, env_path=ASC_ENV_PATH, limit_hours=25.0):
    stamp = now()
    reset, period = calendar_month(stamp)
    parse = datetime.datetime.fromisoformat
    current = parse(stamp)
    month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    path = output.parent / "xcode-cloud-cache.json"
    cache, changed = _xcode_cache(path, current)
    token = asc_access_token(env_path)
    total_seconds = 0.0
    runs = 0
    for product in _asc_rows(token, "/ciProducts?limit=200", 10):
        builds = f"/ciProducts/{product['id']}/buildRuns?sort=-number&limit=50"
        for run in _asc_rows(token, builds, 20):
            run_id = run["id"]
            attrs = run["attributes"]
            complete = attrs.get("executionProgress") == "COMPLETE"
            started = attrs.get("startedDate")
            finished = attrs.get("finishedDate")
            boundary = finished or (complete and (started or attrs.get("createdDate")))
            if boundary and parse(boundary) < month_start:
                break
            this_month = started and parse(started) >= month_start
            cacheable = complete and this_month
            if cacheable and run_id in cache:
                sec = cache[run_id]["seconds"]
            else:
                sec = 0.0
                for row in _asc_rows(token, f"/ciBuildRuns/{run_id}/actions?limit=200", 5):
                    action = row["attributes"]
                    if not action.get("startedDate"):
                        continue
                    start = max(parse(action["startedDate"]), month_start)
                    end = parse(action["finishedDate"]) if action.get("finishedDate") else current
                    sec += max(0.0, (end - start).total_seconds())
                if cacheable:
                    cache[run_id] = {"started": started, "seconds": round(sec, 2)}
                    changed = True
            total_seconds += sec
            if this_month or sec > 0:
                runs += 1
    if changed:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(path)
    used_hours = round(total_seconds / 3600, 2)
    left = round(max(0.0, min(100.0, 100.0 * (limit_hours - used_hours) / limit_hours)), 2)
    return {"xcodeCloud": dict(
        time=stamp, reset=reset, period=period, left=left,
        usedHours=used_hours, limitHours=float(limit_hours), runs=runs,
    )}


EAS_TOKEN_PATH = path_setting("expo", "token_file", "~/.config/expo/token")
EAS_GRAPHQL_URL = "https://api.expo.dev/graphql"
EAS_USER_AGENT = "llm-usage/1.0"
EAS_ACCOUNT_NAME = setting("expo", "account")
EAS_IOS_BUILD_LIMIT = 15.0
EAS_USAGE_QUERY = """
query ExpoBuildUsage($accountName: String!, $date: DateTime!) {
  account {
    byName(accountName: $accountName) {
      usageMetrics {
        byBillingPeriod(date: $date, service: BUILDS) {
          billingPeriod { start end }
          planMetrics { serviceMetric value limit }
          overageMetrics {
            serviceMetric
            value
            metadata {
              ... on AccountUsageEASBuildMetadata { waiverType }
            }
          }
        }
      }
      appsPaginated(first: 50) {
        edges {
          node {
            slug
            builds(offset: 0, limit: 50) {
              platform
              status
              createdAt
            }
          }
        }
      }
    }
  }
}
"""


def fetch_eas_build(token_path=EAS_TOKEN_PATH, account_name=EAS_ACCOUNT_NAME,
                    limit_ios=EAS_IOS_BUILD_LIMIT):
    token = Path(token_path).read_text().strip()
    if not token:
        raise ValueError("Missing Expo token")
    stamp = now()
    date = datetime.datetime.fromisoformat(stamp).astimezone(datetime.UTC).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")
    data = api_json(
        EAS_GRAPHQL_URL,
        token,
        body={"query": EAS_USAGE_QUERY, "variables": {"accountName": account_name, "date": date}},
        headers={"User-Agent": EAS_USER_AGENT},
    )
    if not isinstance(data, dict) or data.get("errors"):
        raise ValueError("Expo GraphQL error")
    try:
        account = data["data"]["account"]["byName"]
        metrics = account["usageMetrics"]["byBillingPeriod"]
        billing = metrics["billingPeriod"]
        start_ms, end_ms = ms(billing["start"]), ms(billing["end"])
        period = end_ms - start_ms
        if period <= 0:
            raise ValueError("Invalid Expo billing period")
        plan = next(
            (row for row in metrics["planMetrics"] if row.get("serviceMetric") == "BUILDS"),
            None,
        )
        if plan is None:
            raise ValueError("Missing Expo build metric")
        used_total = float(plan["value"])
        limit_total = float(plan["limit"])
        if not (math.isfinite(used_total) and math.isfinite(limit_total)
                and used_total >= 0 and limit_total > 0):
            raise ValueError("Invalid Expo build metric")
        if not (isinstance(limit_ios, (int, float)) and math.isfinite(limit_ios) and limit_ios > 0):
            raise ValueError("Invalid Expo iOS build limit")
        waived = 0.0
        for row in metrics.get("overageMetrics") or []:
            metadata = row.get("metadata") or {}
            waiver = metadata.get("waiverType") or row.get("waiverType")
            if row.get("serviceMetric") == "BUILDS" and waiver:
                waived += float(row.get("value") or 0)
        used_ios = 0
        for edge in (account.get("appsPaginated") or {}).get("edges") or []:
            node = (edge or {}).get("node") or {}
            for build in node.get("builds") or []:
                if build.get("platform") != "IOS" or build.get("status") != "FINISHED":
                    continue
                created = build.get("createdAt")
                if created and start_ms <= ms(created) < end_ms:
                    used_ios += 1
        used_ios = min(used_ios, used_total)
        left_ios = round(max(0.0, min(100.0, 100.0 * (float(limit_ios) - used_ios) / float(limit_ios))), 2)
        left_total = round(max(0.0, min(100.0, 100.0 * (limit_total - used_total) / limit_total)), 2)
        reset = billing["end"]
        common = dict(time=stamp, reset=reset, period=period)
        return {
            "easBuildIos": dict(
                **common, left=left_ios, usedIos=used_ios, limitIos=float(limit_ios),
                usedTotal=used_total, limitTotal=limit_total,
            ),
            "easBuildTotal": dict(
                **common, left=left_total, usedTotal=used_total, limitTotal=limit_total, waived=waived,
            ),
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("Invalid Expo usage response") from exc


def gcp_access_token(sa_path, scope="https://www.googleapis.com/auth/bigquery.readonly"):
    sa = json.loads(Path(sa_path).read_text())
    issued = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64url(json.dumps({
        "iss": sa["client_email"], "scope": scope, "aud": sa["token_uri"],
        "iat": issued, "exp": issued + 3600,
    }).encode())
    signature = _b64url(_rs256_sign(sa["private_key"], f"{header}.{claims}".encode()))
    data = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": f"{header}.{claims}.{signature}",
    }).encode()
    with urllib.request.urlopen(sa["token_uri"], data=data, timeout=15) as response:
        return json.load(response)["access_token"]


def gcp_project(sa_path=GCP_SA_PATH):
    return setting("gcp", "project") or json.loads(Path(sa_path).read_text())["project_id"]


def fetch_gcp(sa_path=GCP_SA_PATH, budget=5.0):
    if not GCP_TABLE:
        raise ValueError("Missing GCP billing table")
    stamp = now()
    project = gcp_project(sa_path)
    reset, period = calendar_month(stamp)
    credit = dict(time=stamp, reset=GCP_CREDIT_RESET, period=GCP_CREDIT_PERIOD,
                  left=100.0, remaining=GCP_CREDIT_GRANT_JPY, limit=GCP_CREDIT_GRANT_JPY)
    token = gcp_access_token(sa_path)
    base = f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}"
    try:
        api_json(f"{base}/datasets/{GCP_DATASET}/tables/{GCP_TABLE}", token)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        return {
            "gcp": dict(time=stamp, reset=reset, period=period, spent=0.0, budget=float(budget),
                        gross=0.0, credit=0.0, net=0.0, pending=True),
            "gcpCredit": {**credit, "pending": True},
        }

    sql = f"""
        SELECT
          COALESCE(SUM(cost / IF(currency = 'USD', 1.0, NULLIF(currency_conversion_rate, 0))), 0) AS gross_usd,
          COALESCE(SUM((SELECT COALESCE(SUM(c.amount), 0) FROM UNNEST(credits) c)
            / IF(currency = 'USD', 1.0, NULLIF(currency_conversion_rate, 0))), 0) AS credits_usd,
          (SELECT COALESCE(SUM(c.amount), 0)
            FROM `{project}.{GCP_DATASET}.{GCP_TABLE}`, UNNEST(credits) c
            WHERE c.type = 'PROMOTION'
              AND LOWER(COALESCE(c.full_name, c.name, '')) LIKE '%free trial%') AS free_trial_credits_jpy
        FROM `{project}.{GCP_DATASET}.{GCP_TABLE}`
        WHERE invoice.month = FORMAT_TIMESTAMP('%Y%m', CURRENT_TIMESTAMP(), 'UTC')
    """
    resp = api_json(f"{base}/queries", token, body={
        "query": sql, "useLegacySql": False, "useQueryCache": True, "location": GCP_LOCATION,
    })
    if not resp.get("jobComplete") or not resp.get("rows"):
        raise ValueError("Incomplete billing query")
    row = resp["rows"][0]["f"]
    gross_usd = float(row[0]["v"] or 0)
    credits_usd = float(row[1]["v"] or 0)
    free_trial_credits_jpy = float(row[2]["v"] or 0)
    if not all(math.isfinite(value) for value in (gross_usd, credits_usd, free_trial_credits_jpy)):
        raise ValueError("Invalid billing amount")
    gross = round(max(0.0, gross_usd), 2)
    credit_usd = round(max(0.0, -credits_usd), 2)
    net = round(max(0.0, gross_usd + credits_usd), 2)
    used_jpy = max(0.0, -free_trial_credits_jpy)
    remaining_jpy = max(0.0, GCP_CREDIT_GRANT_JPY - used_jpy)
    left = round(max(0.0, min(100.0, 100.0 * remaining_jpy / GCP_CREDIT_GRANT_JPY)), 2)
    return {
        "gcp": dict(time=stamp, reset=reset, period=period, budget=float(budget),
                    spent=net, gross=gross, credit=credit_usd, net=net),
        "gcpCredit": dict(credit, left=left, remaining=round(remaining_jpy, 2)),
    }


def api_key(provider, account="agent001"):
    key = (Path.home() / ".config" / provider / f"{account}.key").read_text().strip()
    if not key:
        raise ValueError("Empty API key")
    return key


def boundless_rates(cache):
    cached = None
    try:
        cached = json.loads(cache.read_text())["data"]
        fresh = time.time() - cache.stat().st_mtime < 6 * 3600
    except (OSError, ValueError, KeyError, TypeError):
        fresh = False
    models = cached
    if not fresh:
        try:
            catalog = api_json("https://inference.boundless.network/api/catalog")
            models = catalog["data"]
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            if cached is None:
                raise
        else:
            temp = cache.with_suffix(".tmp")
            temp.write_text(json.dumps(catalog))
            temp.replace(cache)

    rates = {m["id"]: m for m in models}
    counts = Counter(name.split("/")[-1] for name in rates)
    for model in models:
        short = model["id"].split("/")[-1]
        if counts[short] == 1:
            rates[short] = model
    return rates


def request_cost(row, rates):
    name = row.get("model") or ""
    model = rates.get(name) or rates.get(name.split("/")[-1])
    if not model:
        return 0.0
    inp = int(row.get("input_tokens") or 0)
    cached = min(inp, int(row.get("cached_tokens") or 0))
    out = int(row.get("output_tokens") or 0)
    in_rate = float(model.get("inputPerMillionTokens") or 0)
    cached_rate = model.get("cachedInputPerMillionTokens")
    cached_rate = in_rate if cached_rate is None else float(cached_rate)
    out_rate = float(model.get("outputPerMillionTokens") or 0)
    # output_tokens already includes reasoning tokens.
    cost = (max(0, inp - cached) * in_rate + cached * cached_rate + out * out_rate) / 1_000_000
    if not math.isfinite(cost):
        raise ValueError("Invalid request cost")
    return cost


def boundless_quota(quota):
    accounts = quota.get("accounts") if isinstance(quota, dict) else None
    if not isinstance(accounts, list) or not accounts or not isinstance(accounts[0], dict):
        raise ValueError("Missing Boundless quota account")
    account = accounts[0]
    windows = account.get("windows")
    unlimited = next(
        (w for w in (windows if isinstance(windows, list) else ())
         if isinstance(w, dict) and w.get("id") == "unlimited"),
        None,
    )
    if unlimited is None:
        raise ValueError("Inactive Boundless plan")
    label = str(account.get("label") or "").lower()
    if "mega unlimited" in label:
        hourly = 9
    elif "max unlimited" in label:
        hourly = 3
    else:
        raise ValueError("Unsupported Boundless plan")
    used_percent = unlimited.get("usedPercent")
    if type(used_percent) not in (int, float) or not math.isfinite(used_percent) or not 0 <= used_percent <= 100:
        raise ValueError("Invalid Boundless quota percentage")
    resets_at = unlimited.get("resetsAt")
    full_at = None
    if resets_at is not None:
        if not isinstance(resets_at, str) or not resets_at:
            raise ValueError("Invalid Boundless reset timestamp")
        parsed = datetime.datetime.fromisoformat(resets_at)
        if parsed.tzinfo is None:
            raise ValueError("Missing Boundless reset timezone")
        full_at = parsed.isoformat(timespec="seconds")
    return hourly, hourly * 2, float(used_percent), full_at


def fetch_boundless(output):
    key = api_key("boundless")
    base = "https://api.inference.boundless.network/v1"
    hourly, limit, used_percent, full_at = boundless_quota(api_json(f"{base}/quota", key))

    rates = boundless_rates(output.parent / "boundless-catalog.json")
    stamp = now()
    current = datetime.datetime.fromisoformat(stamp)
    window_sec = 900
    cutoff = current.timestamp() - window_sec
    recent = 0.0
    for page in range(1, 21):
        query = urllib.parse.urlencode({"start": int(cutoff), "limit": 100, "page": page})
        result = api_json(f"{base}/requests?{query}", key)
        for row in result["data"]:
            if row.get("status") == "succeeded" and float(row.get("cost") or 0) == 0:
                at = datetime.datetime.fromisoformat(row["created_at"]).timestamp()
                if cutoff <= at <= current.timestamp():
                    recent += request_cost(row, rates)
        if not result.get("has_more"):
            break
    else:
        raise ValueError("Incomplete Boundless history")

    used = round(limit * used_percent / 100, 4)
    spend_rate = round(max(0.0, recent * (3600 / window_sec)), 4)
    common = dict(time=stamp, reset=None, period=5 * 3600000, refill=hourly)
    bucket = dict(**common, used=used, limit=limit)
    if used > 1e-6 and full_at:
        bucket["fullAt"] = full_at
    return {
        "boundlessRate": dict(**common, rate=spend_rate, rateWindow=15),
        "boundlessBucket": bucket,
    }


VERCEL_AI_GATEWAY_KEY_PATH = path_setting("vercel", "key_file", "~/.config/ai-gateway/key")
AWS_CREDS_PATHS = {key: Path(path).expanduser() for key, path in SETTINGS.get("aws", {}).items()}


def aws_credit_config(path, product="", monthly_key=None, credit_rate=None, budget_name=None):
    monthly = str(monthly_key).strip() if isinstance(monthly_key, str) else ""
    name = str(budget_name).strip() if isinstance(budget_name, str) else ""
    if credit_rate is not None:
        try:
            credit_rate = float(credit_rate)
        except (TypeError, ValueError):
            credit_rate = None
        if credit_rate is not None and (not math.isfinite(credit_rate) or credit_rate <= 0):
            credit_rate = None
    return (
        Path(path).expanduser(),
        str(product or "").strip(),
        monthly or None,
        credit_rate,
        name or None,
    )


def aws_credit_entry(entry):
    if isinstance(entry, dict):
        return aws_credit_config(
            entry["creds_file"], entry.get("product", ""),
            entry.get("monthly_key"), entry.get("credit_rate"), entry.get("budget_name"),
        )
    values = tuple(entry)
    path = values[0] if len(values) > 0 else ""
    product = values[1] if len(values) > 1 else ""
    monthly_key = values[2] if len(values) > 2 else None
    credit_rate = values[3] if len(values) > 3 else None
    budget_name = values[4] if len(values) > 4 else None
    return aws_credit_config(path, product, monthly_key, credit_rate, budget_name)


AWS_CREDITS_CONFIG = {
    key: aws_credit_config(
        cfg["creds_file"], cfg.get("product", ""),
        cfg.get("monthly_key"), cfg.get("credit_rate"), cfg.get("budget_name"),
    )
    for key, cfg in SETTINGS.get("aws_credits", {}).items()
    if isinstance(cfg, dict) and cfg.get("creds_file")
}

CF_CONFIG_DIR = Path.home() / ".config/cloudflare/config"
CF_GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
CF_ACCOUNTS = tuple(
    (account["label"], account["profile"], account["account_id"], account.get("r2", False))
    for account in SETTINGS.get("cloudflare", [])
)
CF_KEYS = ("cfWorkersMain", "cfWorkersSub", "cfR2Sub", "cfAiMain", "cfAiSub")


def calendar_month(stamp):
    current = datetime.datetime.fromisoformat(stamp)
    month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (month_start + datetime.timedelta(days=32)).replace(day=1)
    period = int((next_month - month_start).total_seconds() * 1000)
    reset = next_month.isoformat(timespec="seconds")
    return reset, period


def fetch_vercel_gateway(key_path=VERCEL_AI_GATEWAY_KEY_PATH):
    data = api_json("https://ai-gateway.vercel.sh/v1/credits", key=key_path.read_text().strip())
    balance = float(data["balance"])
    used = float(data.get("total_used") or 0)
    if not math.isfinite(balance) or not math.isfinite(used):
        raise ValueError("Invalid gateway credits")
    return {"vercelGateway": dict(time=now(), reset=None, period=30 * 86400000,
                                  balance=round(balance, 4), used=round(used, 4))}


def aws_signed_json(creds, host, service, target, payload, stamp=None, region="us-east-1"):
    stamp = stamp if stamp is not None else now()
    if isinstance(stamp, datetime.datetime):
        stamp = stamp.isoformat()
    timestamp = datetime.datetime.fromisoformat(stamp).strftime("%Y%m%dT%H%M%SZ")
    date = timestamp[:8]
    body = json.dumps(payload).encode()
    headers = {
        "content-type": "application/x-amz-json-1.1",
        "host": host,
        "x-amz-date": timestamp,
        "x-amz-target": target,
    }
    signed = ";".join(sorted(headers))
    canonical = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    request = "\n".join(["POST", "/", "", canonical, signed, hashlib.sha256(body).hexdigest()])
    scope = f"{date}/{region}/{service}/aws4_request"
    digest = hashlib.sha256(request.encode()).hexdigest()
    message = f"AWS4-HMAC-SHA256\n{timestamp}\n{scope}\n{digest}"
    signing_key = ("AWS4" + creds["secret_access_key"]).encode()
    for part in scope.split("/"):
        signing_key = hmac.digest(signing_key, part.encode(), "sha256")
    signature = hmac.digest(signing_key, message.encode(), "sha256").hex()
    req = urllib.request.Request(f"https://{host}/", data=body, headers=headers)
    req.add_unredirected_header("Authorization", (
        f"AWS4-HMAC-SHA256 Credential={creds['access_key_id']}/{scope}, "
        f"SignedHeaders={signed}, Signature={signature}"
    ))
    with urllib.request.urlopen(req, timeout=18) as response:
        return json.load(response)


def aws_budget_include_credit(budget):
    cost_types = budget.get("CostTypes") if isinstance(budget, dict) else None
    if not isinstance(cost_types, dict):
        return True
    return cost_types.get("IncludeCredit") is not False


def fetch_aws_budget(creds_path, key, budget=10.0):
    creds = json.loads(Path(creds_path).read_text())
    stamp = now()
    data = aws_signed_json(
        creds, "budgets.amazonaws.com", "budgets",
        "AWSBudgetServiceGateway.DescribeBudgets",
        {"AccountId": creds["account_id"]}, stamp=stamp,
    )
    budgets = data["Budgets"]
    monthly = [b for b in budgets if isinstance(b, dict)
               and b.get("TimeUnit") == "MONTHLY" and b.get("BudgetType") == "COST"]
    selected = next((b for b in monthly if aws_budget_include_credit(b)),
                    monthly[0] if monthly else (budgets[0] if budgets else {}))
    spend = selected.get("CalculatedSpend") if isinstance(selected, dict) else None
    actual = float(spend["ActualSpend"]["Amount"]) if spend else 0.0
    if not math.isfinite(actual):
        raise ValueError("Invalid AWS spend")
    reset, period = calendar_month(stamp)
    return {key: dict(time=stamp, reset=reset, period=period,
                      spent=round(max(0.0, actual), 2), budget=float(budget))}


def aws_budget_actual_spend(creds, budget_name, stamp):
    try:
        data = aws_signed_json(
            creds, "budgets.amazonaws.com", "budgets",
            "AWSBudgetServiceGateway.DescribeBudgets",
            {"AccountId": creds["account_id"]}, stamp=stamp,
        )
        budgets = data.get("Budgets") if isinstance(data, dict) else None
        if not isinstance(budgets, list):
            return None
        selected = next(
            (b for b in budgets if isinstance(b, dict) and b.get("BudgetName") == budget_name),
            None,
        )
        if selected is None:
            return None
        spend = selected.get("CalculatedSpend")
        if not isinstance(spend, dict):
            return None
        actual = spend.get("ActualSpend")
        if not isinstance(actual, dict):
            return None
        value = float(actual["Amount"])
        return value if math.isfinite(value) and value >= 0 else None
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, HTTPException):
        return None


AWS_BILLING_HOST = "billing.us-east-1.api.aws"
AWS_CREDITS_INTERVAL_SECONDS = 60 * 60


def aws_credits_due(meter):
    if not isinstance(meter, dict) or meter.get("error"):
        return True
    try:
        age = (ms(now()) - ms(meter["time"])) / 1000
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return True
    return not 0 <= age < AWS_CREDITS_INTERVAL_SECONDS - 60


def fetch_aws_credits(creds_path, key, product="Kiro", monthly_key=None,
                      credit_rate=None, budget_name=None):
    creds = json.loads(Path(creds_path).read_text())
    stamp = now()
    current = datetime.datetime.fromisoformat(stamp)
    now_ts = current.timestamp()
    payload = {
        "accountId": creds["account_id"],
        "startDate": int((current - datetime.timedelta(days=180)).timestamp()),
        "endDate": int(now_ts),
        "payerAccountFlag": True,
    }
    data = aws_signed_json(
        creds, AWS_BILLING_HOST, "billing",
        "AWSBilling.GetCredits", payload, stamp=stamp,
    )
    credits = data.get("credits") if isinstance(data, dict) else None
    if not isinstance(credits, list):
        raise ValueError("Invalid AWS credits response")

    wanted = str(product or "").strip().casefold()
    matching = []
    for credit in credits:
        if not isinstance(credit, dict):
            continue
        if str(credit.get("creditStatus") or "").upper() == "CANCELLED":
            continue
        if wanted:
            names = credit.get("applicableProductNames")
            if not isinstance(names, list) or not any(
                isinstance(name, str) and name.casefold() == wanted for name in names
            ):
                continue
        matching.append(credit)
    if not matching:
        raise ValueError("No matching AWS credits")

    def end_timestamp(credit):
        try:
            value = float(credit["endDate"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) else None

    preferred = [
        credit for credit in matching
        if str(credit.get("creditStatus") or "").upper() in ("ENABLED", "EXHAUSTED")
        and (end := end_timestamp(credit)) is not None and end >= now_ts - 86400
    ]
    matched = preferred or matching

    def amount(obj):
        if not isinstance(obj, dict):
            return None
        try:
            value = float(obj["currencyAmount"])
        except (KeyError, TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    try:
        limit = 0.0
        estimated = 0.0
        finalized = 0.0
        for credit in matched:
            limit += float(credit["initialAmount"]["currencyAmount"])
            value = amount(credit.get("estimatedAmount"))
            if value is None:
                value = amount(credit.get("remainingAmount"))
            if value is None:
                value = amount(credit.get("availableAmount"))
            if value is None:
                raise ValueError("Missing AWS credit amount")
            estimated += value
            final = amount(credit.get("remainingAmount"))
            if final is None:
                final = amount(credit.get("estimatedAmount"))
            if final is None:
                final = amount(credit.get("availableAmount"))
            if final is None:
                raise ValueError("Missing AWS credit amount")
            finalized += final
        if not (math.isfinite(limit) and limit > 0 and math.isfinite(estimated) and estimated >= 0
                and math.isfinite(finalized) and finalized >= 0):
            raise ValueError("Invalid AWS credits")
        min_start = min(float(credit["startDate"]) for credit in matched)
        max_end = max(float(credit["endDate"]) for credit in matched)
        if not (math.isfinite(min_start) and math.isfinite(max_end)) or max_end <= min_start:
            raise ValueError("Invalid AWS credit period")
        reset = datetime.datetime.fromtimestamp(max_end, datetime.UTC).isoformat(timespec="seconds")
        end_dt = datetime.datetime.fromtimestamp(max_end - 1, datetime.UTC)
        months_left = max(1, (end_dt.year - current.year) * 12 + (end_dt.month - current.month) + 1)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid AWS credits") from exc
    period = int((max_end - min_start) * 1000)
    left = round(max(0.0, min(100.0, 100.0 * estimated / limit)), 2)
    samples = {key: dict(
        time=stamp, reset=reset, period=period, left=left,
        remaining=round(estimated, 2), limit=round(limit, 2),
        monthsLeft=months_left,
    )}
    if monthly_key:
        actual = aws_budget_actual_spend(creds, budget_name, stamp) if budget_name else None
        if actual is not None:
            spent = actual
            month_start = min(limit, estimated + spent)
        else:
            month_start = max(finalized, estimated)
            spent = max(0.0, month_start - estimated)
        month_reset, month_period = calendar_month(stamp)
        monthly = dict(
            time=stamp, reset=month_reset, period=month_period,
            spent=round(max(0.0, spent), 2),
            budget=round(month_start / months_left, 2),
            monthsLeft=months_left,
            creditRemaining=round(estimated, 2),
            creditLimit=round(limit, 2),
        )
        if credit_rate is not None:
            try:
                rate = float(credit_rate)
            except (TypeError, ValueError):
                rate = None
            if rate is not None and math.isfinite(rate) and rate > 0:
                monthly["creditRate"] = rate
        samples[monthly_key] = monthly
    return samples


def utc_day(stamp):
    current = datetime.datetime.fromisoformat(stamp)
    day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    next_midnight = day_start + datetime.timedelta(days=1)
    return next_midnight.isoformat(timespec="seconds"), 86400000


def cf_access_token(profile, config_dir=CF_CONFIG_DIR, force_refresh=False):
    path = Path(config_dir) / f"{profile}.json"

    def read():
        data = json.loads(path.read_text())
        return data.get("oauth_token") or "", data.get("expiration_time")

    token, expiration = read()
    expires = None
    if isinstance(expiration, (int, float)) and not isinstance(expiration, bool):
        expires = datetime.datetime.fromtimestamp(expiration, datetime.UTC)
    elif isinstance(expiration, str) and expiration:
        try:
            expires = datetime.datetime.fromisoformat(expiration)
        except ValueError:
            expires = None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=datetime.UTC)
    stale = expires is None or expires - datetime.datetime.now(datetime.UTC) <= datetime.timedelta(minutes=5)
    if force_refresh or stale:
        subprocess.run(
            ["cf", "auth", "whoami", "--profile", profile],
            env={**os.environ, "CF_SEND_TELEMETRY": "0"}, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25,
        )
        token, expiration = read()
    if not token:
        raise ValueError("Empty Cloudflare OAuth token")
    return token


def fetch_cloudflare_account(label, profile, account_id, include_r2=False, config_dir=CF_CONFIG_DIR):
    stamp = now()
    reset, period = utc_day(stamp)
    current = datetime.datetime.fromisoformat(stamp)
    day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    query = (
        "query($accountTag: string, $dayStart: Time, $dayEnd: Time, $monthStart: Time) {"
        " viewer { accounts(filter: {accountTag: $accountTag}) {"
        " workersInvocationsAdaptive(limit: 1,"
        " filter: {datetime_geq: $dayStart, datetime_leq: $dayEnd}) { sum { requests } }"
        " aiInferenceAdaptiveGroups(limit: 1,"
        " filter: {datetime_geq: $dayStart, datetime_leq: $dayEnd}) { sum { totalNeurons } }"
        + (" r2StorageAdaptiveGroups(limit: 500, orderBy: [date_ASC],"
           " filter: {datetime_geq: $monthStart, datetime_leq: $dayEnd})"
           " { dimensions { date bucketName } max { payloadSize metadataSize objectCount } }" if include_r2 else "")
        + " } } }"
    )
    body = {"query": query, "variables": {
        "accountTag": account_id,
        "dayStart": day_start.isoformat(),
        "dayEnd": current.isoformat(),
        "monthStart": day_start.replace(day=1).isoformat(),
    }}
    token = cf_access_token(profile, config_dir)
    try:
        data = api_json(CF_GRAPHQL_URL, token, body)
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403):
            raise
        token = cf_access_token(profile, config_dir, force_refresh=True)
        data = api_json(CF_GRAPHQL_URL, token, body)
    if data.get("errors"):
        raise ValueError("Cloudflare GraphQL error")
    accounts = data["data"]["viewer"]["accounts"]
    if len(accounts) != 1:
        raise ValueError("Unexpected Cloudflare accounts")

    def value(dataset, aggregate, field):
        rows = accounts[0].get(dataset) or []
        return rows[0].get(aggregate, {}).get(field) if rows else None

    workers_used = max(0, int(value("workersInvocationsAdaptive", "sum", "requests") or 0))
    workers_limit = 100000
    workers_remaining = max(0, workers_limit - workers_used)
    samples = {f"cfWorkers{label}": dict(
        time=stamp, reset=reset, period=period,
        left=round(max(0.0, min(100.0, 100.0 * workers_remaining / workers_limit)), 2),
        remaining=workers_remaining, limit=workers_limit,
    )}
    ai_used = max(0.0, float(value("aiInferenceAdaptiveGroups", "sum", "totalNeurons") or 0))
    ai_limit = 10000
    samples[f"cfAi{label}"] = dict(
        time=stamp, reset=reset, period=period,
        left=round(max(0.0, min(100.0, 100.0 * (ai_limit - ai_used) / ai_limit)), 2),
        remaining=round(max(0.0, ai_limit - ai_used), 1), limit=ai_limit,
    )
    if include_r2:
        month_reset, month_period = calendar_month(stamp)
        days_in_month = max(1, round(month_period / 86400000))
        daily_bytes, daily_objects = {}, {}
        for row in accounts[0].get("r2StorageAdaptiveGroups") or []:
            day = (row.get("dimensions") or {}).get("date") or ""
            peak = row.get("max") or {}
            size = max(0, int(peak.get("payloadSize") or 0) + int(peak.get("metadataSize") or 0))
            objs = max(0, int(peak.get("objectCount") or 0))
            daily_bytes[day] = daily_bytes.get(day, 0) + size
            daily_objects[day] = daily_objects.get(day, 0) + objs
        gb_month = round(sum(daily_bytes.values()) / 1e9 / days_in_month, 2)
        today_str = current.strftime("%Y-%m-%d")
        current_gb = round(daily_bytes.get(today_str, 0) / 1e9, 2)
        objects = daily_objects.get(today_str, 0)
        limit_gb = 10.0
        samples[f"cfR2{label}"] = dict(
            time=stamp, reset=month_reset, period=month_period,
            left=round(max(0.0, min(100.0, 100.0 * (limit_gb - gb_month) / limit_gb)), 2),
            usedGb=gb_month, limitGb=limit_gb, currentGb=current_gb, objects=objects,
        )
    return samples


MODAL_INTERVAL_SECONDS = 15 * 60


def modal_due(meter):
    if not meter or meter.get("error"):
        return True
    age = (ms(now()) - ms(meter["time"])) / 1000
    return not 0 <= age < MODAL_INTERVAL_SECONDS - 60


def fetch_modal():
    data = get("modal", "billing", "summary", "--json")
    adjustments = data["adjustments"]
    credits_used = abs(float(adjustments.get("credits") or 0))
    billed = float(data.get("billed_cost") or 0)
    used = credits_used + max(0.0, billed)
    if not math.isfinite(billed) or not math.isfinite(used):
        raise ValueError("Invalid Modal billing summary")
    stamp = now()
    reset, period = calendar_month(stamp)
    return {"modal": dict(time=stamp, reset=reset, period=period, used=round(used, 4), limit=30)}


CLOUDFERRO_TOKEN_PATH = path_setting(
    "cloudferro", "token_file", "~/.local/share/llm-usage/cloudferro-refresh.token"
)
CLOUDFERRO_WALLET_ID = str(setting("cloudferro", "wallet_id", "") or "").strip()
CLOUDFERRO_CREDIT_GRANT_EUR = float(setting("cloudferro", "credit_grant_eur", 250.0))
CLOUDFERRO_CREDIT_START = setting("cloudferro", "credit_start", "1970-01-01T00:00:00Z")
CLOUDFERRO_CREDIT_RESET = setting("cloudferro", "credit_reset", "1970-01-31T00:00:00Z")
CLOUDFERRO_CREDIT_PERIOD = ms(CLOUDFERRO_CREDIT_RESET) - ms(CLOUDFERRO_CREDIT_START)
CLOUDFERRO_INTERVAL_SECONDS = 60 * 60
CLOUDFERRO_TOKEN_URL = (
    "https://identity.cloudferro.com/auth/realms/CloudFerro-Cloud/protocol/openid-connect/token"
)
CLOUDFERRO_WALLETS_URL = "https://wekeoelasticity.cloudferro.com/api/wallets"
CLOUDFERRO_ORIGIN = "https://portal.cloudferro.com"


def _write_private_file(path, text):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def cloudferro_access_token(token_path=None):
    path = Path(token_path) if token_path is not None else CLOUDFERRO_TOKEN_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(lock_fd, "a+b") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            refresh_token = path.read_text().strip()
            if not refresh_token:
                raise ValueError("Missing CloudFerro refresh token")
            body = urllib.parse.urlencode({
                "grant_type": "refresh_token",
                "client_id": "my-portal",
                "refresh_token": refresh_token,
            }).encode()
            request = urllib.request.Request(CLOUDFERRO_TOKEN_URL, data=body)
            request.add_header("Content-Type", "application/x-www-form-urlencoded")
            request.add_unredirected_header("Origin", CLOUDFERRO_ORIGIN)
            with urllib.request.urlopen(request, timeout=18) as response:
                payload = json.load(response)
            if not isinstance(payload, dict):
                raise ValueError("Invalid CloudFerro token response")
            rotated = payload.get("refresh_token")
            if isinstance(rotated, str) and rotated.strip() and rotated.strip() != refresh_token:
                _write_private_file(path, rotated.strip() + "\n")
            access_token = payload.get("access_token")
            if not isinstance(access_token, str) or not access_token:
                raise ValueError("Missing CloudFerro access token")
            return access_token
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def cloudferro_due(meter):
    if not isinstance(meter, dict) or meter.get("error"):
        return True
    try:
        age = (ms(now()) - ms(meter["time"])) / 1000
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return True
    return not 0 <= age < CLOUDFERRO_INTERVAL_SECONDS - 60


def fetch_cloudferro(token_path=None, wallet_id=None):
    path = Path(token_path) if token_path is not None else CLOUDFERRO_TOKEN_PATH
    wallet = str(wallet_id if wallet_id is not None else CLOUDFERRO_WALLET_ID).strip()
    if not wallet:
        raise ValueError("Missing CloudFerro wallet id")
    grant = CLOUDFERRO_CREDIT_GRANT_EUR
    if not (isinstance(grant, (int, float)) and math.isfinite(grant) and grant > 0):
        raise ValueError("Invalid CloudFerro credit grant")
    stamp = now()
    access = cloudferro_access_token(path)
    data = api_json(
        f"{CLOUDFERRO_WALLETS_URL}/{urllib.parse.quote(wallet, safe='')}",
        access,
        headers={"Accept": "application/json"},
    )
    if not isinstance(data, dict):
        raise ValueError("Invalid CloudFerro wallet response")
    try:
        remaining_eur = float(data["value"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid CloudFerro balance") from exc
    if not math.isfinite(remaining_eur) or remaining_eur < 0:
        raise ValueError("Invalid CloudFerro balance")
    left = round(max(0.0, min(100.0, 100.0 * remaining_eur / grant)), 2)
    return {"cloudferro": dict(
        time=stamp, reset=CLOUDFERRO_CREDIT_RESET, period=CLOUDFERRO_CREDIT_PERIOD,
        left=left, remaining=round(remaining_eur, 2), limit=CLOUDFERRO_CREDIT_GRANT_EUR,
    )}


ELEVENLABS_KEY_PATH = Path.home() / ".config/elevenlabs/api-key"
FISH_AUDIO_KEY_PATH = Path.home() / ".config/fish-audio/api-key"


def fetch_elevenlabs(key_path=ELEVENLABS_KEY_PATH):
    key = key_path.read_text().strip()
    if not key:
        raise ValueError("Missing ElevenLabs key")
    sub = api_json("https://api.elevenlabs.io/v1/user/subscription", headers={"xi-api-key": key})
    limit = int(sub["character_limit"])
    used = int(sub["character_count"])
    if limit <= 0 or used < 0:
        raise ValueError("Invalid ElevenLabs usage")
    remaining = max(0, limit - used)
    reset_unix = sub.get("next_character_count_reset_unix")
    reset = None
    if isinstance(reset_unix, (float, int)) and reset_unix > 0:
        reset = datetime.datetime.fromtimestamp(reset_unix, tz=datetime.UTC).isoformat()
    return {"elevenLabs": dict(
        time=now(), reset=reset, period=monthly_period(reset),
        left=round(remaining / limit * 100, 2), remaining=remaining, limit=limit,
        tier=str(sub.get("tier") or ""),
    )}


def fetch_fish_audio(key_path=FISH_AUDIO_KEY_PATH):
    key = key_path.read_text().strip()
    if not key:
        raise ValueError("Missing Fish Audio key")
    pkg = api_json("https://api.fish.audio/wallet/self/package", key)
    total = int(pkg["total"])
    balance = int(pkg["balance"])
    if total <= 0 or balance < 0:
        raise ValueError("Invalid Fish Audio balance")
    stamp = now()
    reset = pkg.get("current_period_end") or pkg.get("finished_at")
    if not reset or ms(reset) <= ms(stamp):
        reset = None
    return {"fishAudio": dict(
        time=stamp, reset=reset, period=monthly_period(reset),
        left=round(min(100.0, balance / total * 100), 2), balance=balance, total=total,
        extraBalance=max(0, int(pkg.get("extra_balance") or 0)), plan=str(pkg.get("type") or ""),
    )}


def duration_seconds(obj):
    if not obj:
        return 0.0
    return float(obj.get("seconds") or 0) + float(obj.get("nanos") or 0) / 1e9


def fetch_kaggle():
    token = (Path.home() / ".kaggle/access_token").read_text().strip()
    if not token:
        raise ValueError("Missing Kaggle token")
    data = api_json("https://www.kaggle.com/api/v1/kernels/quota", token)
    gpu = data["gpuQuota"]
    total = duration_seconds(gpu.get("totalTimeAllowed"))
    used = duration_seconds(gpu.get("timeUsed")) + duration_seconds(gpu.get("timeReserved"))
    if not math.isfinite(total) or total <= 0 or not math.isfinite(used) or used < 0:
        raise ValueError("Invalid Kaggle GPU quota")
    left = round(max(0.0, min(100.0, 100.0 * (total - used) / total)), 2)
    return {
        "kaggleGpu": dict(
            time=now(),
            left=left,
            reset=data.get("quotaRefreshTime"),
            period=7 * 86400000,
            usedHours=round(used / 3600, 2),
            limitHours=round(total / 3600, 2),
        )
    }


def fetch_duet():
    path = Path.home() / ".local/share/claude-usage/duet.json"
    plan = json.loads(path.read_text())
    if not isinstance(plan["used"], (int, float)):
        raise TypeError("Missing Duet share")
    plan["period"] = 604800000
    return {"duet": plan}


def update_duet(state):
    items = state["items"]
    try:
        record(items, "duet", fetch_duet()["duet"])
    except (OSError, ValueError, TypeError, KeyError):
        if "duet" in items:
            items["duet"]["error"] = True


BROWSER_GROUPS = (
    ("geminiAttempt", "gemini", ("geminiFiveHour", "geminiWeek")),
    ("notebookAttempt", "notebook", ("notebookFiveHour", "notebookWeek")),
    ("aiCreditsAttempt", "ai-credits", ("googleAiCredits",)),
    ("exaAttempt", "exa", ("exa",)),
    ("colabAttempt", "colab", ("colab",)),
    ("promoAttempt", "duet", ("duetWeek", "duetDay")),
)
ACTIVE_KEYS = {
    *SYSMON_KEYS,
    "claude", "codex", "devin", "muse", "antigravity", "dots", "board", "t3Threads", "boundlessRate",
    "boundlessBucket", "vercelGateway", "awsPersonal", "awsCompany",
    *AWS_CREDITS_CONFIG.keys(), "kiroCredit", "kiroMonthly",
    *(entry[2] for entry in AWS_CREDITS_CONFIG.values() if entry[2]),
    "modal", "cloudferro", "elevenLabs", "fishAudio", "xcodeCloud", "easBuildIos", "easBuildTotal",
    "kaggleGpu", "gcp", "gcpCredit", "duet",
    "pickModelProvider", "pickModelClass",
    *CF_KEYS,
    *(key for _, _, keys in BROWSER_GROUPS for key in keys),
}


DIRECT_KEYS = {*SYSMON_KEYS, "dots", "board", "t3Threads", "pickModelProvider", "pickModelClass"}
FETCH_ERRORS = (
    OSError,
    HTTPException,
    IndexError,
    AttributeError,
    OverflowError,
    sqlite3.Error,
    subprocess.SubprocessError,
    KeyError,
    TypeError,
    ValueError,
)


def update_browser(state, attempt, keys, fetch):
    _update_groups(state, ((attempt, attempt, keys),), lambda _: {"items": fetch(), "errors": {}})


def load_browser_intervals(path):
    """Return each browser target's refresh interval in seconds."""
    minutes = tomllib.loads(Path(path).read_text())["interval_minutes"]
    if set(minutes) != {target for _, target, _ in BROWSER_GROUPS}:
        raise ValueError("Browser intervals must name every target")
    if any(type(value) is not int or value <= 0 for value in minutes.values()):
        raise ValueError("Browser intervals must be positive minutes")
    return {target: value * 60 for target, value in minutes.items()}


def update_browsers(state, script, intervals=None):
    def fetch(targets):
        return get(sys.executable, script, "batch", *targets, timeout=max(25, 18 * len(targets)))

    _update_groups(state, BROWSER_GROUPS, fetch, intervals)


def sync_colab_reset(items, sample):
    """Inherit the shared Google AI Ultra monthly reset for Colab compute units."""
    if sample.get("reset"):
        return sample
    credits = items.get("googleAiCredits") or {}
    reset = credits.get("reset")
    if not reset:
        return sample
    try:
        if ms(reset) <= ms(sample["time"]):
            return sample
    except (ValueError, TypeError, KeyError, OverflowError):
        return sample
    synced = dict(sample, reset=reset)
    period = credits.get("period")
    if isinstance(period, (int, float)) and math.isfinite(period) and period > 0:
        synced["period"] = int(period)
    return synced


def _update_groups(state, groups, fetch, intervals=None):
    current = int(time.time())
    due = {}
    for attempt, target, keys in groups:
        # A minute of slack keeps timer jitter from skipping a tick. A time in the future is due too.
        wait = max(0, (intervals or {}).get(target, 15 * 60) - 60)
        if not 0 <= current - state.get(attempt, 0) < wait:
            state[attempt] = current
            due[target] = keys
    if not due:
        return

    items = state["items"]
    try:
        batch = fetch(tuple(due))
        samples, errors = batch["items"], batch["errors"]
        if not isinstance(samples, dict) or not isinstance(errors, dict):
            raise TypeError("Invalid browser response")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        samples, errors = {}, dict.fromkeys(due, type(exc).__name__)

    for target, keys in due.items():
        error = errors.get(target)
        if not error:
            try:
                # Publish related windows together, even on a malformed response.
                updated = {key: items[key] for key in keys if key in items}
                for key in keys:
                    sample = samples[key]
                    if key == "colab":
                        sample = sync_colab_reset(items, sample)
                    record(updated, key, sample)
                items.update(updated)
                continue
            except (ValueError, TypeError, KeyError, OverflowError, OSError) as exc:
                error = type(exc).__name__
        print(f"{target}: {error}", file=sys.stderr)
        for key in keys:
            if key in items:
                items[key]["error"] = True


HISTORY_KEYS = ("history", "usageHistory", "rateHistory", "balanceHistory", "spentHistory", "costHistory", "boardHistory", "t3History", "pickHistory")


def compact_history(rows, start, paired=False):
    # paceSegments needs the last reset at or before the chart's left edge.
    first = next((i for i, row in enumerate(rows) if row[0] >= start), len(rows))
    inside = rows[first:]
    anchor = rows[first - 1:first] if first and (not inside or inside[0][0] > start) else []
    if len(inside) <= 2:
        return anchor + inside

    def reset(row):
        return row[2] if len(row) > 2 else None

    result = anchor + inside[:1]
    for prev, cur, nxt in zip(inside, inside[1:], inside[2:]):
        same = (prev[1:] == cur[1:] == nxt[1:] if paired
                else prev[1] == cur[1] == nxt[1] and reset(prev) == reset(cur) == reset(nxt))
        if same and (paired or reset(cur) is None or nxt[0] <= reset(cur)):
            continue
        result.append(cur)
    return result + inside[-1:]


def dump(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"))


def write_atomic(path, text):
    temp = path.with_suffix(".tmp")
    temp.write_text(text)
    os.replace(temp, path)


def compact_item(item):
    published = item.copy()
    period = item.get("period")
    if isinstance(period, (int, float)) and math.isfinite(period) and period > 0:
        try:
            start = ms(item.get("time")) - period
        except (ValueError, TypeError, OverflowError, OSError):
            pass  # Publish legacy readings unchanged if their window is unknown.
        else:
            for field in HISTORY_KEYS:
                # pickHistory is 24 fixed hourly rows and is already small; only
                # HISTORY_KEYS membership makes the server strip it from summaries.
                if field == "pickHistory" or field not in item:
                    continue
                published[field] = compact_history(
                    item[field], start, paired=field in ("boardHistory", "t3History")
                )
    return published


# Each meters/<key>.json has exactly one collector, so separate processes never
# rewrite each other's readings.
def load_meter(meters_dir, key, legacy_data_path=None):
    try:
        item = json.loads((Path(meters_dir) / f"{key}.json").read_text())
        if isinstance(item, dict):
            return item
    except (OSError, ValueError):
        pass
    if legacy_data_path:
        try:
            return json.loads(Path(legacy_data_path).read_text())["items"].get(key)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return None


def save_meter(meters_dir, key, item):
    """Return whether the file changed. An identical reading keeps its mtime,
    so the server does not send it to every page again."""
    path = Path(meters_dir) / f"{key}.json"
    text = dump(compact_item(item))
    try:
        if path.read_text() == text:
            return False
    except (OSError, ValueError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, text)
    return True


def update_meters(meters_dir, samples, legacy_data_path=None):
    # Validate related windows together before writing any of them.
    items = {}
    for key, sample in samples.items():
        if key in DIRECT_KEYS:
            items[key] = sample
        else:
            previous = load_meter(meters_dir, key, legacy_data_path)
            if previous:
                items[key] = previous
            record(items, key, sample)
    for key, item in items.items():
        save_meter(meters_dir, key, item)


def update_meter(meters_dir, key, sample, legacy_data_path=None):
    update_meters(meters_dir, {key: sample}, legacy_data_path)


def mark_meter_error(meters_dir, key, offline=False, legacy_data_path=None):
    item = load_meter(meters_dir, key, legacy_data_path)
    if not item:
        return False
    item["error"] = True
    if offline:
        item["offline"] = True
    return save_meter(meters_dir, key, item)


def write_split(output, state):
    def write(path, data):
        write_atomic(path, dump(data))

    meters_dir = output.parent / "meters"
    meters_dir.mkdir(exist_ok=True)
    summary = {}
    paths = set()
    for key, item in state["items"].items():
        summary[key] = {k: v for k, v in item.items() if k not in HISTORY_KEYS}
        if len(summary[key]) == len(item):
            continue
        path = meters_dir / f"{key}.json"
        write(path, compact_item(item))
        paths.add(path)
    write(output.parent / "summary.json", {"at": state["at"], "items": summary})
    for path in meters_dir.glob("*.json"):
        if path not in paths and path.is_file():
            path.unlink(missing_ok=True)


WIDGET_GIST_NAMES = ("claude", "codex", "devin", "muse", "antigravity")


def api_jobs(widget, output):
    text = widget.read_text()
    sources = {
        name: gist
        for gist, name in re.findall(
            r"gist\.githubusercontent\.com/conao3/([a-f0-9]+)/raw/([a-z]+)-usage\.json",
            text,
        )
    }
    for name in WIDGET_GIST_NAMES:
        gist = setting("gists", name)
        if isinstance(gist, str) and gist.strip():
            sources[name] = gist.strip()
    names = WIDGET_GIST_NAMES if text.strip() or any(name in sources for name in WIDGET_GIST_NAMES) else ()
    if not set(names) <= sources.keys():
        raise ValueError("Missing usage widget sources")
    jobs = {(name,): lambda name=name: {name: read(name, sources[name])} for name in names}
    jobs[("boundlessRate", "boundlessBucket")] = lambda: fetch_boundless(output)
    jobs[("vercelGateway",)] = fetch_vercel_gateway
    for key, path in AWS_CREDS_PATHS.items():
        jobs[(key,)] = lambda path=path, key=key: fetch_aws_budget(path, key)
    for key, entry in AWS_CREDITS_CONFIG.items():
        path, product, monthly_key, credit_rate, budget_name = aws_credit_entry(entry)
        if Path(path).is_file():
            keys = (key, monthly_key) if monthly_key else (key,)
            jobs[keys] = lambda path=path, key=key, product=product, monthly_key=monthly_key, \
                credit_rate=credit_rate, budget_name=budget_name: fetch_aws_credits(
                    path, key, product, monthly_key=monthly_key,
                    credit_rate=credit_rate, budget_name=budget_name,
                )
    for label, profile, account_id, include_r2 in CF_ACCOUNTS:
        kinds = ("Workers", "R2", "Ai") if include_r2 else ("Workers", "Ai")
        keys = tuple(f"cf{kind}{label}" for kind in kinds)
        jobs[keys] = lambda label=label, profile=profile, account_id=account_id, include_r2=include_r2: (
            fetch_cloudflare_account(label, profile, account_id, include_r2)
        )
    jobs[("modal",)] = fetch_modal
    if CLOUDFERRO_WALLET_ID and Path(CLOUDFERRO_TOKEN_PATH).is_file():
        jobs[("cloudferro",)] = fetch_cloudferro
    jobs[("elevenLabs",)] = fetch_elevenlabs
    jobs[("fishAudio",)] = fetch_fish_audio
    jobs[("xcodeCloud",)] = lambda: fetch_xcode_cloud(output)
    jobs[("easBuildIos", "easBuildTotal")] = fetch_eas_build
    jobs[("kaggleGpu",)] = fetch_kaggle
    return jobs


def update(widget, output, script):
    jobs = api_jobs(widget, output)
    jobs[("dots",)] = lambda: {"dots": read("dots", None)}
    jobs[("board",)] = fetch_board
    jobs[("t3Threads",)] = lambda: fetch_t3_threads(meter_path=output.parent / "meters/t3Threads.json")
    jobs[("pickModelProvider", "pickModelClass")] = fetch_pick_model
    jobs[SYSMON_KEYS] = fetch_sysmon
    state = json.loads(output.read_text()) if output.exists() else {"items": {}}
    items = state["items"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {keys: pool.submit(fetch) for keys, fetch in jobs.items()}
        now_ts = int(time.time())
        if (
            "gcp" not in items
            or "spent" not in items["gcp"]
            or "gcpCredit" not in items
            or now_ts - state.get("gcpAttempt", 0) >= GCP_INTERVAL_SECONDS
        ):
            state["gcpAttempt"] = now_ts
            futures[("gcp", "gcpCredit")] = pool.submit(fetch_gcp)
        for keys, future in futures.items():
            try:
                result = future.result()
                for name in keys:
                    if name in SYSMON_KEYS and result[name].get("offline"):
                        if name in items:
                            items[name].update(error=True, offline=True)
                    elif name in DIRECT_KEYS:
                        items[name] = result[name]
                    else:
                        record(items, name, result[name])
            except FETCH_ERRORS as exc:
                print(f"{keys[0]}: {type(exc).__name__}", file=sys.stderr)
                for name in keys:
                    if name in items:
                        items[name]["error"] = True

    update_duet(state)
    update_browsers(state, script)
    for key in items.keys() - ACTIVE_KEYS:
        del items[key]
    state["at"] = now()
    write_atomic(output, dump(state))
    write_split(output, state)


def refresh_meters(dashboard, keys, fetch):
    meters_dir, legacy = dashboard / "meters", dashboard / "data.json"
    try:
        result = fetch()
        update_meters(meters_dir, {key: result[key] for key in keys}, legacy)
    except FETCH_ERRORS as exc:
        print(f"{keys[0]}: {type(exc).__name__}", file=sys.stderr)
        for key in keys:
            mark_meter_error(meters_dir, key, legacy_data_path=legacy)


def export_data(dashboard):
    """Rebuild data.json for readers of the old layout, such as an ACP bridge's
    Duet balance check. Only update_api calls this, so it has one writer."""
    output = dashboard / "data.json"
    items = {key: load_meter(dashboard / "meters", key, output) for key in sorted(ACTIVE_KEYS)}
    write_atomic(output, dump({"at": now(), "items": {k: v for k, v in items.items() if v}}))


def update_api(widget, dashboard):
    jobs = api_jobs(widget, dashboard / "data.json")
    jobs[("duet",)] = fetch_duet
    if not modal_due(load_meter(dashboard / "meters", "modal", dashboard / "data.json")):
        del jobs[("modal",)]
    if not cloudferro_due(load_meter(dashboard / "meters", "cloudferro", dashboard / "data.json")):
        jobs.pop(("cloudferro",), None)
    for key, entry in AWS_CREDITS_CONFIG.items():
        _, _, monthly_key, _, _ = aws_credit_entry(entry)
        keys = (key, monthly_key) if monthly_key else (key,)
        due = aws_credits_due(load_meter(dashboard / "meters", key, dashboard / "data.json"))
        if monthly_key:
            monthly = load_meter(dashboard / "meters", monthly_key, dashboard / "data.json")
            if not monthly:
                due = True
        if not due:
            jobs.pop(keys, None)
    with ThreadPoolExecutor(max_workers=10) as pool:
        for future in [pool.submit(refresh_meters, dashboard, *job) for job in jobs.items()]:
            future.result()
    for path in (dashboard / "meters").glob("*.json"):
        if path.stem not in ACTIVE_KEYS and path.is_file():
            path.unlink(missing_ok=True)
    export_data(dashboard)


def load_browser_attempts(path):
    try:
        attempts = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(attempts, dict):
        return {}
    return {attempt: attempts[target] for attempt, target, _ in BROWSER_GROUPS
            if type(attempts.get(target)) is int}


def update_browser_meters(dashboard, script, intervals):
    meters_dir, legacy = dashboard / "meters", dashboard / "data.json"
    keys = [key for _, _, group in BROWSER_GROUPS for key in group]
    items = {key: load_meter(meters_dir, key, legacy) for key in keys}
    attempts_path = dashboard / "browser-attempts.json"
    state = {**load_browser_attempts(attempts_path), "items": {key: item for key, item in items.items() if item}}
    update_browsers(state, script, intervals)
    for key, item in state["items"].items():
        save_meter(meters_dir, key, item)
    write_atomic(attempts_path, dump({
        target: state[attempt] for attempt, target, _ in BROWSER_GROUPS if attempt in state}))


LOCAL_FIELDS = {
    "board": ("open", "running", "blocked"),
    "t3Threads": ("running", "waiting", "done", "helios", "eos", "eosOffline"),
    "dots": ("jobs", "capacity", "running"),
    "pickModelProvider": ("total", "recentTotal", "fallback", "totals", "recentTotals", "topRoutes", "recentRoutes"),
    "pickModelClass": ("total", "recentTotal", "fallback", "totals", "recentTotals", "topRoutes", "recentRoutes"),
}
LOCAL_HEARTBEAT_SECONDS = 60


def refresh_local(dashboard, key, fetch):
    meters_dir, legacy = dashboard / "meters", dashboard / "data.json"
    try:
        sample = fetch()
        try:
            age = time.time() - (meters_dir / f"{key}.json").stat().st_mtime
        except FileNotFoundError:
            age = math.inf
        previous = load_meter(meters_dir, key) or {}
        if (0 <= age < LOCAL_HEARTBEAT_SECONDS and not previous.get("error")
                and all(previous.get(field) == sample.get(field)
                        for field in LOCAL_FIELDS[key])):
            return
        update_meter(meters_dir, key, sample, legacy)
    except FETCH_ERRORS as exc:
        # A lasting outage logs and rewrites once, not on every tick.
        if mark_meter_error(meters_dir, key, legacy_data_path=legacy):
            print(f"{key}: {type(exc).__name__}", file=sys.stderr)


def local_actions(dashboard):
    def board():
        return fetch_board(meter_path=dashboard / "meters/board.json")["board"]

    def t3():
        return fetch_t3_threads(meter_path=dashboard / "meters/t3Threads.json")["t3Threads"]

    def pick_model():
        # One read of the shared state serves both meters.
        try:
            result = fetch_pick_model()
        except FETCH_ERRORS as exc:
            def failed():
                raise exc
            for key in ("pickModelProvider", "pickModelClass"):
                refresh_local(dashboard, key, failed)
            return
        for key in ("pickModelProvider", "pickModelClass"):
            refresh_local(dashboard, key, lambda key=key: result[key])

    return [lambda: refresh_local(dashboard, "board", board),
            lambda: refresh_local(dashboard, "t3Threads", t3),
            lambda: refresh_local(dashboard, "dots", lambda: read("dots", None)),
            pick_model]


def every(interval, action):
    due = time.monotonic()
    while True:
        action()
        due = max(due + interval, time.monotonic())
        time.sleep(max(0, due - time.monotonic()))


def run_every(interval, actions, watch=lambda: None):
    # One thread per source, so a slow one never delays the others.
    threads = [
        threading.Thread(
            target=every,
            args=item if isinstance(item, tuple) else (interval, item),
            daemon=True,
        )
        for item in actions
    ]
    for thread in threads:
        thread.start()
    while all(thread.is_alive() for thread in threads):
        watch()
        time.sleep(1)
    raise SystemExit("A collector thread stopped")  # Let systemd restart the service.


SYSMON_EOS = setting("sysmon", "eos", "conao-nixos-eos")
SYSMON_POINTS = 360  # One hour of 10-second samples.
SYSMON_WIDGET_POINTS = 60  # One hour of 1-minute samples in the Scriptable widget.
SYSMON_PROBE = "head -n 1 /proc/stat; cat /proc/meminfo"


def read_helios():
    return Path("/proc/stat").read_text().partition("\n")[0] + "\n" + Path("/proc/meminfo").read_text()


def read_eos():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    options = (
        "ControlMaster=auto", f"ControlPath={runtime}/sysmon-eos-%r@%h:%p", "ControlPersist=120",
        "ConnectTimeout=5", "BatchMode=yes", "ServerAliveInterval=15", "ServerAliveCountMax=3",
    )
    command = ["ssh", *(arg for option in options for arg in ("-o", option)), SYSMON_EOS, SYSMON_PROBE]
    # The persistent master would hold an inherited stderr pipe open.
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=8, check=True, text=True).stdout


def parse_probe(text):
    lines = text.splitlines()
    name, *fields = lines[0].split()
    if name != "cpu" or len(fields) < 8:
        raise ValueError("Invalid CPU counters")
    counters = list(map(int, fields[:8]))  # Guest time is already part of user time.
    memory = {}
    for line in lines[1:]:
        field, _, value = line.partition(":")
        if field in ("MemTotal", "MemAvailable"):
            memory[field] = int(value.split()[0])
    used = 100 * (memory["MemTotal"] - memory["MemAvailable"]) / memory["MemTotal"]
    return sum(counters), counters[3] + counters[4], used


class HostMonitor:
    """Sample one host. latest is None until the first tick, then a
    (cpu, mem) pair, or False while the host cannot be read."""

    def __init__(self, host, probe, dashboard, interval=10):
        self.host = host
        self.probe = probe
        self.meters_dir = dashboard / "meters"
        self.legacy = dashboard / "data.json"
        self.interval = interval
        self.previous = None
        self.latest = None

    def sample(self):
        def read_counters():
            total, idle, mem = parse_probe(self.probe())
            return time.monotonic(), total, idle, mem

        current = read_counters()
        previous, self.previous = self.previous, None
        # The first tick, a reboot or a long outage has no usable earlier counters.
        if not previous or current[1] <= previous[1] or current[0] - previous[0] > 3 * self.interval:
            previous = current
            time.sleep(1)
            current = read_counters()
        total, idle = current[1] - previous[1], current[2] - previous[2]
        if total <= 0:
            raise ValueError("CPU counters did not advance")
        self.previous = current
        return min(100.0, max(0.0, 100 * (total - idle) / total)), min(100.0, max(0.0, current[3]))

    def tick(self):
        try:
            values = self.sample()
            stamp = now()
            at = ms(stamp)
            for suffix, used in zip(("Cpu", "Mem"), values):
                key = self.host + suffix
                left = round(100 - used, 2)
                points = (load_meter(self.meters_dir, key, self.legacy) or {}).get("history", [])
                history = [row for row in points if at - 2 * 3600000 <= row[0] < at] + [[at, left, None]]
                update_meter(self.meters_dir, key, dict(
                    time=stamp, reset=None, period=3600000, left=left,
                    usedPercent=round(used, 1), history=history[-SYSMON_POINTS:],
                ))
            self.latest = values
        except FETCH_ERRORS as exc:
            if self.latest is not False:
                print(f"{self.host}: {type(exc).__name__}", file=sys.stderr)
            self.latest = False
            for suffix in ("Cpu", "Mem"):
                mark_meter_error(self.meters_dir, self.host + suffix, True, self.legacy)


def seed_sysmon(dashboard, state_dir):
    """Start a dashboard without host meters from the widget's 1-minute history."""
    meters_dir, legacy = dashboard / "meters", dashboard / "data.json"
    latest = state_dir / "latest.json"
    missing = [key for key in SYSMON_KEYS if not load_meter(meters_dir, key, legacy)]
    if not missing or not latest.exists():
        return
    try:
        for key, sample in fetch_sysmon(latest).items():
            if key in missing and not sample.get("offline"):
                save_meter(meters_dir, key, sample)
    except FETCH_ERRORS as exc:
        print(f"sysmon seed: {type(exc).__name__}", file=sys.stderr)


def write_sysmon(state_dir, latest):
    """Append one integer sample per host and return the widget document."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "history.json"
    state = json.loads(path.read_text()) if path.exists() and path.stat().st_size else {}
    history, hosts = {}, {}
    for host in ("helios", "eos"):
        saved = state.get(host, {})
        cpu, mem = saved.get("cpu", []), saved.get("mem", [])
        values = latest[host]
        if values:
            values = [int(value + 0.5) for value in values]
            cpu = (cpu + values[:1])[-SYSMON_WIDGET_POINTS:]
            mem = (mem + values[1:])[-SYSMON_WIDGET_POINTS:]
        history[host] = {"cpu": cpu, "mem": mem}
        hosts[host] = {"online": bool(values), "cpu": values[0] if values else None,
                       "mem": values[1] if values else None, "cpu_hist": cpu, "mem_hist": mem}
    write_atomic(path, dump(history) + "\n")
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    content = dump({"updated_at": stamp, "hosts": hosts})
    write_atomic(state_dir / "latest.json", content + "\n")
    return content


def publish_sysmon(content):
    if not SYSMON_GIST_ID:
        return
    try:
        subprocess.run(
            ["gh", "api", "-X", "PATCH", f"/gists/{SYSMON_GIST_ID}", "--input", "-"],
            input=json.dumps({"files": {"sysmon.json": {"content": content}}}), text=True,
            stdout=subprocess.DEVNULL, timeout=45, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"sysmon gist: {type(exc).__name__}", file=sys.stderr)


class SysmonWidget:
    """Update the Scriptable widget's files and Gist once per clock minute."""

    def __init__(self, state_dir):
        self.state_dir = state_dir
        # Wait for the next minute, so a restart never adds an extra point.
        self.minute = int(time.time() // 60)
        self.publisher = None

    def tick(self, latest):
        minute = int(time.time() // 60)
        if minute == self.minute or None in latest.values():
            return
        self.minute = minute
        try:
            content = write_sysmon(self.state_dir, latest)
        except FETCH_ERRORS as exc:
            print(f"sysmon widget: {type(exc).__name__}", file=sys.stderr)
            return
        # A slow PATCH skips a minute. The next one carries the whole hour anyway.
        if not self.publisher or not self.publisher.is_alive():
            self.publisher = threading.Thread(target=publish_sysmon, args=(content,), daemon=True)
            self.publisher.start()


def sysmon_loop(dashboard, state_dir, interval=10):
    seed_sysmon(dashboard, state_dir)
    monitors = [HostMonitor("helios", read_helios, dashboard, interval),
                HostMonitor("eos", read_eos, dashboard, interval)]
    widget = SysmonWidget(state_dir)
    run_every(interval, [monitor.tick for monitor in monitors],
              lambda: widget.tick({monitor.host: monitor.latest for monitor in monitors}))


def main(argv=None):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api")
    api.add_argument("widget", type=Path)
    api.add_argument("dashboard", type=Path)
    browser = commands.add_parser("browser")
    browser.add_argument("dashboard", type=Path)
    browser.add_argument("script", type=Path)
    browser.add_argument("intervals", type=Path)
    gcp = commands.add_parser("gcp")
    gcp.add_argument("dashboard", type=Path)
    local = commands.add_parser("local-loop")
    local.add_argument("dashboard", type=Path)
    local.add_argument("--interval", type=float, default=10)
    local.add_argument("--dots-interval", type=float, default=60)
    local.add_argument("--once", action="store_true")
    sysmon = commands.add_parser("sysmon-loop")
    sysmon.add_argument("dashboard", type=Path)
    sysmon.add_argument("state_dir", type=Path)
    sysmon.add_argument("--interval", type=float, default=10)
    args = parser.parse_args(argv)
    (args.dashboard / "meters").mkdir(parents=True, exist_ok=True)
    if args.command == "api":
        update_api(args.widget, args.dashboard)
    elif args.command == "browser":
        update_browser_meters(args.dashboard, args.script, load_browser_intervals(args.intervals))
    elif args.command == "gcp":
        refresh_meters(args.dashboard, ("gcp", "gcpCredit"), fetch_gcp)
    elif args.command == "sysmon-loop":
        sysmon_loop(args.dashboard, args.state_dir, args.interval)
    elif args.once:
        for action in local_actions(args.dashboard):
            action()
    else:
        board_action, t3_action, dots_action, pick_action = local_actions(args.dashboard)
        run_every(args.interval, [
            (args.interval, board_action),
            (args.interval, t3_action),
            (args.interval, pick_action),
            (args.dots_interval, dots_action),
        ])


if __name__ == "__main__":
    main()
