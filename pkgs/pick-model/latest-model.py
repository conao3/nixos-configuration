#!/usr/bin/env nix
#! nix shell nixpkgs#python3 --command python3
"""Pick the model ids with the highest version in a model series.

Model ids come from the arguments after the series, or from stdin (one id per line,
or JSON such as the output of T3 Code's orchestrator_capabilities, whose "id" fields
are read).

    latest-model.py fable claude-fable-5 claude-fable-5-2 claude-fable-5-1
    <capabilities.json latest-model.py fable

A version is the run of dot- or dash-separated numbers after the series name
(claude-fable-5-2 is 5.2, gpt-5.5 is 5.5), or before a terminal series name
(gpt-6.1-sol is 6.1). A trailing date (8 digits) is not part of the version.
Every id with the highest version is printed, one per line.
"""
import json
import re
import sys


def collect_ids(text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [line.strip() for line in text.splitlines() if line.strip()]
    ids = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("id"), str):
                ids.append(node["id"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return ids


def version(model_id, series):
    if not series:
        return None
    model_id = model_id.lower()
    series = re.escape(series.lower())
    match = re.search(rf"(?:^|[-/_.]){series}[-_]?(\d+(?:[-.]\d+)*)", model_id)
    if not match:
        match = re.search(rf"(?:^|[-/])(\d+(?:[-.]\d+)*)[-_]{series}$", model_id)
    if not match:
        return None
    parts = []
    for part in re.split(r"[-.]", match.group(1)):
        if len(part) >= 8:
            break
        parts.append(int(part))
    return tuple(parts) or None


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: latest-model.py SERIES [MODEL_ID...]  (ids from stdin when omitted)")
    series = sys.argv[1].lower()
    ids = sys.argv[2:] or collect_ids(sys.stdin.read())
    versions = {i: v for i in dict.fromkeys(ids) if (v := version(i, series))}
    if not versions:
        sys.exit(f"no model id of the series {series!r}")
    best = max(versions.values())
    for model_id, v in versions.items():
        if v == best:
            print(model_id)


if __name__ == "__main__":
    main()
