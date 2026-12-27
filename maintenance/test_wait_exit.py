"""Test the wait contract without sleeping, launching a host or using a daily profile."""

import ctypes
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization as auth
import occupancy
import wizard


class ExitWait(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.events = []
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.now))
        self.enterContext(patch("time.sleep", side_effect=self.advance))

    def advance(self, amount):
        self.now += amount
        if self.now > 20:
            self.fail("wait did not terminate")

    def test_restart_resets_quiet_period(self):
        import wait_exit

        calls = []

        def probe():
            calls.append(self.now)
            if self.now in (0, 4):
                raise occupancy.Busy("held")

        wait_exit.wait_until_idle(lambda: None, probe, self.events.append)
        self.assertEqual(self.events, ["busy", "quiet", "busy", "quiet", "ready"])
        self.assertGreaterEqual(self.now, 10)
        self.assertGreaterEqual(len([t for t in calls if t > 4]), 3)

    def test_slow_probe_still_requires_multiple_samples(self):
        import wait_exit

        samples = []

        def probe():
            samples.append(self.now)
            self.now += 5

        wait_exit.wait_until_idle(lambda: None, probe, self.events.append)
        self.assertGreaterEqual(len(samples), 3)
        self.assertEqual(self.events, ["quiet", "ready"])

    def test_busy_details_only_on_change_and_reset_after_quiet(self):
        import wait_exit

        details = []

        def probe():
            if self.now in (0, 1):
                raise occupancy.Busy("Orca")
            if self.now in (2, 3, 6):
                raise occupancy.Busy("Codex")

        wait_exit.wait_until_idle(lambda: None, probe, self.events.append, on_busy=details.append)
        self.assertEqual(details, ["Orca", "Codex", "Codex"])
        self.assertEqual(self.events, ["busy", "quiet", "busy", "quiet", "ready"])
        self.assertGreaterEqual(self.now, 12)

    def test_expired_busy_probe_does_not_publish_stale_diagnostics(self):
        import wait_exit

        details = []

        def check():
            if self.now:
                raise ValueError("expired")

        def probe():
            self.now = 1
            raise occupancy.Busy("held")

        with self.assertRaisesRegex(ValueError, "expired"):
            wait_exit.wait_until_idle(check, probe, self.events.append, on_busy=details.append)
        self.assertFalse(details)

    def test_ambiguous_state_interrupt_or_denial_never_retried(self):
        import wait_exit

        for exc in (ValueError("unknown"), OSError("unavailable"), KeyboardInterrupt()):
            with self.assertRaises(type(exc)):
                wait_exit.wait_until_idle(lambda: None, lambda: self.throw(exc), self.events.append)
        with self.assertRaises(occupancy.Busy):
            wait_exit.wait_until_idle(
                lambda: self.throw(occupancy.Busy("not a probe")), lambda: None, self.events.append
            )
        self.assertEqual(self.now, 0)
        self.assertEqual(self.events, [])

    @staticmethod
    def throw(exc):
        raise exc

    def test_deadline_inside_probe_blocks_ready(self):
        import wait_exit

        def check():
            if self.now >= 5:
                raise ValueError("expired")

        def probe():
            if self.now >= 4:
                self.now += 3

        with self.assertRaisesRegex(ValueError, "expired"):
            wait_exit.wait_until_idle(check, probe, self.events.append)
        self.assertNotIn("ready", self.events)


class WaitMenu(unittest.TestCase):
    def setUp(self):
        self.dialog = self.enterContext(patch.object(ctypes.windll.user32, "MessageBoxTimeoutW", create=True))
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = tmp / "synthetic"
        home.mkdir()
        self.cli = home / "AppData/Local/Programs/orca/resources/bin/orca.exe"
        self.cli.parent.mkdir(parents=True)
        self.cli.write_bytes(b"stub, never executed")
        self.root = home / "OrcaBridgeMaintenance"
        self.enterContext(patch.dict(os.environ, {"USERPROFILE": str(home)}))
        self.assertEqual(Path.home(), home)
        self.enterContext(patch.object(wizard, "ROOT", self.root))
        self.enterContext(patch.object(wizard, "__file__", str(tmp / "wizard.py")))
        self.enterContext(patch.object(auth, "__file__", str(tmp / "authorization.py")))
        self.native = self.enterContext(
            patch.object(auth, "_native", side_effect=lambda h: self.assertEqual(h, home))
        )
        start = datetime.now(UTC) - timedelta(seconds=30)
        plan = dict(
            operator="synthetic",
            candidate=auth.candidate.MENU_LABEL,
            scope="observe",
            rules="align-reviewed",
            window_id="47" * 16,
            rules_sha256="a4" * 32,
            baseline_sha256="cc" * 32,
            permissions_reviewed=True,
            queue_reviewed=True,
            recovery_rehearsed=True,
            starts_at=start.isoformat(),
            stop_changes_at=(start + timedelta(minutes=15)).isoformat(),
            ends_at=(start + timedelta(minutes=30)).isoformat(),
        )
        self.path = tmp / "window.json"
        self.path.write_text(json.dumps(plan), encoding="utf8")
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=True))
        self.out = self.enterContext(patch("sys.stdout", new=io.StringIO()))
        self.enterContext(patch.object(self.out, "isatty", return_value=True))
        self.key = self.enterContext(patch("msvcrt.kbhit", return_value=False))
        self.read = self.enterContext(patch("getpass.getpass", return_value="synthetic-secret"))
        self.tick = 0
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.tick))
        self.enterContext(patch("time.sleep", side_effect=self.sleep))
        self.probe = self.enterContext(patch("occupancy.ensure_idle"))
        self.install = self.enterContext(patch.object(wizard.engine, "install"))

    def sleep(self, step):
        self.tick += step
        self.assertLess(self.tick, 20)

    def run_console(self, choice="5", confirm="WAIT-MIGRATE"):
        with patch("builtins.input", side_effect=[choice, "MATCH", confirm]):
            code = wizard.main([])
        self.assertNotIn("synthetic-secret", self.out.getvalue())
        return code

    def test_unknown_after_busy_stops_without_creating_work(self):
        self.probe.side_effect = [occupancy.Busy("held"), ValueError("unknown")]
        self.assertEqual(self.run_console(), 4)
        self.assertEqual(self.probe.call_count, 2)
        self.dialog.assert_called_once()
        self.assertIn("没有启动文件迁移", self.out.getvalue())
        self.assertNotIn("选择 3", self.out.getvalue())
        self.install.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_busy_then_stable_runs_once_and_never_retries_install(self):
        def probe(_):
            self.assertFalse(self.root.exists())
            if self.tick < 2:
                raise occupancy.Busy("held")

        self.probe.side_effect = probe
        self.install.side_effect = occupancy.Busy("reopened")
        self.assertEqual(self.run_console(), 4)
        self.assertGreaterEqual(self.tick, 7)
        self.install.assert_called_once()

    def test_update_while_quitting_cannot_become_the_installed_baseline(self):
        def quit_and_update(_):
            self.cli.write_bytes(b"new version")

        self.probe.side_effect = quit_and_update
        self.assertEqual(self.run_console(), 4)
        self.assertIn("依赖程序", self.out.getvalue())
        self.install.assert_not_called()
        self.assertFalse(self.root.exists())
        self.dialog.assert_called_once()

    def test_no_plan_or_missing_approval(self):
        self.path.unlink()
        self.assertEqual(self.run_console(), 2)
        self.read.assert_not_called()
        self.probe.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_timed_menu_rehearses_all_modes_without_arming_a_plan(self):
        self.path.unlink()
        sample = dict(
            wait_s=6.0,
            forward_s=10.0,
            restore_s=3.0,
            total_s=13.0,
            restored=True,
            cleaned=True,
            forward_ok=True,
            restore_ok=True,
            total_ok=True,
        )
        with patch("timed_lab.scenario", return_value=sample) as scenario:
            self.assertEqual(self.run_console("6"), 0)
            self.assertEqual([c.args for c in scenario.call_args_list], [("manual",), ("error",), ("crash",)])
        self.assertIn("3/3", self.out.getvalue())
        self.native.assert_not_called()
        self.install.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_incomplete_queue_review_never_arms_wait(self):
        plan = json.loads(self.path.read_text(encoding="utf8"))
        plan["queue_reviewed"] = False
        self.path.write_text(json.dumps(plan), encoding="utf8")
        self.assertEqual(self.run_console(), 4)
        self.probe.assert_not_called()
        self.read.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_operator_cancels_before_or_during_wait(self):
        self.assertEqual(self.run_console(confirm="MIGRATE"), 4)
        self.probe.assert_not_called()
        self.key.return_value = True
        with patch("msvcrt.getwch", return_value="q"):
            self.assertEqual(self.run_console(), 4)
        self.assertIn("取消", self.out.getvalue())
        self.assertIn("无需为本次等待执行恢复", self.out.getvalue())
        self.assertFalse(self.root.exists())
        self.install.assert_not_called()

    def test_no_health_record_cannot_report_success_or_create_a_baseline(self):
        self.path.unlink()
        self.assertEqual(self.run_console("7"), 4)
        self.assertIn("健康检查未通过", self.out.getvalue())
        self.assertFalse(self.root.exists())
        self.probe.assert_not_called()
        self.install.assert_not_called()

    def test_identical_replacement_during_probe_rejected(self):
        def drift(_):
            raw = self.path.read_bytes()
            self.path.rename(self.path.with_suffix(".old"))
            self.path.write_bytes(raw)

        self.probe.side_effect = drift
        self.assertEqual(self.run_console(), 4)
        self.probe.assert_called_once()
        self.assertFalse(self.root.exists())
        self.install.assert_not_called()

    def test_queued_cancel_at_final_recheck_is_not_lost(self):
        keys = []

        def probe(_):
            if self.probe.call_count == 7:
                keys.extend("abcq")

        self.probe.side_effect = probe
        self.key.side_effect = lambda: bool(keys)
        with patch("msvcrt.getwch", side_effect=lambda: keys.pop(0)):
            self.assertEqual(self.run_console(), 4)
        self.assertIn("取消等待", self.out.getvalue())
        self.assertFalse(self.root.exists())
        self.install.assert_not_called()

    def test_timeout_during_wait_never_creates_journal(self):
        def expire(_):
            self.tick += 800
            raise occupancy.Busy("held")

        self.probe.side_effect = expire
        self.assertEqual(self.run_console(), 4)
        self.probe.assert_called_once()
        self.assertIn("时间不足", self.out.getvalue())
        self.dialog.assert_called_once()
        self.assertFalse(self.root.exists())

    def test_immediate_mode_does_not_wait(self):
        self.probe.side_effect = occupancy.Busy("held")
        self.assertEqual(self.run_console("2"), 4)
        self.probe.assert_called_once()
        self.read.assert_not_called()
        self.assertEqual(self.tick, 0)

    def test_bad_ancestry_never_prompts_or_waits(self):
        self.native.side_effect = ValueError("untrusted")
        self.assertEqual(self.run_console(), 4)
        self.read.assert_not_called()
        self.probe.assert_not_called()
        self.assertFalse(self.root.exists())
