"""No real plan file or profile. All clock and host inputs are synthetic."""

import _winapi
import ctypes
import json
import os
import sys
import tempfile
import unittest
from contextvars import copy_context
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ancestry
import authorization as auth  # noqa: E402
import occupancy  # noqa: E402


class Authorization(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "synthetic"
        self.home.mkdir()
        self.tool = root / "tool"
        self.tool.mkdir()
        self.enterContext(patch.object(auth, "__file__", str(self.tool / "authorization.py")))
        self.enterContext(patch.dict(os.environ, {"USERPROFILE": str(self.home)}, clear=True))
        self.plan = {
            "operator": "测试维护人",
            "window_id": "a0" * 16,
            "starts_at": "2040-01-15T11:00:00+08:00",
            "stop_changes_at": "2040-01-15T11:15:00+08:00",
            "ends_at": "2040-01-15T03:30:00Z",
            "candidate": auth.candidate.MENU_LABEL,
            "rules": "keep-reviewed",
            "rules_sha256": "cf" * 32,
            "baseline_sha256": "fe" * 32,
            "scope": "observe",
            "permissions_reviewed": True,
            "queue_reviewed": True,
            "recovery_rehearsed": True,
        }
        self.work = self.home / "OrcaBridgeMaintenance" / self.plan["window_id"]
        self.file = self.tool / "window.json"

    def write(self, **updates):
        self.file.write_text(json.dumps(self.plan | updates, ensure_ascii=False), encoding="utf-8")

    def test_previous_authorizations_are_recovery_only(self):
        for label in ("9f3a6b5", "9f3a6b5+d8b64d85acb6", "9f3a6b5+c96f4ae31a60"):
            with self.subTest(label=label):
                self.write(candidate=label)
                with self.assertRaises(ValueError):
                    auth.window()
                plan = self.plan | {"candidate": label}
                with patch.object(auth, "check_live"):
                    with (
                        self.assertRaises(ValueError),
                        auth.real_session(self.work, self.home, plan, restoring=False),
                    ):
                        self.fail("old plan received forward authority")
                    with auth.real_session(self.work, self.home, plan, restoring=True):
                        with self.assertRaises(ValueError):
                            auth.require_forward()

    def test_plan_is_explicit_and_read_only(self):
        self.assertEqual(len(self.plan), 13)
        with self.assertRaises(ValueError):
            auth.window()
        self.assertFalse(self.file.exists())
        for rules in ("keep-reviewed", "align-reviewed"):
            self.write(rules=rules)
            before = self.file.read_bytes()
            try:
                self.assertEqual(auth.window(), self.plan | {"rules": rules})
            except ValueError as exc:
                self.fail(f"合法维护计划应可只读校验: {exc}")
            self.assertEqual(self.file.read_bytes(), before)

    def test_reviewed_window_lengths_and_time_left(self):
        self.environment()
        self.write(starts_at="2040-01-15T11:29:59+08:00", ends_at="2040-01-15T11:30:01+08:00")
        with self.assertRaises(ValueError):
            auth.window()
        self.write()
        self.clock.return_value = datetime.fromisoformat(self.plan["stop_changes_at"]).timestamp() - 1
        with self.assertRaises(ValueError), self.session():
            self.fail("不得在只剩一秒时进入正向操作")

    def test_invalid_fields_timestamps_flags(self):
        for k, values in {
            "operator": ["", 123, " A", "test\noperator"],
            "window_id": ["A0" * 16, "b" * 31, "../" + "a" * 29],
            "starts_at": [
                "2040-01-15T11:00:00",
                "2040-01-15T11:30:00+08:00",
                "2040-02-30T11:12:15Z",
                "2040-01-15T11:00+08:65",
            ],
            "stop_changes_at": ["2040-01-15T11:31Z", 0],
            "ends_at": ["2040-01-15T03:29:59Z", "2040-01-15T02:00Z"],
            "candidate": ["0000000", True],
            "scope": ["enabled", "rollback", None],
            "rules": ["keep", "align", ["keep-reviewed"]],
            "rules_sha256": ["A0" * 32, "0" * 63, "0" * 65, "g" * 64, None, 123],
            "baseline_sha256": ["", "a" * 63, "A" * 64, 123],
            "extra": [True],
            **{
                k: [1, False, "true"]
                for k in ("permissions_reviewed", "queue_reviewed", "recovery_rehearsed")
            },
        }.items():
            for v in values:
                with self.subTest(key=k, value=v), self.assertRaises(ValueError):
                    self.write(**{k: v})
                    auth.window()
        for k in self.plan:
            self.file.write_text(json.dumps({n: v for n, v in self.plan.items() if n != k}), encoding="utf-8")
            with self.subTest(missing=k), self.assertRaises(ValueError):
                auth.window()

    def test_reject_duplicate_or_linked_plan(self):
        self.file.write_text('{"scope":"observe",' + json.dumps(self.plan)[1:], encoding="utf-8")
        with self.assertRaises(ValueError):
            auth.window()
        self.write()
        os.link(self.file, self.home / "copy")
        with self.assertRaises(ValueError):
            auth.window()
        self.file.unlink()
        self.tool.rmdir()
        _winapi.CreateJunction(str(self.home), str(self.tool))
        try:
            (self.home / "window.json").write_text(json.dumps(self.plan), encoding="utf-8")
            with self.assertRaises(ValueError):
                auth.window()
        finally:
            self.tool.rmdir()

    def environment(self):
        self.user_dir = self.home

        def known_profile(hwnd, csidl, token, flags, out):
            out.value = str(self.user_dir)
            return 0

        self.enterContext(patch.object(ctypes.windll.shell32, "SHGetFolderPathW", known_profile))
        self.idle = self.enterContext(patch.object(occupancy, "ensure_idle", autospec=True))
        self.independent = self.enterContext(patch.object(ancestry, "ensure_independent", autospec=True))
        self.clock = self.enterContext(
            patch("time.time", return_value=datetime.fromisoformat(self.plan["starts_at"]).timestamp())
        )
        self.assertEqual(Path.home(), self.home)

    def session(self, restore=False):
        return auth.real_session(self.work, self.home, self.plan, restoring=restore)

    def test_both_paths_require_independent_desktop(self):
        self.environment()
        self.write()
        self.work.mkdir(parents=True)
        self.independent.side_effect = ValueError("非独立窗口")
        for restore in (False, True):
            with self.assertRaisesRegex(ValueError, "非独立窗口"), self.session(restore):
                self.fail("不允许由宿主或编程助手接管操作")
        self.idle.assert_not_called()

    def test_approval_cannot_follow_identical_replacement(self):
        self.environment()
        self.write()
        with auth.pinned_window() as plan:
            self.assertEqual(plan, self.plan)
            self.idle.assert_not_called()
            self.file.rename(self.file.with_suffix(".saved"))
            self.write()
            with self.assertRaises(ValueError), self.session():
                self.fail("同内容计划已被替换，不能沿用原有确认")

    def test_clock_rollback_cannot_extend_wait_and_recovery_remains_possible(self):
        self.environment()
        self.write()
        self.work.mkdir(parents=True)
        with patch("time.monotonic", return_value=10) as tick, auth.pinned_window():
            self.clock.return_value += 60
            tick.return_value += 780
            with self.assertRaises(ValueError), self.session():
                self.fail("不能通过回拨时钟延长自动等待")
            self.file.unlink()
            with self.session(True):
                self.check()

    def check(self):
        auth.check_live(self.work, self.home)

    def test_session_permits_valid_action_only_while_active(self):
        self.environment()
        self.write()
        try:
            with self.session():
                self.assertIsNone(self.check())
        except ValueError as exc:
            self.fail(f"合法计划在窗口内应允许本次核验: {exc}")
        with self.assertRaises(ValueError):
            self.check()

    def test_forward_only_cannot_reuse_recovery_or_expired_grant(self):
        self.environment()
        self.write()
        self.work.mkdir(parents=True)
        with self.assertRaises(ValueError):
            auth.require_forward()
        with self.session(True), self.assertRaises(ValueError):
            auth.require_forward()
        with self.session():
            old = copy_context()
            try:
                self.assertIsNone(auth.require_forward())
            except ValueError as exc:
                self.fail(f"有效的正向许可应可继续: {exc}")
            self.clock.return_value = datetime.fromisoformat(self.plan["stop_changes_at"]).timestamp()
            with self.assertRaises(ValueError):
                auth.require_forward()
        self.clock.return_value = datetime.fromisoformat(self.plan["starts_at"]).timestamp()
        with self.assertRaises(ValueError):
            old.run(auth.require_forward)

    def test_forward_session_binding_and_revocation(self):
        self.environment()
        self.write()
        with self.assertRaises(ValueError):
            self.check()
        with self.session():
            old = copy_context()
            self.assertFalse(self.work.exists())
            self.work.mkdir(parents=True)
            self.check()
            self.idle.assert_called_with(self.home)
            with self.assertRaises(ValueError):
                with self.session():
                    self.fail("嵌套会话不得开启")
            for item in (self.work.parent / ("b" * 32), self.work.parent / self.work.name.upper()):
                with self.assertRaises(ValueError):
                    auth.check_live(item, self.home)
            with self.assertRaises(ValueError):
                auth.check_live(self.work, self.tool)
            self.check()
            self.work.rename(self.work.parent / "moved")
            self.work.mkdir()
            with self.assertRaises(ValueError):
                self.check()
        with self.assertRaises(ValueError):
            self.check()
        with self.assertRaises(ValueError):
            old.run(self.check)

    def test_clock_and_plan_rechecked(self):
        self.environment()
        self.write()
        self.clock.return_value -= 1
        with self.assertRaises(ValueError), self.session():
            self.fail("不得提前开窗")
        self.clock.return_value += 1
        with self.session():
            self.check()
            self.write(operator="未经核实的新操作人")
            with self.assertRaises(ValueError):
                self.check()
        self.write()
        with self.session():
            self.file.unlink()
            with self.assertRaises(ValueError):
                self.check()
        self.write()
        with self.session():
            self.clock.return_value = datetime.fromisoformat(self.plan["stop_changes_at"]).timestamp()
            with self.assertRaises(ValueError):
                self.check()

    def test_native_identity_and_occupancy_checked_each_time(self):
        self.environment()
        self.write()
        with self.session():
            for k in ("ORCA_TERMINAL_HANDLE", "CODEX_THREAD_ID", "CODEX_HOME", "USERPROFILE"):
                with patch.dict(os.environ, {k: "injected"}), self.assertRaises(ValueError):
                    self.check()
            self.user_dir = self.tool
            with self.assertRaises(ValueError):
                self.check()
            self.user_dir = self.home
            self.idle.side_effect = ValueError("占用")
            with self.assertRaisesRegex(ValueError, "占用"):
                self.check()

    def test_restore_requires_real_binding_not_current_plan_or_time(self):
        self.environment()
        self.clock.return_value = datetime.fromisoformat(self.plan["ends_at"]).timestamp() + 86400
        with self.assertRaises(ValueError), self.session(True):
            self.fail("恢复工作区缺失不得继续")
        self.work.mkdir(parents=True)
        with self.session(True):
            self.check()
            self.idle.assert_called_with(self.home)
            self.assertFalse(self.file.exists())
            self.idle.side_effect = ValueError("占用")
            with self.assertRaisesRegex(ValueError, "占用"):
                self.check()
        self.idle.side_effect = None
        for change in ({"scope": "enabled"}, {"window_id": "f" * 32}, {"permissions_reviewed": False}):
            with (
                self.assertRaises(ValueError),
                auth.real_session(self.work, self.home, self.plan | change, restoring=True),
            ):
                self.fail("恢复不得放松原计划验证")

    def test_reject_work_redirect_or_wrong_mode(self):
        self.environment()
        self.write()
        for mode in (1, None, "true"):
            with self.assertRaises(ValueError), self.session(mode):
                self.fail("恢复模式必须为布尔值")
        _winapi.CreateJunction(str(self.tool), str(self.work.parent))
        try:
            with self.assertRaises(ValueError), self.session():
                self.fail("工作区不得跟随联接")
        finally:
            self.work.parent.rmdir()


if __name__ == "__main__":
    unittest.main(verbosity=2)
