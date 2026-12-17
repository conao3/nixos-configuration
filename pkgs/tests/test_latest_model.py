import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "pick-model" / "latest-model.py"
SPEC = importlib.util.spec_from_file_location("latest_model", MODULE_PATH)
assert SPEC and SPEC.loader
latest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(latest)


class ModelIdTest(unittest.TestCase):
    def test_plain_lines_trim_whitespace_and_skip_blanks(self):
        self.assertEqual(
            latest.collect_ids(" \n test-neon-1\n\t test-neon-2 \n"),
            ["test-neon-1", "test-neon-2"],
        )

    def test_nested_json_uses_only_string_id_fields(self):
        text = '{"providers":[{"id":"first","models":[{"id":"second"},{"id":2}]}],"other":"ignored"}'
        self.assertEqual(latest.collect_ids(text), ["first", "second"])
        for text in ('"plain string"', "null", "[]"):
            self.assertEqual(latest.collect_ids(text), [])

    def test_model_versions_support_expected_separators_and_snapshot_dates(self):
        for model, series, version in (
            ("test-neon-5-2-20261130", "neon", (5, 2)),
            ("test/neon_5.10", "NEON", (5, 10)),
            ("test-6.1-sol", "sol", (6, 1)),
            ("neon5", "neon", (5,)),
            ("gpt-4o", "gpt", (4,)),
            ("test-neon-5.10-preview", "neon", (5, 10)),
        ):
            with self.subTest(model=model, series=series):
                self.assertEqual(latest.version(model, series), version)

    def test_rejects_partial_series_names_dates_and_empty_series(self):
        for model, series in (
            ("test-superneon-9", "neon"),
            ("test-neon-20261130", "neon"),
            ("test-7", ""),
        ):
            with self.subTest(model=model, series=series):
                self.assertIsNone(latest.version(model, series))


class CliTest(unittest.TestCase):
    def run_cli(self, *args, stdin=""):
        return subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), *args],
            input=stdin,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_prints_highest_ids_in_input_order_without_duplicates(self):
        result = self.run_cli(
            "NEON", "neon-5.2", "neon-5.10-latest", "neon-5.10", "neon-5.10"
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (0, "neon-5.10-latest\nneon-5.10\n", ""),
        )

    def test_json_and_lines_via_stdin(self):
        for text in (
            '{"models":[{"id":"neon-1"},{"id":"neon-2"}]}',
            "neon-1\nneon-2\n",
        ):
            result = self.run_cli("neon", stdin=text)
            self.assertEqual(
                (result.returncode, result.stdout, result.stderr), (0, "neon-2\n", "")
            )

    def test_no_matches_and_usage(self):
        result = self.run_cli("neon", "other-1")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no model id", result.stderr)
        result = self.run_cli()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("usage: latest-model.py", result.stderr)


if __name__ == "__main__":
    unittest.main()
