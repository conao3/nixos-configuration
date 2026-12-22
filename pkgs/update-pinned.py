#!/usr/bin/env python3
"""Check and update hardcoded external package pins in pkgs/, overlays/, and flake.nix.

Usage:
  python3 pkgs/update-pinned.py --check [--json] [--only NAME ...]
  python3 pkgs/update-pinned.py --update [--only NAME ...]

Exit codes (--check):
  0: all tracked packages are up to date
  1: one or more tracked packages have newer upstream versions
  2: lookup or parse error
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]

# Files with fetch*/buildNpmPackage/buildGoModule that intentionally do NOT track
# an upstream release version here (enforced by pkgs/tests/test_update_pinned.py).
EXEMPT_FILES: dict[str, str] = {
    "pkgs/brave/make-brave.nix": "Updated daily by pkgs/brave/update.sh (ROUTINE.helios.md)",
    "pkgs/dashboard/frontend.nix": "Local workspace package (src = ./frontend); updated via package.json",
    "pkgs/speak.nix": "Static Piper ONNX voice model weights (unversioned)",
    "pkgs/voice-type.nix": "Static whisper.cpp GGML model weights (unversioned)",
    "overlays/crates-io-static.nix": "fetchurl URL rewrite shim, not a pinned package",
    "overlays/livecaptions.nix": "Static april-asr acoustic model weights (unversioned)",
}

# Tag/SHA-pinned flake.nix inputs tracked by this tool (enforced by test_update_pinned.py).
FLAKE_PINNED_INPUTS: dict[str, str] = {
    "agmsg": "agmsg",
    "cosense-cli": "cosense-cli",
}


@dataclass(frozen=True)
class PinnedPackage:
    name: str
    rel_path: str
    version_pattern: str
    source_kind: str  # gh_release | gh_semver_tag | npm | pypi | devin
    source_ref: str
    strip_prefix: str = ""
    optional: bool = False
    flake_input: str | None = None
    auto_update: bool = False  # True when standalone fetchurl updater is implemented


PACKAGES: tuple[PinnedPackage, ...] = (
    PinnedPackage(
        name="agmsg",
        rel_path="pkgs/agmsg.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="fujibee/agmsg",
        strip_prefix="v",
        flake_input="agmsg",
    ),
    PinnedPackage(
        name="bb-desktop",
        rel_path="pkgs/bb-desktop.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="get-bb/bb",
        strip_prefix="desktop-v",
        auto_update=True,
    ),
    PinnedPackage(
        name="bird",
        rel_path="pkgs/bird.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="npm",
        source_ref="@steipete/bird",
    ),
    PinnedPackage(
        name="birdclaw",
        rel_path="pkgs/birdclaw.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="npm",
        source_ref="birdclaw",
    ),
    PinnedPackage(
        name="cli-proxy-api-management-center",
        rel_path="pkgs/cli-proxy-api-management-center.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="router-for-me/Cli-Proxy-API-Management-Center",
        strip_prefix="v",
        auto_update=True,
    ),
    PinnedPackage(
        name="codex",
        rel_path="pkgs/codex.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="openai/codex",
        strip_prefix="rust-v",
        auto_update=True,
    ),
    PinnedPackage(
        name="cosense-cli",
        rel_path="pkgs/cosense-cli.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_semver_tag",
        source_ref="helpfeel/cosense-cli",
        strip_prefix="v",
        flake_input="cosense-cli",
    ),
    PinnedPackage(
        name="devin-cli",
        rel_path="pkgs/devin-cli.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="devin",
        source_ref="https://static.devin.ai/cli/current/manifest.json",
        auto_update=True,
    ),
    PinnedPackage(
        name="hermes-webui",
        rel_path="pkgs/hermes-webui.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="nesquena/hermes-webui",
        strip_prefix="v",
    ),
    PinnedPackage(
        name="lightpanda",
        rel_path="pkgs/lightpanda.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="lightpanda-io/browser",
        strip_prefix="v",
        auto_update=True,
    ),
    PinnedPackage(
        name="mo",
        rel_path="pkgs/mo.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="k1LoW/mo",
        strip_prefix="v",
        auto_update=True,
    ),
    PinnedPackage(
        name="portless",
        rel_path="pkgs/portless.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="npm",
        source_ref="portless",
        auto_update=True,
    ),
    PinnedPackage(
        name="t3code",
        rel_path="pkgs/t3code-unwrapped.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="pingdotgg/t3code",
        strip_prefix="v",
        optional=True,
    ),
    PinnedPackage(
        name="vercel-board",
        rel_path="pkgs/vercel-board.nix",
        version_pattern=r'version\s*=\s*"([^"]+)";',
        source_kind="npm",
        source_ref="@vercel/board",
    ),
    PinnedPackage(
        name="deck",
        rel_path="overlays/go.nix",
        version_pattern=r'pname\s*=\s*"deck";[\s\S]*?version\s*=\s*"([^"]+)";',
        source_kind="gh_release",
        source_ref="k1LoW/deck",
        strip_prefix="v",
    ),
    PinnedPackage(
        name="synchronicity",
        rel_path="overlays/modal.nix",
        version_pattern=r'synchronicity\s*=\s*pyprev\.synchronicity\.overridePythonAttrs[\s\S]*?version\s*=\s*"([^"]+)";',
        source_kind="pypi",
        source_ref="synchronicity",
    ),
    PinnedPackage(
        name="modal",
        rel_path="overlays/modal.nix",
        version_pattern=r'modal\s*=\s*pyprev\.modal\.overridePythonAttrs[\s\S]*?version\s*=\s*"([^"]+)";',
        source_kind="pypi",
        source_ref="modal",
    ),
)


def read_current_version(pkg: PinnedPackage, root: Path = REPO_ROOT) -> str | None:
    path = root / pkg.rel_path
    if not path.exists():
        if pkg.optional:
            return None
        raise FileNotFoundError(f"Missing tracked file: {pkg.rel_path}")
    text = path.read_text(encoding="utf-8")
    match = re.search(pkg.version_pattern, text)
    if match is None:
        raise ValueError(f"Could not extract version for {pkg.name} from {pkg.rel_path}")
    return match.group(1)


def _http_json(url: str, headers: dict[str, str] | None = None) -> dict | list:
    req_headers = {"User-Agent": "nixos-configuration-update-pinned"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _github_headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        try:
            proc = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                token = proc.stdout.strip()
        except FileNotFoundError:
            pass
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _semver_key(v: str) -> tuple[int, ...]:
    parts = [int(x) for x in re.findall(r"\d+", v)]
    return tuple(parts)


def fetch_latest_version(pkg: PinnedPackage) -> str:
    if pkg.source_kind == "gh_release":
        data = _http_json(
            f"https://api.github.com/repos/{pkg.source_ref}/releases/latest",
            headers=_github_headers(),
        )
        tag = str(data["tag_name"])
        return tag.removeprefix(pkg.strip_prefix) if pkg.strip_prefix else tag
    if pkg.source_kind == "gh_semver_tag":
        data = _http_json(
            f"https://api.github.com/repos/{pkg.source_ref}/tags?per_page=30",
            headers=_github_headers(),
        )
        prefix = pkg.strip_prefix
        candidates = []
        for item in data:
            name = str(item["name"])
            raw = name.removeprefix(prefix) if prefix else name
            if re.fullmatch(r"\d+(?:\.\d+)+", raw):
                candidates.append(raw)
        if not candidates:
            raise ValueError(f"No stable semver tags found for {pkg.source_ref}")
        return max(candidates, key=_semver_key)
    if pkg.source_kind == "npm":
        data = _http_json(
            f"https://registry.npmjs.org/{pkg.source_ref}",
            headers={"Accept": "application/vnd.npm.install-v1+json"},
        )
        return str(data["dist-tags"]["latest"])
    if pkg.source_kind == "pypi":
        data = _http_json(f"https://pypi.org/pypi/{pkg.source_ref}/json")
        return str(data["info"]["version"])
    if pkg.source_kind == "devin":
        data = _http_json(pkg.source_ref)
        return str(data["version"])
    raise ValueError(f"Unknown source_kind: {pkg.source_kind}")


def is_outdated(current: str, latest: str) -> bool:
    if current == latest:
        return False
    # Nightly/unstable suffixes (e.g. 0.1.12-nightly... vs 0.1.17)
    cur_base = current.split("-", 1)[0]
    lat_base = latest.split("-", 1)[0]
    if re.fullmatch(r"\d+(?:\.\d+)+", cur_base) and re.fullmatch(r"\d+(?:\.\d+)+", lat_base):
        cur_k, lat_k = _semver_key(cur_base), _semver_key(lat_base)
        if cur_k != lat_k:
            return cur_k < lat_k
        # Same numeric base: pre-release/unstable is older than stable
        return "-" in current and "-" not in latest
    return current != latest


def _nix_sri_for_url(url: str) -> str:
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tmp = Path(tf.name)
    try:
        subprocess.run(["curl", "-fsSL", "-o", str(tmp), url], check=True)
        out = subprocess.check_output(["nix", "hash", "file", "--sri", str(tmp)], text=True).strip()
        return out
    finally:
        tmp.unlink(missing_ok=True)


def _hex_to_sri(hex_sha256: str) -> str:
    return subprocess.check_output(
        ["nix", "hash", "convert", "--hash-algo", "sha256", "--to", "sri", hex_sha256],
        text=True,
    ).strip()


def _hex_sha256_for_url(url: str) -> str:
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tmp = Path(tf.name)
    try:
        subprocess.run(["curl", "-fsSL", "-o", str(tmp), url], check=True)
        out = subprocess.check_output(["sha256sum", str(tmp)], text=True).strip()
        return out.split()[0]
    finally:
        tmp.unlink(missing_ok=True)


def update_package(pkg: PinnedPackage, latest: str, root: Path = REPO_ROOT) -> str:
    path = root / pkg.rel_path
    text = path.read_text(encoding="utf-8")

    if pkg.name == "bb-desktop":
        url = f"https://github.com/get-bb/bb/releases/download/desktop-v{latest}/bb-{latest}-x86_64.AppImage"
        h = _nix_sri_for_url(url)
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        text = re.sub(r'(hash\s*=\s*)"sha256-[^"]+";', rf'\1"{h}";', text, count=1)
    elif pkg.name == "cli-proxy-api-management-center":
        url = f"https://github.com/router-for-me/Cli-Proxy-API-Management-Center/releases/download/v{latest}/management.html"
        h = _nix_sri_for_url(url)
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        text = re.sub(r'(url\s*=\s*)"https://github\.com/router-for-me/[^"]+";', rf'\1"{url}";', text, count=1)
        text = re.sub(r'(hash\s*=\s*)"sha256-[^"]+";', rf'\1"{h}";', text, count=1)
    elif pkg.name == "codex":
        url = f"https://github.com/openai/codex/releases/download/rust-v{latest}/codex-package-x86_64-unknown-linux-musl.tar.gz"
        hex_hash = _hex_sha256_for_url(url)
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        text = re.sub(r'(url\s*=\s*)"https://github\.com/openai/codex/releases/download/[^"]+";', rf'\1"{url}";', text, count=1)
        text = re.sub(r'(sha256\s*=\s*)"[0-9a-f]+";', rf'\1"{hex_hash}";', text, count=1)
        text = re.sub(r"grep -F '[0-9.]+'", f"grep -F '{latest}'", text, count=1)
    elif pkg.name == "devin-cli":
        manifest = _http_json(pkg.source_ref)
        platforms = manifest["platforms"]
        mapping = {
            "x86_64-unknown-linux": _hex_to_sri(platforms["x86_64-unknown-linux"]["sha256"]),
            "aarch64-unknown-linux": _hex_to_sri(platforms["aarch64-unknown-linux"]["sha256"]),
            "aarch64-apple-darwin": _hex_to_sri(platforms["aarch64-apple-darwin"]["sha256"]),
        }
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        for target, sri in mapping.items():
            text = re.sub(
                rf'(target\s*=\s*"{re.escape(target)}";\s*hash\s*=\s*)"sha256-[^"]+";',
                rf'\1"{sri}";',
                text,
                count=1,
            )
    elif pkg.name == "lightpanda":
        url = f"https://github.com/lightpanda-io/browser/releases/download/{latest}/lightpanda-x86_64-linux"
        h = _nix_sri_for_url(url)
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        text = re.sub(r'(hash\s*=\s*)"sha256-[^"]+";', rf'\1"{h}";', text, count=1)
    elif pkg.name == "mo":
        linux_h = _nix_sri_for_url(f"https://github.com/k1LoW/mo/releases/download/v{latest}/mo_v{latest}_linux_amd64.tar.gz")
        darwin_h = _nix_sri_for_url(f"https://github.com/k1LoW/mo/releases/download/v{latest}/mo_v{latest}_darwin_arm64.zip")
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        hashes = iter([linux_h, darwin_h])
        text = re.sub(r'(hash\s*=\s*)"sha256-[^"]+";', lambda m: f'{m.group(1)}"{next(hashes)}";', text, count=2)
    elif pkg.name == "portless":
        url = f"https://registry.npmjs.org/portless/-/portless-{latest}.tgz"
        h = _nix_sri_for_url(url)
        text = re.sub(r'(version\s*=\s*)"[^"]+";', rf'\1"{latest}";', text, count=1)
        text = re.sub(r'(hash\s*=\s*)"sha256-[^"]+";', rf'\1"{h}";', text, count=1)
    else:
        return f"manual-update-required ({pkg.rel_path})"

    path.write_text(text, encoding="utf-8")
    return f"updated {pkg.rel_path} -> {latest}"


def check_all(
    packages: tuple[PinnedPackage, ...] = PACKAGES,
    root: Path = REPO_ROOT,
    fetcher: Callable[[PinnedPackage], str] = fetch_latest_version,
) -> list[dict]:
    active = []
    for pkg in packages:
        current = read_current_version(pkg, root=root)
        if current is not None:
            active.append((pkg, current))

    results: list[dict] = []

    def _one(item: tuple[PinnedPackage, str]) -> dict:
        pkg, current = item
        try:
            latest = fetcher(pkg)
            outdated = is_outdated(current, latest)
            return {
                "name": pkg.name,
                "file": pkg.rel_path,
                "current": current,
                "latest": latest,
                "status": "outdated" if outdated else "ok",
                "auto_update": pkg.auto_update,
            }
        except Exception as exc:
            return {
                "name": pkg.name,
                "file": pkg.rel_path,
                "current": current,
                "latest": None,
                "status": "error",
                "error": str(exc),
                "auto_update": pkg.auto_update,
            }

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_one, active))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Check tracked packages against upstream")
    mode.add_argument("--update", action="store_true", help="Update outdated auto-updatable packages in place")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--only", nargs="*", help="Filter to specific package names")
    args = parser.parse_args(argv)

    selected = PACKAGES
    if args.only:
        wanted = set(args.only)
        selected = tuple(p for p in PACKAGES if p.name in wanted)
        unknown = wanted - {p.name for p in selected}
        if unknown:
            print(f"Unknown package(s): {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2

    results = check_all(selected)
    errors = [r for r in results if r["status"] == "error"]
    outdated = [r for r in results if r["status"] == "outdated"]

    if args.update:
        pkg_map = {p.name: p for p in selected}
        actions = []
        for r in outdated:
            pkg = pkg_map[r["name"]]
            if pkg.auto_update:
                msg = update_package(pkg, r["latest"])
                actions.append({"name": r["name"], "action": msg})
            else:
                actions.append({"name": r["name"], "action": f"manual update needed ({r['current']} -> {r['latest']} in {r['file']})"})
        if args.json:
            print(json.dumps({"results": results, "actions": actions}, indent=2))
        else:
            if not actions and not errors:
                print(f"All {len(results)} pinned packages are up to date.")
            for a in actions:
                print(f"  {a['name']}: {a['action']}")
            for e in errors:
                print(f"  ERROR {e['name']}: {e['error']}", file=sys.stderr)
        return 2 if errors else (1 if any("manual update needed" in a["action"] for a in actions) else 0)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            if r["status"] == "ok":
                print(f"OK       {r['name']:32s} {r['current']} ({r['file']})")
            elif r["status"] == "outdated":
                mode_tag = "auto" if r["auto_update"] else "manual"
                print(f"OUTDATED {r['name']:32s} {r['current']} -> {r['latest']} [{mode_tag}] ({r['file']})")
            else:
                print(f"ERROR    {r['name']:32s} {r['current']} ({r['error']})", file=sys.stderr)
        print(f"\nSummary: {len(results)} checked, {len(outdated)} outdated, {len(errors)} errors")

    if errors:
        return 2
    return 1 if outdated else 0


if __name__ == "__main__":
    sys.exit(main())
