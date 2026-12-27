"""Test the same window layout under a synthetic account. No live plan or real settings."""

import ctypes
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization as auth
import engine
import fixture
import inventory
import occupancy
import personal
import timed_lab
import vault
import wizard


class SyntheticWindow(unittest.TestCase):
    def setUp(self):
        self.dialog = self.enterContext(patch.object(ctypes.windll.user32, "MessageBoxTimeoutW", create=True))
        expanded = self._testMethodName == "test_window_rollback_without_plan_file"
        root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="obt-" if expanded else "obw-"))
        ).resolve()
        self.ui = timed_lab.seed(root) if expanded else fixture.seed(root)
        self.h = root / "profile"
        self.enterContext(patch.dict(os.environ, {"USERPROFILE": str(self.h)}))
        self.assertEqual(self.h, Path.home())
        self.enterContext(patch.object(auth, "_native", lambda h: self.assertEqual(h, self.h)))
        self.enterContext(patch.object(occupancy, "_check_processes", lambda: None))
        self.enterContext(patch.object(auth, "__file__", str(root / "authorization.py")))
        self.file = root / "window.json"
        fixture.put(self.h / "AppData/Local/Programs/orca/resources/bin/orca.exe", b"never execute")
        lines = [b"# unchanged\r\n"] * 69
        lines[23] = "未获当轮明确批准前严禁传 `--approved`。\r\n".encode()
        lines[27] = "全局插件已通过 `PreToolUse` 和 `hooks/orca_dispatch_guard.py`\r\n".encode()
        self.rules = b"".join(lines)
        (self.h / fixture.OLD / "rules/AGENTS.md").write_bytes(self.rules)
        neighbor = self.h / fixture.PLUGINS / "other"
        fixture.put(neighbor / "plugin.json", {"name": "other", "version": "1"})
        fixture.put(neighbor / "skills/sample/SKILL.md", b"unchanged sibling")
        if expanded:
            for name in ("inactive", "alpha", "beta"):
                fixture.put(self.h / fixture.PLUGINS / name / "plugin.json", dict(name=name, version="1"))
            for rel in ("hooks.json", "hooks/hooks.json"):
                fixture.put(self.h / fixture.PLUGINS / "inactive" / rel, {"disabled": {"SessionStart": []}})
            config = self.h / personal.CONFIG
            doc = personal.strict(config.read_bytes())
            doc["plugins"]["inactive"] = {"enabled": False}
            config.write_bytes(personal.encode(doc))
            before = inventory.capture(self.h, self.ui)
            diff = sum(map(len, before["files"].values())) - timed_lab.BYTES
            padding = next(k for k in before["files"] if k.endswith("/data0.bin"))
            raw = before["files"][padding]
            (self.h / padding).write_bytes(raw[: len(raw) - diff] + b"x" * max(-diff, 0))
        now = datetime.now(UTC)
        self.plan = dict(
            window_id="42" * 16,
            operator="synthetic",
            scope="observe",
            rules="align-reviewed",
            rules_sha256=hashlib.sha256(self.rules).hexdigest(),
            baseline_sha256=engine.baseline(inventory.capture(self.h, self.ui), engine.neighbors(self.h)),
            candidate=auth.candidate.MENU_LABEL,
            starts_at=(now - timedelta(minutes=1)).isoformat(),
            stop_changes_at=(now + timedelta(minutes=14)).isoformat(),
            ends_at=(now + timedelta(minutes=29)).isoformat(),
            queue_reviewed=True,
            permissions_reviewed=True,
            recovery_rehearsed=True,
        )
        self.work = self.h / "OrcaBridgeMaintenance" / self.plan["window_id"]
        self.file.write_text(json.dumps(self.plan), encoding="utf-8")
        if expanded or self._testMethodName == "test_wait_cancel_plan_at_install":
            self.enterContext(patch.object(wizard, "__file__", str(root / "wizard.py")))
            self.enterContext(patch.object(wizard, "ROOT", self.work.parent))
            self.ui = dict(
                command=self.ui["command"], arguments="sample-hidden", permission="preserved", runtime="local"
            )
        else:
            vault.private_dir(self.work.parent)
            vault.private_dir(self.work)

    def menu(self, answers, expected):
        output = io.StringIO()
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(output, "isatty", return_value=True),
            patch("sys.stdout", output),
            patch("builtins.input", side_effect=answers) as prompts,
            patch("msvcrt.kbhit", return_value=False),
            patch(
                "getpass.getpass",
                side_effect=[self.ui[key] for key in ("arguments", "permission", "runtime")],
            ),
        ):
            code = wizard.main([])
        text = output.getvalue()
        self.assertNotIn(self.ui["arguments"], text)
        self.assertEqual(code, expected, text)
        self.assertEqual(prompts.call_count, len(answers))
        return text

    def test_wait_cancel_plan_at_install(self):
        before = inventory.capture(self.h, self.ui)

        def process_snapshot():
            if (self.h / fixture.RUNTIME / "launcher-v2.exe").exists() and self.file.exists():
                self.file.unlink()

        with (
            patch.object(occupancy, "_check_processes", process_snapshot),
            patch.object(occupancy, "ensure_unused"),
        ):
            output = self.menu(["5", "MATCH", "WAIT-MIGRATE"], 3)
        self.assertIn("回滚成功", output)
        self.assertIn("回滚成功", next(self.work.glob("Bridge-*.md")).read_text("utf8"))
        self.assertNotIn("文件已迁移并核对", output)
        self.assertFalse(self.file.exists())
        self.assertEqual(engine.load(self.work)["phase"], "restored")
        self.assertEqual(inventory.capture(self.h, self.ui), before)

    def test_window_rollback_without_plan_file(self):
        before = inventory.capture(self.h, self.ui)
        counts = {key: len(before[key]) for key in timed_lab.COUNTS}
        self.assertEqual(counts, timed_lab.COUNTS)
        self.assertEqual(sum(map(len, before["files"].values())), timed_lab.BYTES)
        siblings = engine.neighbors(self.h)
        self.assertEqual(len(siblings), 4)
        # The synthetic host exits only after the first complete busy probe.
        stamps = []

        def process_snapshot():
            if len(stamps) < 2:
                self.assertFalse(self.work.parent.exists())
                stamps.append(time.monotonic_ns())
                raise occupancy.Busy("synthetic host")
            if len(stamps) == 2:
                stamps.append(time.monotonic_ns())
            if len(stamps) == 3 and self.work.parent.exists():
                stamps.append(time.monotonic_ns())

        start = time.monotonic_ns()
        with patch.object(occupancy, "_check_processes", process_snapshot):
            output = self.menu(["5", "MATCH", "WAIT-MIGRATE"], 0)
        self.assertIn("仍有宿主", output)
        self.assertIn("空闲复核通过", output)
        self.assertEqual(output.count("文件已迁移并核对"), 1)
        self.assertIn("无需修改", output)
        self.assertNotIn("设置仍须本人改指", output)
        self.assertTrue(Path(self.ui["command"]).is_file())
        reports = list(self.work.glob("Bridge-*.md"))
        self.assertEqual(len(reports), 1)
        self.assertIn("固定入口", reports[0].read_text("utf8"))
        self.assertNotIn(self.ui["arguments"], reports[0].read_text("utf8"))
        self.dialog.assert_called_once()
        self.assertEqual(len(stamps), 4)
        self.assertGreaterEqual(stamps[-1] - stamps[2], 5 * timed_lab.NS)
        new = (self.h / fixture.NEW / "rules/AGENTS.md").read_bytes()
        self.assertNotIn(b"--approved", new)
        self.assertNotIn(b"orca_dispatch_guard.py", new)
        self.assertEqual(new.count(b"# unchanged\r\n"), 67)
        self.assertEqual(engine.neighbors(self.h), siblings)
        self.assertEqual(engine.load(self.work)["phase"], "handoff")
        self.assertEqual(engine.load(self.work)["source"], engine.candidate.SOURCE)
        self.assertEqual(
            personal.strict((self.h / fixture.RUNTIME / "policy.json").read_bytes()), {"mode": "observe"}
        )
        self.file.unlink()
        split = time.monotonic_ns()
        import chain

        with patch.object(chain, "_sample", return_value=set()):
            self.assertIn("静态检查通过", self.menu(["7"], 0))
            cli = self.h / "AppData/Local/Programs/orca/resources/bin/orca.exe"
            previous = cli.read_bytes()
            cli.write_bytes(b"changed bytes")
            try:
                self.assertIn("Orca 版本", self.menu(["7"], 5))
            finally:
                cli.write_bytes(previous)
        with patch.object(chain, "_sample", return_value={("bypass", ())}):
            self.assertIn("疑似绕过", self.menu(["7"], 4))
        self.assertIn("原件、联接和缺项已核实", self.menu(["3", "1", "RESTORE"], 0))
        self.assertEqual(len(list(self.work.glob("Bridge-*.md"))), 5)
        self.assertEqual((self.h / fixture.OLD / "rules/AGENTS.md").read_bytes(), self.rules)
        self.assertEqual(
            (self.h / fixture.PLUGINS / "other/skills/sample/SKILL.md").read_bytes(), b"unchanged sibling"
        )
        self.assertFalse((self.h / fixture.RUNTIME).exists())
        self.assertEqual(engine.neighbors(self.h), siblings)
        self.assertEqual(inventory.capture(self.h, self.ui), before)
        self.assertEqual(engine.load(self.work)["phase"], "restored")
        times = timed_lab.budget(start, split, time.monotonic_ns())
        self.assertTrue(all(times[k] for k in ("forward_ok", "restore_ok", "total_ok")))
        self.measurement = dict(
            scope="synthetic-window",
            live=False,
            counts=counts,
            bytes=timed_lab.BYTES,
            policy="observe",
            rules="align-reviewed",
            pinned_siblings=4,
            plan_removed=True,
            restored=True,
            native_identity="simulated",
            host_processes="simulated",
            handles="Windows",
            settings="simulated",
            flow="menu-5-to-menu-3",
            wait_to_workspace_s=timed_lab.seconds(stamps[-1] - start),
            **times,
        )

    def test_changed_sibling_blocks_before_first_move(self):
        (self.h / fixture.PLUGINS / "other/skills/sample/SKILL.md").write_bytes(b"changed")
        with patch.object(occupancy, "ensure_unused"), self.assertRaisesRegex(engine.Blocked, "审阅基线"):
            engine.install(self.work, self.ui, plan=self.plan)
        self.assertTrue((self.h / fixture.LINK).is_junction())

    def test_drift_from_reviewed_rules(self):
        (self.h / fixture.OLD / "rules/AGENTS.md").write_bytes(self.rules + b"x")
        with self.assertRaisesRegex(engine.Blocked, "审阅"):
            engine.install(self.work, self.ui, plan=self.plan)
        self.assertTrue((self.h / fixture.LAUNCH).is_dir())

    def test_home_wide_exclusion(self):
        other = self.work.with_name("12" * 16)
        other.mkdir()
        with engine.exclusive(self.work):
            with self.assertRaises(engine.Blocked):
                with engine.exclusive(other):
                    self.fail("second writer entered")

    def test_window_closes_after_first_move(self):
        link = self.h / fixture.LINK
        read = auth._read

        def expire():
            if not link.is_junction():
                raise ValueError("closed")
            return read()

        with (
            patch.object(auth, "_read", expire),
            patch.object(occupancy, "ensure_unused"),
            self.assertRaises(engine.Returned) as raised,
        ):
            engine.install(self.work, self.ui, plan=self.plan)
        self.assertEqual(str(raised.exception.__cause__), "closed")
        self.assertTrue(link.is_junction())
        self.assertFalse((self.h / fixture.RUNTIME).exists())

    def test_recovery_authority_cannot_install(self):
        import candidate

        candidate.stage(self.work)
        with auth.real_session(self.work, self.h, self.plan, restoring=True):
            with self.assertRaisesRegex(ValueError, "正向"):
                candidate.manage(self.work, self.h, "install", False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
