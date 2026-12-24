#!/usr/bin/env python3
"""Stop chrome-devtools profiles that no agent has used for a while.

Nothing records when a profile was last used, so each run notes in a state file
when it first saw the profile idle. The stop commands run without --force: they
refuse if a session starts in the meantime.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

USAGE_FIELDS = ("Sessions", "ActiveSessions", "McpRequestsInFlight")


def cli(*args):
    return subprocess.run(
        ("chrome-devtools", *args), capture_output=True, text=True, timeout=90, check=True
    ).stdout


def idle_instance(daemon):
    """Identify the running profile if it is idle, or return None."""
    if daemon["Daemon"] == "ready":
        if any(daemon.get(field) != 0 for field in USAGE_FIELDS):
            return None
        return f"daemon:{daemon['Pid']}"
    status = json.loads(cli("profile", "get-profile-status", "--profile", daemon["Profile"]))
    return f"chrome:{status['Port']}" if status["Status"] == "ready" else None


def on_host_display(profile):
    status = json.loads(cli("profile", "get-profile-status", "--profile", profile))
    return status.get("Display") == "host"


def stop(profile, instance):
    if instance.startswith("daemon:"):
        cli("daemon", "stop-daemon", "--profile", profile)
    cli("profile", "stop-profile", "--profile", profile)


def load_state(path):
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def reap(state, keep, idle_seconds, now):
    """Stop profiles idle for idle_seconds and return the state for the next run."""
    following = {}
    for daemon in json.loads(cli("daemon", "get-daemon-status"))["Daemons"]:
        profile = daemon["Profile"]
        if profile in keep:
            continue
        try:
            instance = idle_instance(daemon)
            if instance is None:
                continue
            known = state.get(profile)
            since = now
            if isinstance(known, dict) and known.get("instance") == instance:
                since = min(now, known["idle_since"])
            if now - since < idle_seconds:
                following[profile] = {"instance": instance, "idle_since": since}
            elif on_host_display(profile):
                print(f"{profile}: idle on the host display, left running")
                following[profile] = {"instance": instance, "idle_since": since}
            else:
                stop(profile, instance)
                print(f"{profile}: stopped after {int(now - since) // 60} idle minutes")
        except subprocess.CalledProcessError as exc:
            print(f"{profile}: left running: {(exc.stderr or exc.stdout or '').strip()}", file=sys.stderr)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
            print(f"{profile}: left running: {type(exc).__name__}: {exc}", file=sys.stderr)
    return following


def main(argv=None):
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="append", default=[], help="profile that is never stopped")
    parser.add_argument("--idle-seconds", type=int, default=20 * 60)
    parser.add_argument("--state", type=Path, default=Path(runtime) / "chrome-devtools-idle.json")
    args = parser.parse_args(argv)
    save_state(args.state, reap(load_state(args.state), set(args.keep), args.idle_seconds, time.time()))


if __name__ == "__main__":
    main()
