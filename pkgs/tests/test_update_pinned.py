"""Structural coverage and unit tests for pkgs/update-pinned.py.

Ensures no hardcoded external dependency in pkgs/, overlays/, or flake.nix
can silently escape tracking in pkgs/update-pinned.py.
"""

from __future__ import annotations

import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "pkgs" / "update-pinned.py"

EXTERNAL_FETCHER_RE = re.compile(
    r"\b(?:fetchurl|fetchFromGitHub|fetchzip|fetchTarball|fetchPypi|fetchCrate|buildNpmPackage|buildGoModule)\b"
)
FLAKE_URL_RE = re.compile(r'([A-Za-z0-9_-]+)\.url\s*=\s*"([^"]+)"')
PINNED_REF_RE = re.compile(r"(?:/v?\d+\.\d+|/[0-9a-f]{7,40}\b)")


def load_module():
    spec = importlib.util.spec_from_file_location("update_pinned", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class UpdatePinnedCoverageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_module()

    def test_every_external_fetcher_nix_file_is_tracked_or_exempt(self) -> None:
        tracked = {p.rel_path for p in self.mod.PACKAGES}
        exempt = set(self.mod.EXEMPT_FILES)
        overlap = tracked & exempt
        self.assertEqual(overlap, set(), f"Files listed in both PACKAGES and EXEMPT_FILES: {overlap}")

        untracked: list[str] = []
        for sub in ("pkgs", "overlays"):
            for path in sorted((REPO_ROOT / sub).rglob("*.nix")):
                rel = str(path.relative_to(REPO_ROOT))
                if EXTERNAL_FETCHER_RE.search(path.read_text(encoding="utf-8", errors="ignore")):
                    if rel not in tracked and rel not in exempt:
                        untracked.append(rel)

        self.assertEqual(
            untracked,
            [],
            "Untracked Nix files with external fetchers/builders found. "
            f"Register them in pkgs/update-pinned.py PACKAGES or EXEMPT_FILES: {untracked}",
        )

    def test_no_stale_exempt_or_non_optional_tracked_files(self) -> None:
        for rel in self.mod.EXEMPT_FILES:
            self.assertTrue((REPO_ROOT / rel).exists(), f"Stale EXEMPT_FILES entry: {rel}")
        for pkg in self.mod.PACKAGES:
            if not pkg.optional:
                self.assertTrue((REPO_ROOT / pkg.rel_path).exists(), f"Missing tracked file: {pkg.rel_path}")

    def test_all_tracked_packages_parse_current_version(self) -> None:
        for pkg in self.mod.PACKAGES:
            ver = self.mod.read_current_version(pkg, root=REPO_ROOT)
            if not pkg.optional:
                self.assertIsNotNone(ver, f"No version parsed for {pkg.name}")
                self.assertTrue(len(ver) > 0)

    def test_every_tag_or_sha_pinned_flake_input_is_tracked(self) -> None:
        flake_text = (REPO_ROOT / "flake.nix").read_text(encoding="utf-8")
        found: dict[str, str] = {}
        for m in FLAKE_URL_RE.finditer(flake_text):
            name, url = m.group(1), m.group(2)
            # Ignore standard NixOS release channel branch pins (e.g. nixos-26.11)
            if "nixos-" in url:
                continue
            if PINNED_REF_RE.search(url):
                found[name] = url

        missing = set(found) - set(self.mod.FLAKE_PINNED_INPUTS)
        self.assertEqual(
            missing,
            set(),
            f"Tag/SHA-pinned flake.nix inputs missing from FLAKE_PINNED_INPUTS: { {k: found[k] for k in missing} }",
        )
        # Verify flake.nix pinned tags match their pkg version
        pkg_by_name = {p.name: p for p in self.mod.PACKAGES}
        for inp, pkg_name in self.mod.FLAKE_PINNED_INPUTS.items():
            if inp in found:
                ver = self.mod.read_current_version(pkg_by_name[pkg_name], root=REPO_ROOT)
                self.assertIn(
                    ver,
                    found[inp],
                    f"flake.nix input {inp} ({found[inp]}) disagrees with {pkg_name} version {ver}",
                )

    def test_is_outdated_semantics(self) -> None:
        fn = self.mod.is_outdated
        self.assertFalse(fn("1.0.10", "1.0.10"))
        self.assertTrue(fn("1.0.4", "1.0.10"))
        self.assertFalse(fn("1.0.10", "1.0.4"))
        self.assertTrue(fn("0.1.12-nightly.20261122.5111", "0.1.17"))
        self.assertTrue(fn("0.1.17-nightly.20261220.1", "0.1.17"))
        self.assertFalse(fn("0.1.17", "0.1.17-nightly.20261220.1"))
        self.assertTrue(fn("3000.14.30821", "3000.17.27"))

    def test_check_all_with_mock_fetcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkgs").mkdir()
            (root / "pkgs/demo.nix").write_text('version = "1.0.0";\n', encoding="utf-8")
            pkg = self.mod.PinnedPackage(
                name="demo",
                rel_path="pkgs/demo.nix",
                version_pattern=r'version\s*=\s*"([^"]+)";',
                source_kind="npm",
                source_ref="demo",
            )
            ok = self.mod.check_all((pkg,), root=root, fetcher=lambda _: "1.0.0")
            self.assertEqual(ok[0]["status"], "ok")
            outdated = self.mod.check_all((pkg,), root=root, fetcher=lambda _: "1.2.0")
            self.assertEqual(outdated[0]["status"], "outdated")


if __name__ == "__main__":
    unittest.main()
