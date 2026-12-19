import datetime
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def get(*args):
    return json.loads(subprocess.check_output(args, timeout=25))


def remaining(window):
    for key in ("used_percent", "utilization", "percent_used"):
        if key in window:
            return round(100 - float(window[key]), 2)
    raise ValueError("Missing usage percentage")


def read(name, gist):
    if name == "dots":
        queue = get("cwire", "dots", "status")
        return {
            "time": now(),
            "capacity": int(queue["Capacity"]),
            "jobs": len(queue["Jobs"]),
            "running": queue["WorkerRunning"],
        }

    data = get("gh", "gist", "view", gist, "--raw", "--filename", f"{name}-usage.json")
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


def record(items, key, sample):
    # Each row keeps the reset collected with it, so past rows keep their cycle.
    at = ms(sample["time"])
    cutoff = at - 2 * sample["period"]
    # Keep the measured plan percentage or USD amount, including cents.
    # A rounded percentage of credit left cannot recover the original charge.
    field, value = ("usageHistory", "used") if "used" in sample else ("history", "left")
    points = items.get(key, {}).get(field, [])
    if points and points[-1][0] > at:
        return
    sample[field] = [row for row in points if cutoff <= row[0] < at]
    reset = ms(sample["reset"]) if sample.get("reset") else None
    sample[field].append([at, sample[value], reset])
    items[key] = sample


def update_duet(state):
    items = state["items"]
    try:
        path = Path.home() / ".local/share/claude-usage/duet.json"
        plan = json.loads(path.read_text())
        if not isinstance(plan["used"], (int, float)):
            raise TypeError("Missing Duet share")
        plan["period"] = 604800000
        record(items, "duet", plan)
    except (OSError, ValueError, TypeError, KeyError):
        if "duet" in items:
            items["duet"]["error"] = True


def update_browser(state, attempt, keys, fetch):
    items = state["items"]
    # Throttle browser visits independently of the dashboard's 3-minute timer.
    current = int(time.time())
    if current - state.get(attempt, 0) < 14 * 60:
        return
    state[attempt] = current
    try:
        meters = fetch()
        for key in keys:
            record(items, key, meters[key])
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        print(f"{attempt}: {type(exc).__name__}", file=sys.stderr)
        for key in keys:
            if key in items:
                items[key]["error"] = True


def update(widget, output, script):
    sources = {
        name: gist
        for gist, name in re.findall(
            r"gist\.githubusercontent\.com/conao3/([a-f0-9]+)/raw/([a-z]+)-usage\.json",
            widget.read_text(),
        )
    }
    if not {"claude", "codex", "devin", "muse", "antigravity"} <= sources.keys():
        raise ValueError("Missing usage widget sources")
    sources["dots"] = None
    state = json.loads(output.read_text()) if output.exists() else {"items": {}}
    items = state["items"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            name: pool.submit(read, name, gist) for name, gist in sources.items()
        }
        for name, future in futures.items():
            try:
                item = future.result()
                if name == "dots":
                    items[name] = item
                else:
                    record(items, name, item)
            except (
                OSError,
                subprocess.SubprocessError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                print(f"{name}: {type(exc).__name__}", file=sys.stderr)
                if name in items:
                    items[name]["error"] = True

    update_duet(state)
    update_browser(
        state,
        "geminiAttempt",
        ("geminiFiveHour", "geminiWeek"),
        lambda: get(sys.executable, script, "gemini"),
    )
    update_browser(
        state,
        "promoAttempt",
        ("duetWeek", "duetDay"),
        lambda: get(sys.executable, script, "duet"),
    )
    state["at"] = now()
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(state, allow_nan=False, separators=(",", ":")))
    temp.replace(output)


if __name__ == "__main__":
    update(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
