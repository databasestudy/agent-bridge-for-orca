import tempfile
import unittest
from pathlib import Path

from scripts import migration_demo as demo


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "profile"
        self.dest = self.home.parent / "backup"
        for path in [
            "orca-command.txt",
            ".codex/worker-launcher/policy.json",
            ".codex/worker-launcher/launcher-v2.exe",
            ".gemini/config/plugins/personal-guardrails/hooks.json",
            ".agents/skills/orca-codex-orchestrator/SKILL.md",
            ".codex/AGENTS.md",
            ".codex/config.toml",
        ]:
            file = self.home / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("original", "utf8")

    def test_preview(self):
        before = list(self.home.rglob("*"))
        report = demo.preview(self.home)
        self.assertEqual(report.get("command"), "original")
        self.assertEqual(set(report["conflicts"]), {"legacy", "shared", "personal_hook"})
        self.assertIn(".codex/AGENTS.md", report["preserve"])
        self.assertEqual(before, list(self.home.rglob("*")))

    def test_backup(self):
        (self.home / ".codex/auth.json").write_bytes(b"excluded")
        demo.backup(self.home, self.dest)
        policy = self.dest / ".codex/worker-launcher/policy.json"
        self.assertTrue(policy.is_file())
        self.assertFalse((self.dest / ".codex/auth.json").exists())
        demo.verify(self.home, self.dest)
        policy.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            demo.verify(self.home, self.dest)
        with self.assertRaises(FileExistsError):
            demo.backup(self.home, self.dest)
