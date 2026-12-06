#!/usr/bin/env python3
"""Pre-switch guard that blocks NixOS switches touching protected systemd units.

Checks both:
1. Static unit diffs between /run/current-system and the candidate toplevel
   across `system` and `user` scopes (catches user units like tmux-server.service
   even when switch-to-configuration dry-activate only enumerates system units).
2. `switch-to-configuration dry-activate` stop/restart actions for system units.

Override with:
  ALLOW_PROTECTED=1 make switch
  ALLOW_PROTECTED="tmux-server.service" make switch
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_PROTECTED_UNITS = ("tmux-server.service",)
CURRENT_SYSTEM = Path("/run/current-system")
SCOPES = ("system", "user")
DEP_SUFFIXES = (".wants", ".requires", ".upholds")
DRY_ACTION_RE = re.compile(
    r"^(stopping|restarting) the following units:\s*(.+)$", re.IGNORECASE
)


def parse_unit_list(raw: str) -> set[str]:
    return {item.strip() for item in re.split(r"[\s,]+", raw) if item.strip()}


def file_signature(path: Path) -> str:
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError:
        target = os.readlink(path) if path.is_symlink() else ""
        return f"unresolved:{target}"
    if resolved == Path("/dev/null"):
        return "masked"
    if not resolved.is_file():
        return f"nonfile:{resolved}"
    data = resolved.read_bytes()
    if len(data) == 0 and not path.name.endswith(".conf"):
        return "masked"
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def unit_snapshot(toplevel: Path, scope: str, unit: str) -> dict[str, str]:
    unit_dir = toplevel / "etc" / "systemd" / scope
    if not unit_dir.is_dir():
        return {}
    snap: dict[str, str] = {}

    main = unit_dir / unit
    if main.exists() or main.is_symlink():
        snap[unit] = file_signature(main)

    dropin_dir = unit_dir / f"{unit}.d"
    if dropin_dir.is_dir():
        for entry in sorted(dropin_dir.iterdir()):
            if entry.name.endswith(".conf"):
                snap[f"{unit}.d/{entry.name}"] = file_signature(entry)

    for entry in sorted(unit_dir.iterdir()):
        name = entry.name
        if name != unit and entry.is_symlink():
            target = os.readlink(entry)
            if Path(target).name == unit:
                snap[f"alias/{name}"] = f"symlink:{target}"
        elif any(name.endswith(sfx) for sfx in DEP_SUFFIXES) and entry.is_dir():
            dep = entry / unit
            if dep.is_symlink():
                snap[f"dep/{name}/{unit}"] = f"symlink:{os.readlink(dep)}"

    return snap


def find_sudo() -> str | None:
    wrapper = Path("/run/wrappers/bin/sudo")
    if wrapper.is_file() and os.access(wrapper, os.X_OK):
        return str(wrapper)
    return shutil.which("sudo")


def check_dry_activate(candidate: Path, protected: set[str]) -> list[str]:
    switch_bin = candidate / "bin" / "switch-to-configuration"
    if not switch_bin.is_file():
        return []
    cmd: list[str]
    if os.geteuid() == 0:
        cmd = [str(switch_bin), "dry-activate"]
    else:
        sudo = find_sudo()
        if not sudo:
            return []
        cmd = [sudo, "--", str(switch_bin), "dry-activate"]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        print(
            f"protected-units: warning: dry-activate exited {proc.returncode}: {detail}",
            file=sys.stderr,
        )
        return []

    hits: list[str] = []
    combined = "\n".join(filter(None, (proc.stdout, proc.stderr)))
    for line in combined.splitlines():
        match = DRY_ACTION_RE.match(line.strip())
        if not match:
            continue
        action = match.group(1).lower()
        units = {u.strip() for u in match.group(2).split(",") if u.strip()}
        for unit in sorted(units & protected):
            hits.append(f"{unit} (dry-activate: {action})")
    return hits


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <candidate-toplevel>", file=sys.stderr)
        return 2

    candidate = Path(sys.argv[1]).resolve()
    if not candidate.is_dir():
        print(f"protected-units: candidate not found: {candidate}", file=sys.stderr)
        return 2

    if not CURRENT_SYSTEM.exists():
        print("protected-units: /run/current-system not found, skipping")
        return 0
    current = CURRENT_SYSTEM.resolve()

    extra = parse_unit_list(os.environ.get("PROTECTED_UNITS", ""))
    protected = set(DEFAULT_PROTECTED_UNITS) | extra

    allow_raw = os.environ.get("ALLOW_PROTECTED", "").strip()
    if allow_raw in {"1", "true", "yes", "all", "*"}:
        print(f"protected-units: bypassed via ALLOW_PROTECTED={allow_raw}")
        return 0
    allowed = parse_unit_list(allow_raw)
    enforced = protected - allowed

    if not enforced:
        print("protected-units: all protected units explicitly allowed")
        return 0

    if current == candidate:
        print("protected-units: ok (system unchanged)")
        return 0

    blocked: list[str] = []
    for scope in SCOPES:
        for unit in sorted(enforced):
            before = unit_snapshot(current, scope, unit)
            after = unit_snapshot(candidate, scope, unit)
            if before != after:
                if not before:
                    kind = "added"
                elif not after:
                    kind = "removed"
                else:
                    kind = "modified"
                blocked.append(f"{unit} ({scope} unit {kind})")

    blocked.extend(check_dry_activate(candidate, enforced))

    if blocked:
        print("ERROR: switch blocked by protected-unit guard:", file=sys.stderr)
        for item in blocked:
            print(f"  - {item}", file=sys.stderr)
        units_csv = ",".join(sorted({b.split()[0] for b in blocked}))
        print(
            f"Re-run with ALLOW_PROTECTED={units_csv} make switch (or ALLOW_PROTECTED=1) to proceed.",
            file=sys.stderr,
        )
        return 1

    checked = ", ".join(sorted(enforced))
    print(f"protected-units: ok ({checked})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
