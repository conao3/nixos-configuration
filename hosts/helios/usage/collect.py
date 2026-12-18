import datetime
import json
import math
import re
import subprocess
import sys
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


def history(data, period):
    # Keep the preceding week too, to locate resets just before the chart.
    cutoff = datetime.datetime.now(datetime.UTC).timestamp() - 2 * period
    points = []
    for point in data.get("history") or []:
        try:
            at = datetime.datetime.fromisoformat(point["at"]).timestamp()
            if at < cutoff:
                continue
            left = (
                float(point["u"])
                if "u" in point
                else 100 - float(point["weekly_percent_used"])
            )
            if math.isfinite(left):
                points.append((int(at * 1000), round(left, 2)))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return sorted(points)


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
        "history": history(data, period),
    }
    if short := data.get("five_hour"):
        item.update(short=remaining(short), shortReset=short["resets_at"])
    if name == "muse" and (tokens := data.get("additional_tokens")):
        item["tokens"] = int(tokens["tokens_left"])
    if name == "devin":
        item["end"] = data.get("plan_end")
    return item


def update(widget, output):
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
    items = json.loads(output.read_text())["items"] if output.exists() else {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            name: pool.submit(read, name, gist) for name, gist in sources.items()
        }
        for name, future in futures.items():
            try:
                items[name] = future.result()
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

    temp = output.with_suffix(".tmp")
    temp.write_text(
        json.dumps(
            {"at": now(), "items": items}, allow_nan=False, separators=(",", ":")
        )
    )
    temp.replace(output)


if __name__ == "__main__":
    update(Path(sys.argv[1]), Path(sys.argv[2]))
