"""User-visible outcomes in disposable folders. Never display a real dialog."""

import _winapi
import ctypes
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notice  # noqa: E402


class Notice(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "SECRET-user"
        self.folder.mkdir()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.popup = self.enterContext(patch.object(ctypes.windll.user32, "MessageBoxTimeoutW", create=True))

    def test_guidance_distinguishes_file_transaction_recovery_and_real_acceptance(self):
        guidance = {
            "installed": ("固定入口", "无需修改", "仅为验收", "禁止派单", "15 分钟", "选择 3", "345 秒"),
            "returned": ("迁移未完成", "自动回滚", "已复核", "旧配置"),
            "restored": ("已恢复", "原件", "核对"),
            "cancelled": ("已取消", "未启动文件迁移"),
            "blocked": ("未宣告成功", "保留现场", "不要重开", "选择 4", "选择 3"),
            "healthy": ("静态检查通过", "实际加载", "未验证"),
            "changed": ("版本", "暂停", "复核"),
            "unhealthy": ("检查未通过", "暂停", "保留现场"),
            "bypass": ("疑似绕过", "暂停", "启动命令"),
        }
        for event, terms in guidance.items():
            with self.subTest(event=event):
                start = self.output.tell()
                path = notice.publish(self.folder, event, seconds=345)
                self.assertIsNotNone(path)
                self.assertEqual(path.parent, self.folder)
                self.assertRegex(path.name, r"^Bridge-\d{8}-\d{6}-[0-9a-f]+\.md$")
                report = path.read_text(encoding="utf-8")
                self.assertRegex(report, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}")
                console = self.output.getvalue()[start:]
                self.assertIn(path.name, console)
                self.assertNotIn("SECRET", report + console)
                for term in terms:
                    self.assertIn(term, report)
                    self.assertIn(term, console)
                if event != "installed":
                    self.assertNotIn("345 秒", report + console)
        self.assertEqual(len(list(self.folder.iterdir())), len(guidance))
        self.popup.assert_not_called()

    def test_cancel_before_maintenance_needs_no_report_directory(self):
        self.assertIsNone(notice.publish(None, "cancelled"))
        self.assertIn("未启动文件迁移", self.output.getvalue())
        self.assertEqual(list(self.folder.iterdir()), [])
        self.popup.assert_not_called()

    def test_untrusted_fields_are_never_copied_or_treated_as_success(self):
        for event in ("installed\nSECRET", ["installed"], ValueError("SECRET")):
            report = notice.publish(self.folder, event, seconds="SECRET")
            text = report.read_text(encoding="utf-8")
            self.assertIn("未宣告成功", text)
            self.assertNotIn("SECRET", text + self.output.getvalue())
        for stale in (-1, 0, 901, "SECRET", True):
            report = notice.publish(self.folder, "installed", seconds=stale)
            text = report.read_text(encoding="utf-8")
            self.assertNotIn("仅为验收重开", text)
            self.assertNotIn("SECRET", text + self.output.getvalue())

    def test_junction_missing_or_parent_escape_does_not_write(self):
        link = self.folder.parent / "link"
        _winapi.CreateJunction(str(self.folder), str(link))
        for invalid in (link, self.folder / "missing", self.folder / ".." / self.folder.name):
            with self.subTest(invalid=invalid.name):
                self.assertIsNone(notice.publish(invalid, "blocked"))
        self.assertEqual(list(self.folder.iterdir()), [])
        output = self.output.getvalue()
        self.assertIn("报告未保存", output)
        self.assertNotIn("SECRET", output)

    def test_failure_before_flush_has_no_partial_report(self):
        visible = []

        def failed_flush(fd):
            visible.extend(self.folder.glob("*.md"))
            raise OSError("SECRET")

        with patch("os.fsync", side_effect=failed_flush):
            self.assertIsNone(notice.publish(self.folder, "restored"))
        self.assertEqual(visible, [])
        self.assertEqual(list(self.folder.iterdir()), [])
        text = self.output.getvalue()
        self.assertIn("已恢复", text)
        self.assertIn("报告未保存", text)
        self.assertNotIn("SECRET", text)

    def test_reject_hard_link_added_during_publication(self):
        side_file = self.folder.parent / "other"

        def link_pending(fd):
            side_file.hardlink_to(next(self.folder.iterdir()))

        with patch("os.fsync", side_effect=link_pending):
            self.assertIsNone(notice.publish(self.folder, "healthy"))
        self.assertTrue(side_file.is_file())
        self.assertEqual(list(self.folder.glob("*.md")), [])

    def test_no_replace_when_another_file_owns_the_name(self):
        original = self.folder.parent / "other"
        original.write_bytes(b"SECRET")

        def claim_name(fd):
            pending = next(self.folder.iterdir())
            pending.with_suffix(".md").hardlink_to(original)

        with patch("os.fsync", side_effect=claim_name):
            self.assertIsNone(notice.publish(self.folder, "blocked"))
        self.assertEqual(original.read_bytes(), b"SECRET")
        self.assertEqual([f.read_bytes() for f in self.folder.iterdir()], [b"SECRET"])
        self.assertNotIn("SECRET", self.output.getvalue())

    def test_console_disconnection_does_not_discard_report(self):
        with patch("builtins.print", side_effect=BrokenPipeError("SECRET")):
            report = notice.publish(self.folder, "returned")
        self.assertIn("异常自动回滚", report.read_text(encoding="utf-8"))

    def test_native_popup_is_opt_in_bounded_and_contains_only_public_guidance(self):
        notice.publish(self.folder, "installed", popup="yes", seconds=201)
        self.popup.assert_not_called()
        for event, marker in (
            ("installed", "仅为验收"),
            ("returned", "回滚"),
            ("changed", "暂停"),
            ("unhealthy", "检查未通过"),
            ("SECRET", "未宣告成功"),
        ):
            with self.subTest(event=event):
                self.popup.reset_mock()
                report = notice.publish(self.folder, event, popup=True, seconds=201)
                self.assertIsNotNone(report)
                self.popup.assert_called_once()
                _, message, title, _, _, timeout_ms = self.popup.call_args.args
                self.assertIn("Bridge", title)
                self.assertIn(marker, message)
                self.assertNotIn("SECRET", message + title)
                self.assertTrue(0 < timeout_ms <= 8000)

    def test_missing_or_failed_popup_keeps_console_and_report(self):
        for failure in (AttributeError("SECRET"), OSError("SECRET")):
            self.popup.side_effect = failure
            report = notice.publish(self.folder, "blocked", popup=True)
            self.assertIn("未宣告成功", report.read_text(encoding="utf-8"))
        self.assertIn("弹窗未显示", self.output.getvalue())
        self.assertNotIn("SECRET", self.output.getvalue())

    def test_popup_still_works_if_report_could_not_be_written(self):
        self.assertIsNone(notice.publish(self.folder / "missing", "restored", popup=True))
        self.popup.assert_called_once()
        self.assertIn("已恢复", self.popup.call_args.args[1])
        self.assertIn("报告未保存", self.popup.call_args.args[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
