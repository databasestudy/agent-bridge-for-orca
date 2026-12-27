"""End-to-end tests use only fresh synthetic Windows profiles."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine
import fixture as f


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.work / "profile"
        self.ui = f.seed(self.work)
        self.before = self.snapshot()

    def snapshot(self):
        result = {}

        def walk(path):
            for child in path.iterdir():
                rel = child.relative_to(self.home).as_posix()
                if child.is_junction():
                    result[rel] = str(child.readlink())
                elif child.is_dir():
                    result[rel] = None
                    walk(child)
                else:
                    result[rel] = child.read_bytes()

        walk(self.home)
        return result

    def test_fixed_entry_leaves_host_unchanged_and_recovers_without_manual_edit(self):
        h = self.home
        host = (self.work / "host.json").read_bytes()
        engine.install(self.work, self.ui)
        entry = Path(self.ui["command"])
        self.assertTrue(entry.is_file(), "固定入口缺失，Orca 仍需手工改指")
        self.assertEqual(entry.read_bytes()[:2], b"MZ")
        self.assertEqual(list(entry.parent.iterdir()), [entry])
        self.assertEqual((self.work / "host.json").read_bytes(), host)
        self.assertEqual(engine.check_installation(self.work, h)["status"], "ok")
        self.assertFalse((h / f.LINK).is_junction())
        self.assertTrue((h / f.LINK).with_name("keep-sibling").is_junction())
        self.assertEqual(json.loads((h / f.RUNTIME / "policy.json").read_bytes()), {"mode": "observe"})
        self.assertEqual((h / f.NEW / "rules/AGENTS.md").read_bytes(), self.before[f.OLD + "rules/AGENTS.md"])
        self.assertEqual((h / ".codex/config.toml").read_bytes(), self.before[".codex/config.toml"])
        self.assertEqual(
            set(json.loads((h / f.NEW / "hooks.json").read_bytes())),
            {"captain-crew-guard", "orca-subagent-route-guard"},
        )
        self.assertEqual(set(json.loads((h / ".gemini/config/hooks.json").read_bytes())), {"orca-status"})
        self.assertEqual(
            set(json.loads((h / f.PLUGINS / "orca-agent-bridge/hooks.json").read_bytes())),
            {"orca-agent-bridge"},
        )
        engine.restore(self.work, confirm=lambda ui: self.fail("不应打开设置页"))
        self.assertEqual((self.work / "host.json").read_bytes(), host)
        self.assertEqual(self.before, self.snapshot())
        engine.restore(self.work)
        self.assertEqual(self.before, self.snapshot())

    def fail_at(self, name):
        def fail(step):
            if step == name:
                raise RuntimeError("injected failure")

        with self.assertRaises(engine.Returned) as raised:
            engine.install(self.work, self.ui, checkpoint=fail)
        self.assertEqual(str(raised.exception.__cause__), "injected failure")
        self.assertEqual(self.before, self.snapshot())

    def test_half_parked(self):
        self.fail_at("park-3")

    def test_after_install(self):
        self.fail_at("installed")

    def test_failure_at_fixed_entry_publication(self):
        self.fail_at("entry-published")

    def test_failure_before_fixed_entry_publication(self):
        self.fail_at("entry-ready")

    def test_update_during_acceptance_never_becomes_the_baseline(self):
        self.reject_update_at("entry-published")

    def test_update_after_self_test_stops_final_handoff(self):
        self.reject_update_at("verified")

    def reject_update_at(self, stage):
        import health

        # Substitute an inert agy.exe on the search path, never write to the real one.
        tool = self.work / "agy.exe"
        tool.write_bytes(b"synthetic v1")
        import os

        with patch.dict(os.environ, {"PATH": str(self.work) + os.pathsep + os.environ["PATH"]}):

            def update(step):
                if step == stage:
                    tool.write_bytes(b"synthetic v2")

            before = health.snapshot()
            with self.assertRaises(engine.Returned) as raised:
                engine.install(self.work, self.ui, checkpoint=update)
            self.assertIn("版本", str(raised.exception.__cause__))
            self.assertEqual(engine.load(self.work)["tools"], before)
            self.assertEqual(tool.read_bytes(), b"synthetic v2")
        self.assertEqual(self.before, self.snapshot())

    def test_unrelated_codex_earlier_on_path_does_not_certify_actual_binding(self):
        import os

        import health

        root = self.work / "alternate"
        f.put(root / "codex.cmd", b"not invoked")
        npm = root / "node_modules/@openai/codex"
        f.put(npm / "bin/codex.exe", b"synthetic")
        f.put(npm / "bin/codex.js", b"synthetic")
        f.put(npm / "package.json", {"name": "@openai/codex", "version": "1.2.3"})
        with patch.dict(os.environ, {"PATH": str(root) + os.pathsep + os.environ["PATH"]}):
            self.assertTrue(health.complete(health.snapshot()))
            with self.assertRaises(engine.Returned) as raised:
                engine.install(self.work, self.ui)
            self.assertIn("绑定", str(raised.exception.__cause__))
        self.assertEqual(self.before, self.snapshot())

    def test_bad_fixed_entry_must_not_be_run_or_overwritten(self):
        engine.install(self.work, self.ui)
        entry = Path(self.ui["command"])
        original = entry.read_bytes()
        entry.write_bytes(b"not a program")
        dirty = self.snapshot()
        with self.assertRaises(ValueError):
            engine.restore(self.work)
        self.assertEqual(dirty, self.snapshot())
        entry.write_bytes(original)
        engine.restore(self.work)
        self.assertEqual(self.before, self.snapshot())

    def test_runtime_writes_cannot_be_mistaken_for_a_clean_restore_point(self):
        engine.install(self.work, self.ui)
        log = self.home / f.RUNTIME / "logs/route-sample.jsonl"
        log.write_bytes(b"private synthetic log")
        status = engine.check_installation(self.work, self.home)
        self.assertEqual(status["status"], "drift")
        self.assertNotIn("private", str(status))
        before = self.snapshot()
        with self.assertRaises(engine.Blocked):
            engine.restore(self.work)
        self.assertEqual(before, self.snapshot())

    def test_invalid_build_config_returns_verified_original(self):
        (self.home / ".codex/config.toml").write_bytes(b"broken = [")
        original = self.snapshot()
        with self.assertRaises(engine.Returned):
            engine.install(self.work, self.ui)
        self.assertEqual(original, self.snapshot())
        self.assertEqual(len(list((self.work / "failed-stage/archive").glob("failed-*"))), 1)
        engine.restore(self.work)
        self.assertEqual(original, self.snapshot())

    def test_untouched_neighbors_are_part_of_the_fingerprint(self):
        h = self.home
        sibling = h / f.PLUGINS / "independent"
        f.put(sibling / "plugin.json", {"name": "independent", "version": "1"})
        f.put(sibling / "skills/sample/SKILL.md", b"unrelated")
        prior = engine.protected(h)
        (sibling / "skills/sample/SKILL.md").write_bytes(b"external change")
        self.assertNotEqual(prior, engine.protected(h))
        with self.assertRaisesRegex(engine.Blocked, "审阅"):
            engine.install(self.work, self.ui)
        self.assertTrue((h / f.LAUNCH).is_dir())
        f.put(sibling / "hooks.json", {"other": {"PreToolUse": []}})
        with self.assertRaises(ValueError):
            engine.protected(h)

    def test_after_partial_placement(self):
        self.fail_at("place-2")

    def old_transaction(self):
        # Reproduce a v1 handoff to exercise recovery of already issued tools.
        engine.install(self.work, self.ui)
        (self.home / f.LAUNCH).rename(self.work / "synthetic-old-tool")
        doc = engine.load(self.work)
        doc.update(version=1, exposed=True)
        for key in ("entry", "tools", "receipt"):
            doc.pop(key, None)
        engine.record(self.work, doc, "handoff")

    def test_uncertain_ui_stops_then_resumes(self):
        self.old_transaction()
        with self.assertRaises(engine.Blocked):
            engine.restore(self.work, confirm=lambda ui: False)
        self.assertTrue((self.home / f.RUNTIME).exists())
        self.assertTrue((self.home / f.LAUNCH).exists())
        engine.restore(self.work, confirm=lambda ui: ui == self.ui)
        self.assertEqual(self.before, self.snapshot())

    def test_drift_or_lock_preserves_site(self):
        engine.install(self.work, self.ui)
        h = self.home
        for file in (
            self.work / "vault/backup-v1.dpapi",
            self.work / engine.JOURNAL,
            self.work / "parked" / f.LAUNCH / "policy.json",
            h / ".codex/config.toml",
            h / f.RUNTIME / "policy.json",
            h / f.NEW / "rules/AGENTS.md",
            h / ".orca-agent-bridge/installed.json",
            h / ".orca-agent-bridge/operation.lock",
            h / ".orca-agent-bridge/operation.json",
            h / ".gemini/config/plugins/other/hooks.json",
            h / f.LAUNCH / "policy.json",
        ):
            with self.subTest(name=file.name):
                created = not file.parent.exists()
                if created:
                    file.parent.mkdir()
                original = file.read_bytes() if file.is_file() else None
                file.write_bytes(b"do not overwrite")
                before = self.snapshot()
                with self.assertRaises((ValueError, OSError)):
                    engine.restore(self.work, confirm=lambda ui: True)
                self.assertEqual(before, self.snapshot())
                self.assertEqual(file.read_bytes(), b"do not overwrite")
                if original is None:
                    file.unlink()
                else:
                    file.write_bytes(original)
                if created:
                    file.parent.rmdir()
        engine.restore(self.work, confirm=lambda ui: True)
        self.assertEqual(self.before, self.snapshot())

    def test_tampered_workspace_refused_before_move(self):
        def replace(step):
            if step == "prepared":
                (self.work / "ready" / f.NEW / "rules/AGENTS.md").write_bytes(b"unexpected")

        with self.assertRaises(ValueError):
            engine.install(self.work, self.ui, checkpoint=replace)
        self.assertEqual(self.before, self.snapshot())

    def test_preserve_only_disabled_status_hook(self):
        h = self.home
        side = h / f.PLUGINS / "another"
        f.put(
            side / "plugin.json",
            {"name": "another", "version": "1", "author": "fixture", "suggestedPrompts": []},
        )
        f.put(side / "hooks.json", {"test": {"SessionStart": [{"hooks": []}]}})
        f.put(side / "hooks/hooks.json", {"test": {"SessionStart": [{"hooks": []}]}})
        self.assertEqual(len(engine.neighbors(h, {"another": {"enabled": False}})), 1)
        for value in (True, 0, None):
            with self.assertRaises(ValueError):
                engine.neighbors(h, {"another": {"enabled": value}})
        (side / "hooks.json").write_bytes(b'{"x":{"PreToolUse":[]}}')
        with self.assertRaises(ValueError):
            engine.neighbors(h, {"another": {"enabled": False}})

    def test_no_apply_after_preview_drift(self):
        def interfere(step):
            if step == "preview":
                (self.home / ".codex/config.toml").write_bytes(b"# new external edit")

        with self.assertRaises(ValueError):
            engine.install(self.work, self.ui, checkpoint=interfere)
        self.assertFalse((self.home / f.RUNTIME).exists())
        self.assertEqual((self.home / ".codex/config.toml").read_bytes(), b"# new external edit")

    def test_confirm_on_reentry_before_withdrawal(self):
        self.old_transaction()
        with self.assertRaises(engine.Blocked):
            engine.restore(self.work, confirm=lambda ui: False)
        # Reproduce a power interruption just after readback but before rollback --apply.
        engine.record(self.work, engine.load(self.work), "reverting")
        with self.assertRaises(engine.Blocked):
            engine.restore(self.work)
        self.assertTrue((self.home / f.RUNTIME).is_dir())
        engine.restore(self.work, confirm=lambda ui: ui == self.ui)
        self.assertEqual(self.before, self.snapshot())

    def test_wrong_link(self):
        import _winapi

        link = self.home / f.LINK
        link.rmdir()
        _winapi.CreateJunction(str(self.home / ".agents/skills/keep-sibling"), str(link))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            engine.install(self.work, self.ui)
        self.assertEqual(before, self.snapshot())

    def test_concurrent_owner(self):
        with engine.exclusive(self.work):
            with self.assertRaises(engine.Blocked):
                engine.install(self.work, self.ui)
        self.assertEqual(self.before, self.snapshot())

    def test_hard_exit_after_install(self):
        code = """import sys, os,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import engine
w=Path(sys.argv[2])
def abort(name):
    if name=="installed": os._exit(73)
engine.install(w,json.loads((w/'host.json').read_bytes()),checkpoint=abort)
"""
        child = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, Path(__file__).parent, self.work],
            timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(child.returncode, 73)
        self.assertTrue((self.home / f.RUNTIME).is_dir())
        engine.restore(self.work)
        self.assertEqual(self.before, self.snapshot())

    def test_reject_personal_rule_ambiguity(self):
        (self.home / f.OLD / "rules/AGENTS.md").write_text("Old --approved", encoding="utf8")
        before = self.snapshot()
        with self.assertRaisesRegex(engine.Blocked, "W3c"):
            engine.install(self.work, self.ui)
        self.assertEqual(before, self.snapshot())

    def test_reject_settings_reference_change(self):
        self.ui["command"] = "unexpected"
        with self.assertRaises(ValueError):
            engine.install(self.work, self.ui)
        self.assertEqual(self.before, self.snapshot())


if __name__ == "__main__":
    unittest.main(verbosity=2)
