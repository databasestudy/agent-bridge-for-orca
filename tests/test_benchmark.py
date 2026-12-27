"""Offline benchmark protocol. The examples never dispatch a task."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_contract import guard
from test_routing import ROOT, g

BENCH = ROOT / "benchmarks"
EXAMPLE = BENCH / "example.json"
ANSWERS = {"ledger": "10", "order": "B,D,A", "overlap": "2", "trace": "7", "boundary": "0"}


class Benchmark(unittest.TestCase):
    def test_fixed_pairs_are_guarded_read_only_tasks(self):
        cases = BENCH / "cases"
        self.assertCountEqual([p.stem for p in cases.glob("*.md")], ANSWERS, "Missing benchmark cases")
        self.assertTrue(EXAMPLE.is_file(), "Missing paired example")
        trial = json.loads(EXAMPLE.read_bytes())
        self.assertEqual((trial["schema"], trial["source"]), (1, "synthetic"))
        self.assertEqual((trial["model"], trial["effort"]), ("fixture-v1", "medium"))
        self.assertCountEqual(
            [(s["group"], s["case"]) for s in trial["samples"]],
            [(group, case) for group in ("full", "local") for case in ANSWERS],
        )
        for s in trial["samples"]:
            path = cases / (s["case"] + ".md")
            spec = path.read_text("utf8")
            self.assertIn("任务类型：READONLY", spec)
            self.assertEqual(g.classify(spec), "local")
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), s["spec_sha256"])
            self.assertEqual((s["model"], s["effort"]), ("fixture-v1", "medium"))
            self.assertEqual(s["receipt"]["answer"], ANSWERS[s["case"]])
            command = (
                "& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local "
                f'--spec-file "{path}" --worktree current --agent codex --model fixture-v1 --effort medium --json'
            )
            for cmd, expected in ((command, "allow"), (command.replace("--effort medium", ""), "deny")):
                payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
                self.assertEqual(guard["evaluate"](payload)[0], expected)

    def report(self, trial, code=0, *options):
        with tempfile.TemporaryDirectory(prefix="合成 统计 ") as tmp:
            path = Path(tmp) / "run.json"
            data = trial if isinstance(trial, bytes) else json.dumps(trial).encode()
            path.write_bytes(data)
            script = BENCH / "report.py"
            self.assertTrue(script.is_file(), "Missing benchmark reporting CLI")
            p = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", script, path, *options],
                cwd=tmp,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
            self.assertEqual(p.stderr, b"")
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            self.assertEqual(path.read_bytes(), data)
            return json.loads(p.stdout)

    def test_minimum_savings_requires_all_three_metrics(self):
        trial = json.loads(EXAMPLE.read_bytes())
        self.assertNotIn("performance", self.report(trial))
        limits = ("--minimum-savings", "20", "10", "0")
        result = self.report(trial, 1, *limits)
        self.assertEqual(result["source"], "synthetic")
        self.assertEqual(result["anomalies"], [])
        self.assertEqual(
            result["performance"],
            {
                "minimum_pct": {"total_tokens": 20, "worker_ms": 10, "elapsed_ms": 0},
                "met": {"total_tokens": True, "worker_ms": True, "elapsed_ms": False},
                "passed": False,
            },
        )
        trial["samples"][8]["end_ms"] = 8400
        self.assertTrue(self.report(trial, 0, *limits)["performance"]["passed"])
        self.assertFalse(self.report(trial, 1, "--minimum-savings", "21", "0", "0")["performance"]["passed"])

    def test_minimum_savings_never_rounds_up_to_a_pass(self):
        trial = json.loads(EXAMPLE.read_bytes())
        trial["samples"][8]["end_ms"] = 8400
        for sample in trial["samples"]:
            for key in ("input_tokens", "output_tokens", "worker_ms", "start_ms", "end_ms"):
                sample[key] *= 100
        trial["samples"][5]["output_tokens"] += 1
        trial["samples"][5]["worker_ms"] += 1
        trial["samples"][8]["end_ms"] += 1
        report = self.report(trial, 1, "--minimum-savings", "20", "10", "0")
        self.assertEqual(report["savings_pct"], {"total_tokens": 20, "worker_ms": 10, "elapsed_ms": 0})
        self.assertEqual(
            report["performance"]["met"], dict(total_tokens=False, worker_ms=False, elapsed_ms=False)
        )

    def test_minimum_savings_blocks_incomparable_trials(self):
        for defect in ("missing", "wrong_answer", "zero_base"):
            with self.subTest(defect=defect):
                trial = json.loads(EXAMPLE.read_bytes())
                rows = trial["samples"]
                rows[8]["end_ms"] = 8400
                if defect == "missing":
                    rows.pop()
                elif defect == "wrong_answer":
                    rows[0]["receipt"]["answer"] = "wrong"
                else:
                    for row in rows:
                        row["worker_ms"] = 0
                result = self.report(trial, 1, "--minimum-savings", "20", "10", "0")
                self.assertIsNone(result["performance"]["passed"])
                self.assertIsNone(result["performance"]["met"])

    def test_minimum_savings_rejects_invalid_limits(self):
        trial = json.loads(EXAMPLE.read_bytes())
        for value in ("-1", "101", "19.99", "unknown"):
            with self.subTest(value=value):
                result = self.report(trial, 2, "--minimum-savings", "20", value, "0")
                self.assertEqual(result["error"], "invalid_threshold")
        limits = ("--minimum-savings", "20", "10", "0")
        self.assertEqual(self.report(trial, 2, *limits, *limits)["error"], "invalid_threshold")

    def test_parallel_elapsed_and_inclusive_cache(self):
        trial = json.loads(EXAMPLE.read_bytes())
        report = self.report(trial)
        self.assertEqual((report["schema"], report["source"]), (1, "synthetic"))
        self.assertEqual((report["model"], report["effort"]), ("fixture-v1", "medium"))
        self.assertEqual(report["anomalies"], [])
        for group, expected in (
            ("full", (600, 240, 100, 700, 7000, 3400)),
            ("local", (460, 110, 100, 560, 6300, 3570)),
        ):
            row = report["groups"][group]
            fields = (
                "input_tokens",
                "cached_input_tokens",
                "output_tokens",
                "total_tokens",
                "worker_ms",
                "elapsed_ms",
            )
            self.assertEqual(tuple(row[k] for k in fields), expected)
            for key in ("planned", "observed", "received", "matched", "succeeded", "correct"):
                self.assertEqual(row[key], 5, key)
            self.assertEqual((row["receipt_pct"], row["accuracy_pct"]), (100, 100))
        self.assertEqual(report["savings_pct"], {"total_tokens": 20, "worker_ms": 10, "elapsed_ms": -5})
        trial["samples"].reverse()
        self.assertEqual(self.report(trial), report)

    def test_zero_baseline_is_not_a_saving(self):
        trial = json.loads(EXAMPLE.read_bytes())
        for s in trial["samples"][:5]:
            s.update(input_tokens=0, cached_input_tokens=0, output_tokens=0, worker_ms=0)
        report = self.report(trial)
        self.assertIsNone(report["savings_pct"]["total_tokens"])
        self.assertIsNone(report["savings_pct"]["worker_ms"])
        self.assertEqual(report["savings_pct"]["elapsed_ms"], -5)

    def test_failed_receipts_still_cost_time_and_tokens(self):
        trial = json.loads(EXAMPLE.read_bytes())
        rows = trial["samples"]
        rows[5]["receipt"]["answer"] = "wrong-secret"
        rows[6]["receipt"]["status"] = "failed"
        rows[7]["receipt"] = None
        rows[8]["receipt"]["ref"] = 1  # An answer from the other arm cannot pass.
        rows[9]["receipt"]["status"] = "timeout"
        report = self.report(trial, 1)
        self.assertIsNone(report["savings_pct"])
        self.assertNotIn("wrong-secret", json.dumps(report))
        self.assertCountEqual(
            [(a["row"], a["reason"]) for a in report["anomalies"]],
            [
                (6, "wrong_answer"),
                (7, "failed"),
                (8, "missing_receipt"),
                (9, "wrong_receipt"),
                (10, "timeout"),
            ],
        )
        local = report["groups"]["local"]
        self.assertEqual((local["observed"], local["received"], local["matched"]), (5, 4, 3))
        self.assertEqual((local["succeeded"], local["correct"]), (1, 0))
        self.assertEqual((local["receipt_pct"], local["accuracy_pct"]), (60, 0))
        self.assertEqual((local["total_tokens"], local["worker_ms"], local["elapsed_ms"]), (560, 6300, 3570))

    def test_unavailable_measurements_do_not_become_zero(self):
        trial = json.loads(EXAMPLE.read_bytes())
        trial["samples"][0].update(receipt=None, worker_ms=None, input_tokens=None, cached_input_tokens=None)
        report = self.report(trial, 1)
        self.assertIsNone(report["savings_pct"])
        self.assertCountEqual(
            [a["reason"] for a in report["anomalies"]], ["missing_receipt", "missing_metrics"]
        )
        full = report["groups"]["full"]
        for key in ("input_tokens", "cached_input_tokens", "total_tokens", "worker_ms"):
            self.assertIsNone(full[key])
        self.assertEqual((full["output_tokens"], full["elapsed_ms"], full["accuracy_pct"]), (100, 3400, 80))

    def test_missing_arm_is_explicit(self):
        trial = json.loads(EXAMPLE.read_bytes())
        trial["samples"] = trial["samples"][:5]
        report = self.report(trial, 1)
        self.assertIsNone(report["savings_pct"])
        self.assertCountEqual(
            [(a["row"], a["case"], a["group"], a["reason"]) for a in report["anomalies"]],
            [(None, case, "local", "missing_case") for case in ANSWERS],
        )
        local = report["groups"]["local"]
        self.assertEqual((local["planned"], local["observed"], local["accuracy_pct"]), (5, 0, 0))
        self.assertIsNone(local["elapsed_ms"])
        self.assertIsNone(local["total_tokens"])

    def test_duplicate_case_and_cross_arm_ref_are_not_retries(self):
        trial = json.loads(EXAMPLE.read_bytes())
        rows = trial["samples"]
        rows.append(dict(rows[0], ref=11, receipt=dict(rows[0]["receipt"], ref=11)))
        rows[6]["ref"] = rows[6]["receipt"]["ref"] = 2
        report = self.report(trial, 1)
        self.assertCountEqual(
            [(a["row"], a["reason"]) for a in report["anomalies"]],
            [(1, "duplicate_case"), (11, "duplicate_case"), (2, "duplicate_ref"), (7, "duplicate_ref")],
        )
        self.assertIsNone(report["savings_pct"])
        full, local = report["groups"]["full"], report["groups"]["local"]
        self.assertEqual((full["observed"], full["correct"], full["accuracy_pct"]), (6, 3, 60))
        self.assertEqual(local["accuracy_pct"], 80)
        for group in (full, local):
            self.assertIsNone(group["total_tokens"])
            self.assertIsNone(group["worker_ms"])
            self.assertIsNone(group["elapsed_ms"])

    def test_drift_in_either_arm_blocks_comparison(self):
        trial = json.loads(EXAMPLE.read_bytes())
        rows = trial["samples"]
        rows[0]["model"] = "other-model"
        rows[1]["effort"] = "high"
        rows[2]["spec_sha256"] = rows[7]["spec_sha256"] = "0" * 64
        rows[8]["route"] = "full"  # A fallback still belongs to the intended arm.
        rows[9]["route"] = "unknown"
        report = self.report(trial, 1)
        self.assertCountEqual(
            [(a["row"], a["reason"]) for a in report["anomalies"]],
            [
                (1, "model_mismatch"),
                (2, "effort_mismatch"),
                (3, "spec_mismatch"),
                (8, "spec_mismatch"),
                (9, "route_mismatch"),
                (10, "route_mismatch"),
            ],
        )
        self.assertIsNone(report["savings_pct"])
        self.assertEqual(report["groups"]["local"]["total_tokens"], 560)
        self.assertEqual(report["groups"]["full"]["correct"], 4)  # Wrong question cannot pass.
        self.assertNotIn("other-model", json.dumps(report))

    def test_first_question_is_solo_then_four_share_a_window(self):
        for start in (1100, 3600):
            with self.subTest(start=start):
                trial = json.loads(EXAMPLE.read_bytes())
                trial["samples"][1].update(start_ms=start, end_ms=start + 1400)
                report = self.report(trial, 1)
                self.assertIsNone(report["savings_pct"])
                self.assertEqual([a["reason"] for a in report["anomalies"]], ["schedule_mismatch"])

    def test_manual_input_preserves_declared_source_and_question_hashes(self):
        trial = json.loads(EXAMPLE.read_bytes())
        trial.update(source="recorded", model="example-model", effort="low")
        for sample in trial["samples"]:
            sample.update(model="example-model", effort="low")
        report = self.report(trial)
        self.assertEqual((report["source"], report["effort"]), ("recorded", "low"))
        self.assertEqual(report["spec_sha256"], {s["case"]: s["spec_sha256"] for s in trial["samples"]})

    def test_bad_measurements_are_rejected_with_row_number_only(self):
        for change in (
            {"case": "secret"},
            {"group": "other"},
            {"model": 0},
            {"effort": "auto"},
            {"route": ["local"]},
            {"ref": True},
            {"ref": 0},
            {"spec_sha256": "short"},
            {"worker_ms": -1},
            {"worker_ms": 1101},
            {"output_tokens": 0.5},
            {"input_tokens": False},
            {"cached_input_tokens": 101},
            {"end_ms": 99, "worker_ms": None},
            {"start_ms": -1},
            {"receipt": {"ref": True, "status": "succeeded", "answer": "10"}},
            {"receipt": {"ref": 1, "status": "secret", "answer": None}},
            {"receipt": {"ref": 1, "status": "succeeded", "answer": 10}},
            {"receipt": {}},
            {"debug": "secret"},
        ):
            with self.subTest(fields=list(change)):
                trial = json.loads(EXAMPLE.read_bytes())
                trial["samples"][0].update(change)
                self.assertEqual(self.report(trial, 2), {"schema": 1, "error": "invalid_input", "row": 1})

    def test_unsafe_or_unversioned_input_never_prints_raw_data(self):
        raw = EXAMPLE.read_bytes()
        trial = json.loads(raw)
        for malformed in (
            b"{secret",
            b"\xff",
            b"[]",
            raw.replace(b'"schema": 1', b'"schema": 0, "schema": 1'),
            dict(trial, schema=True),
            dict(trial, source="secret"),
            dict(trial, extra="secret"),
            dict(trial, effort="auto"),
            dict(trial, model="private path"),
            dict(trial, samples=None),
        ):
            with self.subTest(kind=type(malformed)):
                self.assertEqual(
                    self.report(malformed, 2), {"schema": 1, "error": "invalid_input", "row": None}
                )

    def test_unreadable_input_does_not_leak_the_path(self):
        p = subprocess.run(
            [sys.executable, "-I", "-B", BENCH / "report.py", BENCH / "missing-secret.json"],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual((p.returncode, p.stderr), (2, b""))
        self.assertEqual(json.loads(p.stdout), {"schema": 1, "error": "unreadable_input", "row": None})
