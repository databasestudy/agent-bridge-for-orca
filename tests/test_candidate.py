"""Public input and output boundaries for the offline candidate check."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "benchmarks/check_candidate.py"


class CandidateInputs(unittest.TestCase):
    def test_reject_ambiguous_or_invalid_values_without_echo(self):
        with tempfile.TemporaryDirectory(prefix="private-fixture-") as tmp:
            root = Path(tmp).resolve()
            args = ["--home", root, "--backup-id", "a" * 32, "--manifest-sha256", "0" * 64]
            for invalid in (
                [],
                ["--home", ".", *args[2:]],
                ["--home", root / "..", *args[2:]],
                ["--ho", *args[1:]],
                [*args, "--home", root],
                [*args, "--backup-id", "b" * 32],
                [*args, "--manifest-sha256", "1" * 64],
                [*args[:3], "../private-fixture-", *args[4:]],
                [*args[:-1], "private-fixture-"],
                [*args, "--unknown", "private-fixture-"],
            ):
                with self.subTest(args=invalid):
                    result = subprocess.run(
                        [sys.executable, "-I", "-B", CLI, *invalid], cwd=root, capture_output=True, timeout=5
                    )
                    self.assertNotIn(b"private-fixture-", result.stderr + result.stdout)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(json.loads(result.stdout), {"schema": 1, "error": "invalid_arguments"})
            self.assertEqual(list(root.iterdir()), [])
