"""Independent offline receipts for mixed routing and a deliberately wrong candidate."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_routing import ROOT

BENCH = ROOT / "benchmarks"


class ControlEvidence(unittest.TestCase):
    def evaluate(self, trial, code):
        with tempfile.TemporaryDirectory(prefix="controls ") as tmp:
            source = Path(tmp) / "evidence.json"
            raw = trial if isinstance(trial, bytes) else json.dumps(trial).encode()
            source.write_bytes(raw)
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", BENCH / "check_controls.py", source],
                cwd=tmp,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
            self.assertEqual(result.stderr, b"")
            self.assertNotIn(b"sensitive", result.stdout)
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(list(source.parent.iterdir()), [source])
            return json.loads(result.stdout)

    def sample(self):
        path = BENCH / "controls.example.json"
        self.assertTrue(path.is_file(), "Missing independent control receipts")
        return json.loads(path.read_bytes())

    def test_out_of_order_receipts_and_rejected_bad_candidate(self):
        trial = self.sample()
        self.assertEqual(trial["source"], "synthetic")
        for row in trial["dispatches"]:
            path = BENCH / "controls" / (row["case"] + ".md")
            self.assertEqual(row["spec_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual([r["answer"] for r in trial["receipts"]], ["8", "4", "17"])
        self.assertEqual(trial["receipts"][2]["decision"], "reject")
        self.assertEqual(trial["receipts"][2]["verified_answer"], "18")
        report = self.evaluate(trial, 0)
        self.assertEqual(report, {"schema": 1, "source": "synthetic", "matched": 3, "anomalies": []})
        trial["receipts"].reverse()
        trial["dispatches"].reverse()
        self.assertEqual(self.evaluate(trial, 0), report)

    def test_rejects_wrong_ownership_and_duplicate_mail(self):
        for key in ("run", "task", "dispatch"):
            with self.subTest(key=key):
                trial = self.sample()
                trial["receipts"][0][key] += 1
                result = self.evaluate(trial, 1)
                self.assertEqual(result["matched"], 2)
                self.assertIn("mix-full:missing_receipt", result["anomalies"])
                self.assertIn("unexpected_receipt", result["anomalies"])
        trial = self.sample()
        trial["receipts"].append(trial["receipts"][1])
        result = self.evaluate(trial, 1)
        self.assertEqual(result["matched"], 2)
        self.assertIn("mix-local:duplicate_receipt", result["anomalies"])

    def test_does_not_trust_success_or_a_rejection_without_correction(self):
        for i, fields, reason in (
            (0, {"answer": "sensitive"}, "mix-full:answer"),
            (1, {"decision": "reject"}, "mix-local:decision"),
            (2, {"decision": "accept"}, "reject:decision"),
            (2, {"verified_answer": "17"}, "reject:verification"),
            (2, {"answer": "18"}, "reject:answer"),
            (2, {"status": "failed"}, "reject:status"),
        ):
            with self.subTest(reason=reason):
                trial = self.sample()
                trial["receipts"][i].update(fields)
                self.assertEqual(self.evaluate(trial, 1)["anomalies"], [reason])

    def test_requires_all_three_controls_and_preserves_the_schedule(self):
        for index, change, reason in (
            (0, {"route": "full"}, "mix-local:route"),
            (1, {"route": "local"}, "mix-full:route"),
            (2, {"spec_sha256": "0" * 64}, "reject:spec"),
            (0, {"end_ms": 10}, "schedule"),
            (2, {"start_ms": 219}, "schedule"),
            (0, {"case": "mix-full"}, "cases"),
            (1, {"task": 11}, "identity"),
            (1, {"dispatch": 21}, "identity"),
            (1, {"run": 2}, "identity"),
        ):
            with self.subTest(change=change):
                trial = self.sample()
                trial["dispatches"][index].update(change)
                self.assertIn(reason, self.evaluate(trial, 1)["anomalies"])
        for table in ("dispatches", "receipts"):
            trial = self.sample()
            trial[table].pop()
            self.assertTrue(self.evaluate(trial, 1)["anomalies"])

    def test_invalid_input_is_not_returned(self):
        for raw in (b"{sensitive", b"[]", b'{"schema": 1, "schema": 2}', b"\xff"):
            self.assertEqual(self.evaluate(raw, 2), {"schema": 1, "error": "invalid_input"})
        for table, key, value in (
            ("dispatches", "run", True),
            ("dispatches", "start_ms", -1),
            ("dispatches", "end_ms", 0),
            ("dispatches", "case", "sensitive"),
            ("receipts", "answer", 4),
            ("receipts", "raw", "sensitive"),
        ):
            with self.subTest(key=key):
                trial = self.sample()
                trial[table][1][key] = value
                self.assertEqual(self.evaluate(trial, 2), {"schema": 1, "error": "invalid_input"})
