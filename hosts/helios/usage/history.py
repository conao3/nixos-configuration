"""One systemd writer per series. Commit the archive before publishing the view."""
import json
import os
from pathlib import Path
import sys
import tempfile


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def append(state, limit, point):
    points = json.loads(state.read_bytes())["points"]
    archive = state.parent / "archive"
    archive.mkdir(mode=0o700, exist_ok=True)
    # Import the existing window once, including a Gist seed.
    seed = archive / "initial.jsonl"
    if not seed.exists():
        replace(seed, b"".join(encode(p) for p in points))
    day = archive / (point["at"][:10] + ".jsonl")
    replace(day, (day.read_bytes() if day.exists() else b"") + encode(point))
    replace(state, encode({"points": (points + [point])[-limit:]}))


def encode(value):
    return (json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n").encode()


if __name__ == "__main__":
    state, at, *values = sys.argv[1:]
    keys, limit = (("u",), 2880) if len(values) == 1 else (("o", "b", "r"), 1344)
    append(Path(state), limit, {"at": at, **dict(zip(keys, map(json.loads, values), strict=True))})
