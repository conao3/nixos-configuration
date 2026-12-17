import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "check-protected-units.py"
)
SPEC = importlib.util.spec_from_file_location("check_protected_units", MODULE_PATH)
assert SPEC and SPEC.loader
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
UNIT = "tmux-server.service"


class FixtureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.before = self.root / "current"
        self.after = self.root / "candidate"
        self.before.mkdir()
        self.after.mkdir()

    def scope(self, toplevel, scope="user"):
        path = toplevel / "etc" / "systemd" / scope
        path.mkdir(parents=True, exist_ok=True)
        return path

    def run_main(self, args=None, **environ):
        out = io.StringIO()
        err = io.StringIO()
        args = [str(self.after)] if args is None else args
        with (
            patch.object(sys, "argv", ["protected-units", *args]),
            patch.object(guard, "CURRENT_SYSTEM", self.before),
            patch.dict(
                os.environ, {"PROTECTED_UNITS": "", "ALLOW_PROTECTED": "", **environ}
            ),
            patch.object(guard, "check_dry_activate", return_value=[]) as dry_run,
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = guard.main()
        return code, out.getvalue(), err.getvalue(), dry_run


class SnapshotTest(FixtureTest):
    def test_list_parser(self):
        self.assertEqual(
            guard.parse_unit_list(" x.service, y.service  , x.service, \nxyz.socket "),
            {"x.service", "y.service", "xyz.socket"},
        )

    def test_signature_nonfile_dangling_empty_and_mask(self):
        path = self.root / UNIT
        path.symlink_to("missing")
        self.assertEqual(guard.file_signature(path), "unresolved:missing")
        path.unlink()
        path.mkdir()
        self.assertTrue(guard.file_signature(path).startswith("nonfile:"))
        path.rmdir()
        path.touch()
        self.assertEqual(guard.file_signature(path), "masked")
        conf = self.root / "empty.conf"
        conf.touch()
        self.assertTrue(guard.file_signature(conf).startswith("sha256:"))
        path.unlink()
        path.symlink_to("/dev/null")
        self.assertEqual(guard.file_signature(path), "masked")

    def test_scope_snapshot_records_only_target_unit_details(self):
        scope = self.scope(self.after)
        (scope / UNIT).write_bytes(b"unit")
        dropin = scope / f"{UNIT}.d"
        dropin.mkdir()
        (dropin / "custom.conf").write_bytes(b"override")
        (dropin / "ignored.txt").write_bytes(b"irrelevant")
        (scope / "alias.service").symlink_to(UNIT)
        (scope / "unrelated.service").symlink_to("other.service")
        for suffix in (".wants", ".requires", ".upholds"):
            dep = scope / f"default.target{suffix}"
            dep.mkdir()
            (dep / UNIT).symlink_to(f"../{UNIT}")
        snap = guard.unit_snapshot(self.after, "user", UNIT)
        self.assertEqual(
            set(snap),
            {UNIT, f"{UNIT}.d/custom.conf", "alias/alias.service"}
            | {
                f"dep/default.target{suffix}/{UNIT}"
                for suffix in (".wants", ".requires", ".upholds")
            },
        )
        self.assertEqual(guard.unit_snapshot(self.after, "system", UNIT), {})

    def test_dependency_diff_in_symlinked_directory(self):
        for root in (self.before, self.after):
            scope = self.scope(root)
            deps = scope / "fixture-deps"
            deps.mkdir()
            (scope / "default.target.wants").symlink_to(
                "fixture-deps", target_is_directory=True
            )
            (deps / UNIT).symlink_to(
                "../original.service"
                if root == self.before
                else "../replacement.service"
            )
        code, _, err, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"{UNIT} (user unit modified)", err)


class GuardTest(FixtureTest):
    def test_usage_and_missing_candidate(self):
        self.assertIn("usage:", self.run_main([])[2])
        code, _, err, _ = self.run_main([str(self.root / "absent")])
        self.assertEqual(code, 2)
        self.assertIn("candidate not found", err)

    def test_unchanged_and_missing_current_system(self):
        code, out, _, runner = self.run_main([str(self.before)])
        self.assertEqual(code, 0)
        self.assertIn("system unchanged", out)
        runner.assert_not_called()
        self.before.rmdir()
        code, out, _, runner = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("skipping", out)
        runner.assert_not_called()

    def test_static_diff_add_remove_modify_and_named_override(self):
        (self.scope(self.before) / UNIT).write_bytes(b"before")
        (self.scope(self.after) / UNIT).write_bytes(b"after")
        (self.scope(self.before, "system") / "removed.service").write_bytes(b"before")
        (self.scope(self.after, "system") / "added.service").write_bytes(b"after")
        extra = "removed.service, added.service"
        code, _, err, runner = self.run_main(
            PROTECTED_UNITS=extra, ALLOW_PROTECTED="removed.service"
        )
        self.assertEqual(code, 1)
        self.assertIn(f"{UNIT} (user unit modified)", err)
        self.assertIn("added.service (system unit added)", err)
        self.assertNotIn("removed.service", err)
        runner.assert_called_once_with(self.after, {UNIT, "added.service"})
        self.assertIn(
            "removed.service (system unit removed)",
            self.run_main(PROTECTED_UNITS=extra)[2],
        )

    def test_preserves_existing_explicit_override_and_unchanged_unit_checks(self):
        for allow in ("1", UNIT):
            code, _, _, runner = self.run_main(ALLOW_PROTECTED=allow)
            self.assertEqual(code, 0)
            runner.assert_not_called()
        code, out, _, runner = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn(f"ok ({UNIT})", out)
        runner.assert_called_once_with(self.after, {UNIT})


class DryActivateTest(FixtureTest):
    def make_switch_file(self):
        path = self.after / "bin" / "switch-to-configuration"
        path.parent.mkdir()
        path.write_text("fixture; this must never run!\n", encoding="utf-8")
        return str(path)

    def test_only_mocked_subprocess_reads_stop_and_restart_on_both_streams(self):
        path = self.make_switch_file()
        result = subprocess.CompletedProcess(
            [],
            0,
            stdout=f"restarting the following units: {UNIT}, other.service\n",
            stderr="Stopping the following units: protected.service, another.service\n"
            "reloading the following units: protected.service",
        )
        with (
            patch.object(guard.os, "geteuid", return_value=1000),
            patch.object(guard, "find_sudo", return_value="/fixture/sudo"),
            patch.object(guard.subprocess, "run", return_value=result) as runner,
        ):
            hits = guard.check_dry_activate(self.after, {UNIT, "protected.service"})
        self.assertEqual(
            hits,
            [
                f"{UNIT} (dry-activate: restarting)",
                "protected.service (dry-activate: stopping)",
            ],
        )
        runner.assert_called_once_with(
            ["/fixture/sudo", "--", path, "dry-activate"],
            capture_output=True,
            text=True,
        )

    def test_missing_candidate_binary_or_helper_skips_without_subprocess(self):
        with patch.object(guard.subprocess, "run") as runner:
            self.assertEqual(guard.check_dry_activate(self.after, {UNIT}), [])
            self.make_switch_file()
            with (
                patch.object(guard.os, "geteuid", return_value=1000),
                patch.object(guard, "find_sudo", return_value=None),
            ):
                self.assertEqual(guard.check_dry_activate(self.after, {UNIT}), [])
        runner.assert_not_called()

    def test_failed_dry_activate_reports_warning(self):
        path = self.make_switch_file()
        err = io.StringIO()
        result = subprocess.CompletedProcess([], 2, stdout="", stderr="fixture error")
        with (
            patch.object(guard.os, "geteuid", return_value=0),
            patch.object(guard.subprocess, "run", return_value=result) as runner,
            redirect_stderr(err),
        ):
            self.assertEqual(guard.check_dry_activate(self.after, {UNIT}), [])
        self.assertIn("exited 2: fixture error", err.getvalue())
        runner.assert_called_once_with(
            [path, "dry-activate"], capture_output=True, text=True
        )


if __name__ == "__main__":
    unittest.main()
