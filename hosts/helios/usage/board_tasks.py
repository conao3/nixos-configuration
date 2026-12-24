"""Read work/ tasks from the local Vercel Board over HTTP.

The request and response are those of `vb tasks work/ --state <state> --json`,
without starting Node.js. Run as a script, it prints the number of tasks in
each given state, one per line.
"""
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BOARD_URL = "http://127.0.0.1:4100/api/board"
PAGE_SIZE = 500


def token():
    # vb serve signs a new token on every start, so read it for each request.
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    name = hashlib.sha256(BOARD_URL.encode()).hexdigest()[:32]
    return json.loads((config / "board/local" / f"{name}.json").read_text())["token"]


def task_page(state, after=None, timeout=10):
    query = {"channel": "work/", "state": state, "limit": PAGE_SIZE}
    if after is not None:
        query["after"] = after
    request = urllib.request.Request(
        f"{BOARD_URL}/tasks?{urllib.parse.urlencode(query)}",
        headers={"Authorization": f"Bearer {token()}"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        page = json.load(response)
    if not isinstance(page, dict) or not isinstance(page.get("tasks"), list):
        raise ValueError("Invalid board tasks")
    return page


def count_tasks(state):
    return len(task_page(state)["tasks"])


if __name__ == "__main__":
    for count in [count_tasks(state) for state in sys.argv[1:]]:
        print(count)
