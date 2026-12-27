"""One-confirmation commands exercised against a temporary Windows profile, never real settings."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization
import cli
import engine
import fixture
import inventory
import lifecycle
import occupancy
import wait_exit


class Window(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="obc-"))).resolve()
        fixture.seed(self.root)
        self.home = self.root / "profile"
        self.enterContext(patch.dict(os.environ, {"USERPROFILE": str(self.home)}))
        self.assertEqual(Path.home(), self.home)
        self.enterContext(patch.object(authorization, "_native", lambda h: self.assertEqual(h, self.home)))
        self.enterContext(patch.object(occupancy, "_check_processes", return_value=None))
        self.enterContext(patch("msvcrt.kbhit", return_value=False))
        fixture.put(self.home / "AppData/Local/Programs/orca/resources/bin/orca.exe", b"never execute")
        lines = [b"# untouched\r\n"] * 69
        lines[23] = "未获当轮明确批准前严禁传 `--approved`。\r\n".encode()
        lines[27] = "全局插件已通过 `PreToolUse` 和 `hooks/orca_dispatch_guard.py`\r\n".encode()
        (self.home / fixture.OLD / "rules/AGENTS.md").write_bytes(b"".join(lines))
        self.original = inventory.capture(self.home, {})
        self.host = (self.root / "host.json").read_bytes()

    def invoke(self, action, code=0, answer="y"):
        out = io.StringIO()
        with (
            patch("sys.stdout", out),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(out, "isatty", return_value=True),
            patch("builtins.input", side_effect=[answer]) as prompts,
            patch("getpass.getpass", side_effect=AssertionError("hidden prompt")),
        ):
            result = cli.main([action])
        self.assertEqual(result, code, out.getvalue())
        self.assertEqual(prompts.call_count, 0 if action == "status" or action in cli.ONLINE else 1)
        self.assertNotIn(str(self.home), out.getvalue())
        self.assertEqual(self.host, (self.root / "host.json").read_bytes())
        return out.getvalue()

    def test_online_cli_keeps_all_hosts_running_and_refuses_cold_fallback(self):
        with patch.object(cli, "wait"):
            self.invoke("install")
        work = cli.active(self.home)
        doc = engine.load(work)
        patch_data = cli.candidate.gate_bytes() + b"\n# synthetic route for CLI\n"
        with (
            patch.object(authorization, "online_account", lambda h: self.assertEqual(h, self.home)),
            patch.object(cli, "wait", side_effect=AssertionError("no wait")),
            patch.object(occupancy, "ensure_idle", side_effect=AssertionError("no host check")),
            patch.object(cli.online, "payload", return_value=("1.1.1", patch_data)),
        ):
            self.assertIn("可在线切换", self.invoke("status"))
            self.assertIn("切换成功", self.invoke("online-update"))
            self.assertIn("当前路由版本 1.1.1", self.invoke("status"))
            self.assertIn("已是当前", self.invoke("online-update"))
            self.assertIn("已回退", self.invoke("online-rollback"))
            self.assertIn("不会自动", self.invoke("online-rollback", 4))
            self.assertIn("切换成功", self.invoke("update"))
            self.assertIn("已回退", self.invoke("rollback"))
            self.assertEqual(engine.load(work)["bid"], doc["bid"])
            self.assertEqual(engine.load(work)["entry"], doc["entry"])
            self.assertEqual(engine.load(work)["tools"], doc["tools"])
        with patch.object(cli, "wait"):
            self.invoke("uninstall")
        self.assertEqual(self.original, inventory.capture(self.home, {}))

    def test_all_commands_sealed_consent_and_restore(self):
        self.invoke("install")
        work = cli.active(self.home)
        self.assertEqual(engine.load(work)["plan"]["rules"], "align-reviewed")
        self.assertFalse((work / "window.json").exists())
        self.invoke("status")
        with patch.object(wait_exit, "QUIET_SECONDS", 0), patch.object(wait_exit, "POLL_SECONDS", 0):
            with patch.object(lifecycle, "RELEASE", "1.2.0"):
                self.invoke("update")
                self.assertEqual(engine.load(work)["release"], "1.2.0")
                (self.home / engine.LAUNCH / "launcher-v2.exe").unlink()
                self.invoke("repair")
                self.invoke("rollback")
            self.assertEqual(engine.load(work)["release"], lifecycle.RELEASE)
            self.invoke("uninstall")
        self.assertIsNone(cli.active(self.home))
        self.assertEqual(self.original, inventory.capture(self.home, {}))
        self.assertEqual(len(list(work.parent.glob("cli-*.log"))), 5)

    def test_decline_and_wait_cancel_leave_no_transaction(self):
        self.invoke("install", 4, "")
        with patch("msvcrt.kbhit", return_value=True), patch("msvcrt.getwch", return_value="q"):
            self.invoke("install", 4)
        self.assertEqual(self.original, inventory.capture(self.home, {}))
        logs = list((self.home / "OrcaBridgeMaintenance").glob("cli-*.log"))
        self.assertEqual(len(logs), 2)
        for path in logs:
            log = path.read_text("ascii")
            self.assertIn("cancelled", log)
            self.assertNotIn("sample", log)
            self.assertNotIn(str(self.home), log)
        self.assertIsNone(cli.active(self.home))

    def test_reconfirm_after_real_changes(self):
        def drift(*args):
            (self.home / ".codex/config.toml").write_bytes(b'approval_policy="never"\n')

        with patch.object(cli, "wait", side_effect=drift):
            self.invoke("install", 4)
        self.assertIsNone(cli.active(self.home))
        self.assertTrue((self.home / fixture.OLD).is_dir())
