"""Exercise the timed Windows lab through its public, profile-free console."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import timed_lab

HERE = Path(__file__).resolve().parent


def run_lab(*args):
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", HERE / "timed_lab.py", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf8",
    )


class Lab(unittest.TestCase):
    def assert_wait_report(self, row):
        self.assertIsInstance(row, dict, "缺少真实等待和稳定空闲的计时证据")
        self.assertEqual(row["old_exit"], 0)
        self.assertGreaterEqual(row["busy_checks"], 1)
        self.assertGreaterEqual(row["idle_checks"], 3)
        self.assertEqual(row["wait_states"], ["busy", "quiet", "ready"])
        self.assertGreaterEqual(row["stable_s"], 5)
        self.assertGreater(row["wait_s"], row["stable_s"])

    def test_real_foreign_handle_and_stable_idle_before_install(self):
        with tempfile.TemporaryDirectory(prefix="obt-") as tmp:
            work = Path(tmp).resolve()
            ui = timed_lab.fixture.seed(work)
            home = work / "profile"
            before = timed_lab.inventory.capture(home, ui)
            report = timed_lab.release_old(work)
            self.assert_wait_report(report)
            self.assertEqual(timed_lab.inventory.capture(home, ui), before)
            self.assertFalse((work / timed_lab.engine.JOURNAL).exists())

    def test_synthetic_volume(self):
        with tempfile.TemporaryDirectory(prefix="obt-") as tmp:
            work = Path(tmp).resolve()
            ui = timed_lab.seed(work)
            files = timed_lab.inventory.capture(work / "profile", ui)["files"]
            self.assertGreaterEqual(sum(map(len, files.values())), 25_804_378)

    def test_measure_exact_nanoseconds_and_separate_budgets(self):
        ns = 1_000_000_000
        self.assertEqual(
            timed_lab.budget(7, 7 + 899 * ns, 7 + 1798 * ns),
            {
                "forward_s": 899.0,
                "restore_s": 899.0,
                "total_s": 1798.0,
                "forward_ok": True,
                "restore_ok": True,
                "total_ok": True,
            },
        )
        self.assertFalse(timed_lab.budget(0, 900 * ns, 901 * ns)["forward_ok"])
        self.assertFalse(timed_lab.budget(0, ns, 901 * ns + 1)["restore_ok"])
        self.assertFalse(timed_lab.budget(0, ns, 1800 * ns + 1)["total_ok"])
        self.assertTrue(timed_lab.budget(0, 900 * ns - 1, 901 * ns)["forward_ok"])
        for stamps in ((3, 3, 4), (4, 5, 4), (3, 1, 5)):
            with self.assertRaises(ValueError):
                timed_lab.budget(*stamps)

    def test_refuses_target_or_maintenance_inputs(self):
        result = run_lab("--home", "not-a-target", "--apply")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("not-a-target", result.stdout + result.stderr)
        self.assertFalse(json.loads(result.stdout)["passed"])

    def test_isolated_console(self):
        result = run_lab()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(str(Path.home()).casefold(), result.stdout.casefold())
        doc = json.loads(result.stdout)
        self.assertTrue(doc["passed"])
        self.assertEqual(doc["candidate"], timed_lab.candidate.LABEL)
        self.assertFalse(doc["live"])
        self.assertEqual(doc["scope"], "synthetic")
        self.assertEqual(doc["budget_s"], [900, 900, 1800])
        self.assertEqual([row["scenario"] for row in doc["runs"]], ["manual", "error", "crash"])
        for row in doc["runs"]:
            self.assert_wait_report(row)
            self.assertTrue(row["entry_published"] and row["host_unchanged"])
            self.assertEqual(
                row["exit_stage"],
                {"manual": "handoff", "error": "verified", "crash": "entry-published"}[row["scenario"]],
            )
            self.assertGreaterEqual(row["handoff_s"], row["wait_s"])
            self.assertTrue(row["cleaned"] and row["restored"])
            self.assertTrue(row["old_held"] and row["old_released"])
            self.assertEqual(row["old_exit"], 0)
            self.assertEqual(row["counts"], {"files": 1305, "links": 24, "dirs": 462, "absent": 15})
            self.assertEqual(row["rules_lines"], 69)
            self.assertGreaterEqual(row["bytes"], 25_804_378)
            self.assertGreater(row["precheck_files"], 10)
            self.assertEqual(row["precheck_files"], row["postcheck_files"])
            self.assertEqual(row["install_exit"], 73 if row["scenario"] == "crash" else 0)
            self.assertEqual(row["fresh_recovery_process"], row["scenario"] != "error")
            self.assertTrue(row["forward_ok"] and row["restore_ok"] and row["total_ok"])
            self.assertGreater(row["forward_s"], row["handoff_s"])
            self.assertGreater(row["restore_s"], 0)
            self.assertAlmostEqual(row["total_s"], row["forward_s"] + row["restore_s"], places=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
