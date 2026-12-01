#!/usr/bin/env python3
"""Poll the local Vercel Board (work/ channels) via vb and print the
snapshot JSON for the Boards monitoring dashboard: state tiles,
per-repo state mix, and the most recent activity.

Runs on helios against the local board instance (BOARD_URL is set by
the systemd unit to http://127.0.0.1:4100/api/board). The unit pipes
stdout into the dashboard Gist; nothing is written to disk here.
Ported from the Muse VM's workspace/board-monitor/snapshot.py.
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

VB = "/etc/profiles/per-user/conao/bin/vb"
# canceled is not fetched: canceled tasks are excluded from the snapshot
# (see the state == "canceled" skip below), and the canceled list grows
# unboundedly, which made its vb query time out on 2026-11-23.
STATES = ["blocked", "claimed", "ready", "waiting", "failed", "completed"]
TORONTO = ZoneInfo("America/Toronto")


def fetch(state):
    # vb lists tasks oldest first and pages at 50 by default; without
    # following the cursor the snapshot only ever saw the oldest page,
    # which hid every recent completion (found 2026-11-23: 197 completed
    # tasks exist, the snapshot counted 50). Follow --after to the end.
    tasks = []
    after = None
    for _ in range(40):
        cmd = [VB, "tasks", "work/", "--state", state, "--json", "--limit", "500"]
        if after is not None:
            cmd += ["--after", str(after)]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if out.returncode != 0:
            raise RuntimeError(f"vb tasks --state {state} failed: {out.stderr.strip()[:200]}")
        page = json.loads(out.stdout)
        tasks.extend(page["tasks"])
        after = page.get("cursor")
        if not after or not page["tasks"]:
            break
    return tasks


def activity_time(entry):
    last = entry.get("last")
    if isinstance(last, dict) and last.get("createdAt"):
        return last["createdAt"]
    return entry["message"]["createdAt"]


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main():
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24)
    by_id = {}
    for state in STATES:
        for entry in fetch(state):
            by_id[entry["message"]["id"]] = entry

    tiles = {"blocked": 0, "running": 0, "failed24h": 0, "done24h": 0}
    repos = {}
    for entry in by_id.values():
        msg = entry["message"]
        state = (msg.get("task") or {}).get("state") or msg["labels"].get("board.task")
        channel = msg["channel"]
        repo = channel[len("work/"):] if channel.startswith("work/") else channel
        recent = parse_ts(activity_time(entry)) >= cutoff
        if state == "blocked":
            tiles["blocked"] += 1
        elif state == "claimed":
            tiles["running"] += 1
        elif state == "failed" and recent:
            tiles["failed24h"] += 1
        elif state == "completed" and recent:
            tiles["done24h"] += 1
        if state == "canceled":
            continue
        row = repos.setdefault(repo, {"name": repo, "done": 0, "running": 0, "blocked": 0, "failed": 0, "open": 0})
        if state == "completed":
            row["done"] += 1
        elif state == "claimed":
            row["running"] += 1
        elif state == "blocked":
            row["blocked"] += 1
        elif state == "failed":
            row["failed"] += 1
        else:
            row["open"] += 1

    repo_rows = sorted(
        repos.values(),
        key=lambda r: (-(r["blocked"] + r["running"] + r["failed"] + r["open"]), -r["done"], r["name"]),
    )

    activity = []
    for entry in by_id.values():
        msg = entry["message"]
        state = (msg.get("task") or {}).get("state") or msg["labels"].get("board.task")
        channel = msg["channel"]
        repo = channel[len("work/"):] if channel.startswith("work/") else channel
        when = parse_ts(activity_time(entry))
        text = (msg.get("text") or "").strip()
        title = text.split("\n", 1)[0].strip() if text else ""
        if len(title) > 100:
            title = title[:100] + "…"
        bucket = {"completed": "done", "claimed": "running", "blocked": "blocked",
                  "failed": "failed"}.get(state, "open")
        activity.append((when, {
            "time": when.astimezone(TORONTO).isoformat(timespec="seconds"),
            "repo": repo,
            "state": bucket,
            "title": title,
        }))
    activity.sort(key=lambda p: p[0], reverse=True)
    recent = [row for _, row in activity[:15]]

    snapshot = {
        "updatedAt": now.astimezone(TORONTO).isoformat(timespec="seconds"),
        "tiles": tiles,
        "repos": repo_rows,
        "recent": recent,
    }
    print(json.dumps(snapshot, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
