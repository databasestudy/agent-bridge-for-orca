"""Only synthetic, private inputs. No real operation is authorized by these tests."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization
import cli
import engine
import fixture
import inventory
import lifecycle
import test_ancestry


class Command(unittest.TestCase):
    def test_no_implicit_action_no_redirect_no_yes_flag(self):
        for args, code in (
            ([], 0),
            (["--help"], 0),
            (["install", "--yes"], 2),
            (["update", "--home", "ignored"], 2),
            (["other"], 2),
        ):
            with (
                self.subTest(args=args),
                patch.object(cli, "operate") as action,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(cli.main(args), code)
                action.assert_not_called()
        for action in cli.MUTATING:
            with (
                patch.object(cli, "operate") as call,
                patch.object(sys, "stdin", io.StringIO("Y\n")),
                redirect_stdout(io.StringIO()),
            ):
                self.assertNotEqual(cli.main([action]), 0)
                call.assert_not_called()

    def test_independent_node_and_git_only(self):
        a = test_ancestry
        git = a.PF / "Git"
        for middle in [
            (a.PF / "nodejs/node.exe", a.CMD, a.PF / "nodejs/node.exe", a.PS),
            (git / "usr/bin/bash.exe", git / "bin/bash.exe", a.CMD),
        ]:
            with a.launch(a.PYTHON, a.PY, *middle, a.EXPLORER):
                authorization.ancestry.ensure_independent()
        for middle in [
            (a.LOCAL / "node.exe", a.CMD),
            (a.LOCAL / "Git/usr/bin/bash.exe", a.PS),
            (a.PF / "nodejs/node.exe", a.LOCAL / "codex.exe"),
        ]:
            with a.launch(a.PYTHON, a.PY, *middle, a.EXPLORER), self.assertRaises(ValueError):
                authorization.ancestry.ensure_independent()

    def test_auto_plan_is_ephemeral_frozen_and_timed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture.seed(root)
            home = root / "profile"
            base = cli.review(home)
            plan = cli.new_plan(base)
            self.assertEqual(plan["candidate"], "9f3a6b5+" + cli.candidate.BOOT[:12])
            with patch.object(authorization, "_native"), patch.object(Path, "home", return_value=home):
                with authorization.confirmed_plan(plan):
                    self.assertTrue(120 < authorization.check_pending(plan) <= 900)
                    plan["baseline_sha256"] = "a" * 64
                    with self.assertRaises(ValueError):
                        authorization.check_pending(plan)
                self.assertIsNone(authorization._pin.get())
            self.assertFalse((root / "window.json").exists())
            self.assertEqual(base["rules"], "keep-reviewed")

    def test_first_time_status_and_logs_never_show_local_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture.seed(root)
            home = root / "profile"
            before = inventory.capture(home, {})
            out = io.StringIO()
            tools = cli.health.snapshot()
            with (
                patch.object(cli.health, "snapshot", return_value=tools),
                patch.object(Path, "home", return_value=home),
                redirect_stdout(out),
            ):
                self.assertEqual(cli.main(["status"]), 0)
            self.assertNotIn(str(home), out.getvalue())
            self.assertEqual(before, inventory.capture(home, {}))
            self.assertFalse((home / "OrcaBridgeMaintenance").exists())


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.work / "profile"
        fixture.seed(self.work)
        self.before = inventory.capture(self.home, {})
        engine.install(self.work, cli.metadata(self.home))

    def test_repair_update_rollback_uninstall(self):
        work, home = self.work, self.home
        first = engine.load(work)
        self.assertEqual(first["release"], lifecycle.RELEASE)
        f = home / engine.TARGETS["worker"] / "SKILL.md"
        content = f.read_bytes()
        f.unlink()
        (home / engine.LAUNCH / "launcher-v2.exe").write_bytes(b"damaged")
        lifecycle.perform(work, "repair")
        self.assertEqual(f.read_bytes(), content)
        self.assertEqual(engine.check_installation(work, home)["status"], "ok")
        self.assertEqual(lifecycle.perform(work, "update"), "current")
        with patch.object(lifecycle, "RELEASE", "1.2.0"):
            lifecycle.perform(work, "update")
            self.assertEqual(engine.load(work)["release"], "1.2.0")
            self.assertNotEqual(engine.load(work)["bid"], first["bid"])
            self.assertEqual(engine.check_installation(work, home)["status"], "ok")
            lifecycle.perform(work, "rollback")
        self.assertEqual(engine.load(work)["bid"], first["bid"])
        self.assertEqual(engine.load(work)["release"], first["release"])
        self.assertEqual(engine.check_installation(work, home)["status"], "ok")
        lifecycle.perform(work, "uninstall")
        self.assertEqual(inventory.capture(home, {}), self.before)

    def test_failure_and_crash_are_reversible(self):
        first = engine.load(self.work)

        def fault(stage):
            if stage == "published-2":
                raise RuntimeError("synthetic")

        def crash(stage):
            if stage == "parked-3":
                raise SystemExit(71)

        with patch.object(lifecycle, "RELEASE", "1.2.0"):
            with self.assertRaises(engine.Returned):
                lifecycle.perform(self.work, "update", checkpoint=fault)
            self.assertEqual(first, engine.load(self.work))
            with self.assertRaises(SystemExit):
                lifecycle.perform(self.work, "update", checkpoint=crash)
            self.assertEqual(engine.load(self.work)["phase"], "switching")
            lifecycle.perform(self.work, "rollback")
            self.assertEqual(first, engine.load(self.work))
            self.assertEqual(engine.check_installation(self.work, self.home)["status"], "ok")
        lifecycle.perform(self.work, "rollback")
        self.assertEqual(self.before, inventory.capture(self.home, {}))

    def test_resume_uninstall_on_both_sides_of_launcher_restore(self):
        move = engine.move
        stops = [self.work / "ready", self.home]

        def cut(src, dst, key, pin):
            move(src, dst, key, pin)
            if stops and key == engine.LAUNCH and dst == stops[0]:
                stops.pop(0)
                raise SystemExit(72)

        with patch.object(engine, "move", cut):
            for verb in ("uninstall", "rollback"):
                with self.assertRaises(SystemExit):
                    lifecycle.perform(self.work, verb)
                self.assertEqual(engine.load(self.work)["phase"], "reverting")
        self.assertFalse(stops)
        lifecycle.perform(self.work, "rollback")
        self.assertEqual(inventory.capture(self.home, {}), self.before)

    def test_missing_policy_can_be_repaired_never_overwrite_changed_policy(self):
        policy = self.home / fixture.RUNTIME / "policy.json"
        expected = policy.read_bytes()
        policy.write_bytes(b'{"mode":"enabled"}')
        with self.assertRaises(ValueError):
            lifecycle.perform(self.work, "repair")
        self.assertEqual(policy.read_bytes(), b'{"mode":"enabled"}')
        policy.unlink()
        lifecycle.perform(self.work, "repair")
        self.assertEqual(policy.read_bytes(), expected)

    def test_drift_cannot_be_laundered_by_repair(self):
        extra = self.home / engine.TARGETS["worker"] / "personal.txt"
        extra.write_bytes(b"keep")
        for verb in ("repair", "update", "uninstall"):
            with self.assertRaises(ValueError):
                lifecycle.perform(self.work, verb)
            self.assertEqual(extra.read_bytes(), b"keep")
        extra.unlink()
        cfg = self.home / ".codex/config.toml"
        cfg.write_bytes(b'sandbox_mode="danger-full-access"\n')
        for verb in ("repair", "update", "rollback"):
            with self.assertRaises(ValueError):
                lifecycle.perform(self.work, verb)
            self.assertEqual(cfg.read_bytes(), b'sandbox_mode="danger-full-access"\n')

    def test_rebuild_after_dependency_update_and_restore_without_false_compatibility(self):
        before = engine.load(self.work)
        tools = {k: dict(v) for k, v in before["tools"].items()}
        tools["codex"]["version"] = "0.181.0"
        with patch.object(cli.health, "snapshot", return_value=tools):
            (self.home / engine.LAUNCH / "launcher-v2.exe").unlink()
            self.assertEqual(lifecycle.perform(self.work, "update", expected_tools=tools), "update")
            self.assertEqual(engine.load(self.work)["tools"], tools)
            self.assertEqual(lifecycle.perform(self.work, "rollback"), "incompatible")
            self.assertEqual(engine.load(self.work)["tools"], before["tools"])
            self.assertEqual(engine.check_installation(self.work, self.home)["status"], "warning")
