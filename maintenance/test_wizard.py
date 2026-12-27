"""Exercise the public entry points without selecting a real user profile."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wizard  # noqa: E402


def console(*args, answer=""):
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", HERE / "wizard.py", *args],
        input=answer,
        text=True,
        encoding="utf8",
        capture_output=True,
        timeout=120,
    )


class Console(unittest.TestCase):
    def test_wait_menu_is_explicit_and_interactive_only(self):
        p = console(answer="5\nWAIT-MIGRATE\n")
        self.assertEqual(p.returncode, 2)
        self.assertIn("等待退出后自动迁移", p.stdout)
        self.assertIn("独立交互窗口", p.stdout)
        self.assertNotIn("正在备份", p.stdout)
        self.assertEqual(console("--wait").returncode, 2)

    def test_preflight_has_no_write_or_recovery(self):
        with (
            patch("builtins.input", return_value="4"),
            patch.object(wizard.authorization, "_native") as native,
            patch("occupancy.ensure_idle") as idle,
            patch.object(wizard.engine, "install") as install,
            patch.object(wizard.engine, "restore") as restore,
            patch.object(wizard.vault, "private_dir") as mkdir,
        ):
            self.assertEqual(wizard.main([]), 0)
            native.assert_called_once_with(Path.home())
            idle.assert_called_once_with(Path.home())
            install.assert_not_called()
            restore.assert_not_called()
            mkdir.assert_not_called()

    def test_expired_after_install_does_not_invite_redirect(self):
        plan = dict(stop_changes_at="x", ends_at="y", rules="align-reviewed")
        with (
            patch.object(wizard.authorization, "window", return_value=plan),
            patch.object(wizard.authorization, "remaining", side_effect=ValueError("超时")),
            self.assertRaisesRegex(wizard.engine.Blocked, "恢复"),
        ):
            wizard.handoff(plan)

    def test_cannot_supply_an_external_path_or_switch(self):
        for args in (("--home", "elsewhere"), ("--apply",), ("--rehearse", "--live"), ("--live",)):
            p = console(*args)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn("elsewhere", p.stdout + p.stderr)

    def test_cancel_and_noninteractive(self):
        for answer in ("0\n", "\n", "2\n", "3\n"):
            p = console(answer=answer)
            self.assertEqual(p.returncode, 0 if answer in ("0\n", "\n") else 2)
            self.assertIn("隔离", p.stdout)
            self.assertNotIn("Traceback", p.stderr)

    def test_rehearsal(self):
        p = console("--rehearse")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("3/3", p.stdout)
        self.assertIn("73", p.stdout)
        self.assertNotIn(str(Path.home()), p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
