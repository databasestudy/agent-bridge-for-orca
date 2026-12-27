"""Only temporary profiles. No real upgrade or application launch."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate
import cli
import engine
import fixture
import health
import inventory
import lifecycle
import slot_loader


class Commands(unittest.TestCase):
    def test_tool_only_candidate_keeps_runtime_versions(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["--help"]), 0)
        self.assertIn("CLI 1.1.1", out.getvalue())
        self.assertEqual(lifecycle.RELEASE, "1.1.0")
        self.assertEqual(cli.online.payload(), ("1.1.0", candidate.gate_bytes()))

    def test_desktop_tools_for_online_calls_only(self):
        import os

        original = os.environ["PATH"]
        with (
            patch.dict(os.environ, {"CODEX_THREAD_ID": "fixture"}),
            patch.object(cli, "_desktop_path", return_value="desktop") as lookup,
            patch.object(cli, "main", side_effect=lambda _: os.environ["PATH"]),
        ):
            for command in ("status", "online-update", "online-rollback"):
                self.assertEqual(cli.entry([command]), "desktop")
                self.assertEqual(os.environ["PATH"], original)
            for command in ("install", "update", "rollback", "rehearse"):
                self.assertEqual(cli.entry([command]), original)
            self.assertEqual(lookup.call_count, 3)

    def test_route_package_cannot_bootstrap_a_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(candidate, "ROUTE_SHA", "2" * 64):
            work = Path(tmp).resolve()
            ui = fixture.seed(work)
            original = inventory.capture(work / "profile", ui)
            with self.assertRaisesRegex(engine.Blocked, "路由补丁包"):
                engine.install(work, ui)
            self.assertFalse((work / engine.JOURNAL).exists())
            self.assertEqual(inventory.capture(work / "profile", ui), original)

    def test_online_commands_are_distinct_and_do_not_fall_back(self):
        out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(Path, "home", return_value=Path(root)),
            patch.object(cli.authorization, "online_account"),
            redirect_stdout(out),
            patch.object(cli, "operate", side_effect=AssertionError("cold path")),
        ):
            self.assertEqual(cli.main(["--help"]), 0)
            for action in ("online-update", "online-rollback"):
                self.assertIn(action, out.getvalue())
                self.assertEqual(cli.main([action, "--yes"]), 2)
                with patch.object(cli, "active", return_value=None):
                    self.assertEqual(cli.main([action]), 4)


class Online(unittest.TestCase):
    def setUp(self):
        import online

        self.module = online
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="live-lab-"))).resolve()
        self.home = self.work / "profile"
        self.ui = fixture.seed(self.work)
        self.ui["capture"] = "fixed"
        self.before = inventory.capture(self.home, self.ui)
        engine.install(self.work, self.ui)
        self.runtime = self.home / engine.TARGETS["runtime"]
        self.directory = self.runtime / "runtime/online-v1"
        self.original = engine.load(self.work)
        self.new = candidate.gate_bytes() + b"\n# checked fixture\n"

    def change(self, action="update", version="1.1.1", content=None, **options):
        with patch.object(self.module, "payload", return_value=(version, content or self.new)):
            return self.module.perform(self.work, action, **options)

    def test_compatibility_and_preserved_base(self):
        m = self.module
        self.assertEqual(lifecycle.RELEASE, "1.1.0")
        self.assertEqual(m.plan(self.work, self.home, self.original, "update")[0], "current")
        self.assertFalse(self.directory.exists())
        with patch.object(m, "payload", return_value=("1.1.1", self.new)):
            self.assertEqual(m.plan(self.work, self.home, self.original, "update")[0], "online")
        with patch.object(health, "snapshot", return_value={}):
            self.assertEqual(m.plan(self.work, self.home, self.original, "update")[0], "restart")
            with self.assertRaises(ValueError):
                self.change()
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.change(), "updated")
        self.assertEqual(self.change(), "current")
        with self.assertRaises(ValueError):
            self.change(content=self.new + b"\n")
        self.assertEqual(self.change(version="1.1.2", content=self.new + b"\n"), "updated")
        for version in ("1.1.1", "1.1.0"):
            self.assertEqual(self.change("rollback"), "rolled-back")
            self.assertEqual(slot_loader.slot_state(self.runtime)["active"]["version"], version)
        with self.assertRaises(ValueError):
            self.change("rollback")
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assertEqual(inventory.capture(self.home, self.ui), self.before)

    def test_abort_and_reentry_never_adopt_an_unknown_pointer(self):
        path = self.home / engine.personal.CONFIG
        config = engine.personal.strict(path.read_bytes())
        config["plugins"]["orca-agent-bridge"] = {"enabled": True}
        registered = engine.personal.encode(config)
        path.write_bytes(registered)

        def failure(step):
            if step == "published":
                raise OSError("fault")

        def interrupt(step):
            if step == "prepared":
                raise SystemExit(73)

        with self.assertRaises(engine.Returned):
            self.change(checkpoint=failure)
        self.assertEqual(self.original, engine.load(self.work))
        self.assertEqual(slot_loader.slot_state(self.runtime)["active"], slot_loader.slot_base())
        self.assertEqual(self.change(), "updated")
        pointer = self.directory / "active.dpapi"
        raw = pointer.read_bytes()
        with self.assertRaises(SystemExit):
            self.change("rollback", checkpoint=interrupt)
        pointer.write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.change("rollback")
        self.assertEqual(pointer.read_bytes(), b"unknown")
        pointer.write_bytes(raw)
        self.assertEqual(self.change("rollback"), "recovered")
        self.assertEqual(pointer.read_bytes(), raw)
        self.assertEqual(self.change("rollback"), "rolled-back")
        self.assertEqual(path.read_bytes(), registered)

    def test_no_live_write_after_tampering(self):
        policy = self.runtime / "policy.json"
        raw = policy.read_bytes()
        policy.write_bytes(b'{"mode":"enabled"}')
        with self.assertRaises(ValueError):
            self.change()
        self.assertFalse(self.directory.exists())
        policy.write_bytes(raw)
        with self.assertRaises((SyntaxError, ValueError)):
            self.change(content=b"unparseable(")
        self.assertEqual(self.change(), "updated")
        state = slot_loader.slot_state(self.runtime)
        route = self.directory / "versions" / state["active"]["sha256"] / "profile_gate.py"
        route.write_bytes(b"raise SystemExit(1)")
        with self.assertRaises(ValueError):
            self.change(version="1.1.2")
        self.assertEqual(slot_loader.slot_state(self.runtime), state)
        self.assertEqual(self.change("rollback"), "rolled-back")
        self.assertEqual(route.read_bytes(), b"raise SystemExit(1)")

    def test_final_recheck_rolls_back_without_rewriting_the_external_change(self):
        path = self.home / engine.TARGETS["worker"] / "SKILL.md"
        preserved = path.read_bytes()
        changed = preserved + b"\n# external change\n"

        def drift(step):
            if step == "verified":
                path.write_bytes(changed)

        with self.assertRaises(engine.Returned):
            self.change(checkpoint=drift)
        self.assertEqual(path.read_bytes(), changed)
        self.assertEqual(engine.load(self.work), self.original)
        self.assertEqual(slot_loader.slot_select(self.runtime, "after-failure"), slot_loader.slot_base())
        path.write_bytes(preserved)
        self.assertEqual(self.change(), "updated")
        current = engine.load(self.work)
        self.assertEqual(lifecycle.perform(self.work, "repair"), "healthy")
        self.assertEqual(current, engine.load(self.work))
        with (
            patch.object(candidate, "ROUTE_SHA", "3" * 64),
            self.assertRaisesRegex(engine.Blocked, "路由补丁包"),
        ):
            lifecycle.perform(self.work, "update")
        with self.assertRaisesRegex(engine.Blocked, "请先在线回退"):
            lifecycle.perform(self.work, "rollback")
        self.assertEqual(current, engine.load(self.work))
        self.assertEqual(self.change("rollback"), "rolled-back")

    def test_missing_fixed_gate_can_be_repaired_without_trusting_the_broken_tree(self):
        self.assertEqual(self.change(), "updated")
        fixed = self.runtime / "profile_gate.py"
        fixed.unlink()
        pointer = self.directory / "active.dpapi"
        original = pointer.read_bytes()
        pointer.write_bytes(b"foreign")
        with self.assertRaises(ValueError):
            lifecycle.perform(self.work, "repair")
        self.assertEqual(pointer.read_bytes(), b"foreign")
        pointer.write_bytes(original)
        self.assertEqual(lifecycle.perform(self.work, "repair"), "repair")
        self.assertEqual(fixed.read_bytes(), candidate.boot_bytes())
        self.assertEqual(slot_loader.slot_state(self.runtime)["active"], slot_loader.slot_base())
        archived = list(
            self.work.glob("*/previous/" + engine.TARGETS["runtime"] + "/runtime/online-v1/active.dpapi")
        )
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].read_bytes(), original)
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assertEqual(inventory.capture(self.home, self.ui), self.before)


if __name__ == "__main__":
    unittest.main()
