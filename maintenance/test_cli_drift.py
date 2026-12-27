"""Exercise the real local installation engine only in disposable synthetic profiles."""

import copy
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate
import cli
import dynamic_config
import engine
import fixture
import health
import inventory
import lifecycle
import personal
import vault

FIRST = b"da512444-2222-4111-8000-000000000001"
SECOND = b"fa735888-aaaa-4242-beef-000000000002"
PIPE = (
    b"\n[mcp_servers.node_repl]\ncommand = 'inert-fixture.exe'\n[mcp_servers.node_repl.env]\n"
    rb"SKY_CUA_NATIVE_PIPE_DIRECTORY = '\\.\pipe\codex-computer-use-" + FIRST + b"'\n"
)


class ExactSettings(unittest.TestCase):
    def test_host_does_not_get_to_round_unrelated_numbers(self):
        sample = {"plugins": {}, "value": 0.1}
        raw = b'{"plugins":{"orca-agent-bridge":{"enabled":true}},"value":0.10000000000000001}'
        self.assertFalse(personal.registered(sample, raw))


class CliDrift(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="obd-"))).resolve()
        self.home = self.work / "profile"
        self.ui = fixture.seed(self.work)
        self.ui["capture"] = "fixed"
        self.config = self.home / dynamic_config.CONFIG
        self.raw = self.config.read_bytes() + PIPE
        self.rotated = self.raw.replace(FIRST, SECOND)
        self.assertNotEqual(self.raw, self.rotated)
        self.config.write_bytes(self.raw)
        self.before = inventory.capture(self.home, self.ui)
        engine.install(self.work, self.ui)
        self.doc = engine.load(self.work)
        self.assertEqual(self.doc["phase"], "handoff")
        self.assertTrue(self.doc["rotating"])
        self.assertEqual(self.doc["release"], lifecycle.RELEASE)
        self.assertEqual(self.doc["history"], [])

    def status(self):
        return engine.check_installation(self.work, self.home)["status"]

    def written_by_host(self):
        path = self.home / personal.CONFIG
        config = personal.strict(path.read_bytes())
        config["plugins"]["orca-agent-bridge"] = {"enabled": True}
        raw = json.dumps(config, sort_keys=True).encode("utf8") + b"\r\n"
        path.write_bytes(raw)
        return path, raw

    def test_host_registration_is_read_only_and_exactly_reversible(self):
        path, raw = self.written_by_host()
        self.config.write_bytes(self.rotated)
        self.assertEqual(self.status(), "ok")
        self.assertEqual(lifecycle.perform(self.work, "repair"), "healthy")
        self.assertEqual(lifecycle.perform(self.work, "update"), "current")
        self.assertEqual(engine.load(self.work), self.doc)
        self.assertEqual(path.read_bytes(), raw)
        log = self.home / engine.TARGETS["runtime"] / "logs/route-example.jsonl"
        log.parent.mkdir(exist_ok=True)
        log.write_bytes(b'{"mode":"observe"}\n')
        with patch.object(cli, "active", return_value=self.work):
            self.assertEqual(cli.status(self.home), 0)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(engine.load(self.work), self.doc)
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assert_original_with_new_pipe()
        self.assertEqual((self.work / "ready" / personal.CONFIG).read_bytes(), raw)
        self.assertEqual(engine.load(self.work)["new"], self.doc["new"])
        engine.restore(self.work)

    def test_registration_cannot_hide_other_edits(self):
        path, raw = self.written_by_host()
        original = personal.strict(raw)
        bad = []
        for replacement in (False, 1, "true", None):
            config = copy.deepcopy(original)
            config["plugins"]["orca-agent-bridge"]["enabled"] = replacement
            bad.append(personal.encode(config))
        for scope, value in (
            ({"extra": True}, 42),
            ({}, 42.0),
            ({}, 43),
        ):
            config = copy.deepcopy(original)
            config["plugins"]["orca-agent-bridge"].update(scope)
            config["leaveAlone"] = value
            bad.append(personal.encode(config))
        bad.extend(
            [
                raw.replace(b'"enabled": true', b'"enabled": false, "enabled": true', 1),
                raw.replace(
                    b'"personal-workflow": {"enabled": true}', b'"personal-workflow": {"enabled": 1}'
                ),
                b'{"plugins":',
            ]
        )
        saved = engine.bundle(self.home)
        for i, altered in enumerate(bad):
            with self.subTest(case=i):
                self.assertNotEqual(altered, raw)
                path.write_bytes(altered)
                with self.assertRaises(ValueError):
                    self.status()
                with self.assertRaises(ValueError):
                    lifecycle.perform(self.work, ("repair", "update", "rollback", "uninstall")[i % 4])
                self.assertEqual(path.read_bytes(), altered)
                self.assertEqual(engine.load(self.work), self.doc)
                self.assertEqual(engine.bundle(self.home), saved)

    def test_recovery_pins_exact_registration_through_interruption(self):
        path, raw = self.written_by_host()
        move = engine.move

        def interrupt(source, dest, key, pin):
            move(source, dest, key, pin)
            if key == engine.LAUNCH and source == self.home:
                raise SystemExit(73)

        with patch.object(engine, "move", interrupt), self.assertRaises(SystemExit):
            lifecycle.perform(self.work, "rollback")
        self.assertEqual(engine.load(self.work)["phase"], "reverting")
        path.write_bytes(raw + b" ")
        with self.assertRaises(engine.Blocked):
            lifecycle.perform(self.work, "rollback")
        self.assertEqual(path.read_bytes(), raw + b" ")
        path.write_bytes(raw)
        self.assertEqual(lifecycle.perform(self.work, "rollback"), "restored")
        self.assertEqual((self.work / "ready" / personal.CONFIG).read_bytes(), raw)
        self.assertEqual(inventory.capture(self.home, self.ui), self.before)

    def assert_original_with_new_pipe(self):
        self.assertEqual(engine.load(self.work)["phase"], "restored")
        original = vault.open_backup(self.work / "vault", self.doc["pin"])
        self.assertEqual(original, self.before)
        expected = copy.deepcopy(original)
        expected["files"][dynamic_config.CONFIG] = self.rotated
        self.assertEqual(inventory.capture(self.home, self.ui), expected)

    def test_rotated_pipe_passes_status_and_rollback_but_other_edits_block(self):
        self.config.write_bytes(self.rotated)
        self.assertEqual(self.status(), "ok")
        self.assertEqual(lifecycle.perform(self.work, "repair"), "healthy")
        saved = engine.bundle(self.home)
        policy = tomllib.loads(self.raw.decode())["approval_policy"]
        changed_policy = b"on-request" if policy == "never" else b"never"
        changed = self.rotated.replace(policy.encode(), changed_policy, 1)
        self.assertNotEqual(tomllib.loads(changed.decode())["approval_policy"], policy)
        for altered, action in (
            (changed, "repair"),
            (self.rotated + b'OTHER = "changed"\n', "update"),
            (self.rotated.replace(PIPE.replace(FIRST, SECOND), b""), "rollback"),
            (self.rotated.replace(b"codex-computer-use-", b"other-pipe-"), "uninstall"),
        ):
            with self.subTest(action=action):
                self.config.write_bytes(altered)
                self.assertEqual(self.status(), "drift")
                with self.assertRaises(engine.Blocked):
                    lifecycle.perform(self.work, action)
                self.assertEqual(self.config.read_bytes(), altered)
                self.assertEqual(engine.load(self.work), self.doc)
                self.assertEqual(engine.bundle(self.home), saved)
        self.config.write_bytes(self.rotated)
        self.assertEqual(lifecycle.perform(self.work, "rollback"), "restored")
        self.assert_original_with_new_pipe()
        engine.restore(self.work)
        self.assert_original_with_new_pipe()

    def test_version_change_does_not_rebaseline_and_uninstall_archives_logs(self):
        tools = copy.deepcopy(self.doc["tools"])
        tools["codex"]["version"] = "9.8.7654"
        self.assertNotEqual(tools, self.doc["tools"])
        self.assertTrue(health.complete(tools))
        saved = engine.bundle(self.home)
        with patch.object(health, "snapshot", return_value=tools):
            self.assertEqual(self.status(), "warning")
            with self.assertRaises(engine.Blocked):
                lifecycle.perform(self.work, "repair")
            with self.assertRaises(engine.Blocked):
                lifecycle.perform(self.work, "update", expected_tools=self.doc["tools"])
        self.assertEqual(engine.load(self.work), self.doc)
        self.assertEqual(engine.bundle(self.home), saved)
        self.assertEqual(self.status(), "ok")
        self.config.write_bytes(self.rotated)
        runtime = engine.TARGETS["runtime"]
        rel = runtime + "/logs/synthetic.jsonl"
        payload = b'{"synthetic":true}\n'
        (self.home / rel).parent.mkdir(exist_ok=True)
        (self.home / rel).write_bytes(payload)
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assert_original_with_new_pipe()
        archives = list(self.work.glob("*/previous/" + rel))
        self.assertEqual(len(archives), 1)
        self.assertEqual(inventory.read_plain(archives[0]), payload)
        self.assertFalse((self.home / runtime).exists())


class UpgradeFromLegacy(unittest.TestCase):
    def test_registered_old_install_upgrade_failure_crash_rollback_and_direct_uninstall(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="old-cli-"))).resolve()
        ui = fixture.seed(root)
        ui["capture"] = "fixed"
        home = root / "profile"
        original = inventory.capture(home, ui)

        def legacy_stage(work):
            candidate._extract(work, candidate._read_archive(), candidate.SOURCE)

        with patch.object(candidate, "stage", legacy_stage), patch.object(lifecycle, "RELEASE", "1.0.0"):
            engine.install(root, ui)
        start = engine.load(root)
        self.assertEqual(start["source"], candidate.SOURCE)
        gate = home / engine.TARGETS["runtime"] / "profile_gate.py"
        old = gate.read_bytes()
        self.assertEqual(old, candidate._read_archive()[candidate.GATE])
        path = home / personal.CONFIG
        host = personal.strict(path.read_bytes())
        host["plugins"]["orca-agent-bridge"] = {"enabled": True}
        raw = json.dumps(host, sort_keys=True).encode()
        path.write_bytes(raw)

        def assert_previous():
            self.assertEqual(engine.load(root), start)
            self.assertEqual(engine.check_installation(root, home)["status"], "ok")
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(gate.read_bytes(), old)
            self.assertEqual(candidate.verify(root), candidate.SOURCE)

        def fail(step):
            if step == "published-2":
                raise OSError("synthetic failure")

        def crash(step):
            if step == "parked-3":
                raise SystemExit(73)

        assert_previous()
        with self.assertRaises(engine.Returned):
            lifecycle.perform(root, "update", checkpoint=fail)
        assert_previous()
        with self.assertRaises(SystemExit):
            lifecycle.perform(root, "update", checkpoint=crash)
        self.assertEqual(engine.load(root)["phase"], "switching")
        self.assertEqual(lifecycle.perform(root, "rollback"), "recovered")
        assert_previous()
        for back in (True, False):
            self.assertEqual(lifecycle.perform(root, "update"), "update")
            self.assertEqual(engine.load(root)["release"], lifecycle.RELEASE)
            self.assertEqual(vault.sha(gate.read_bytes()), candidate.BOOT_SHA)
            self.assertNotEqual(gate.read_bytes(), old)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(personal.strict(gate.with_name("policy.json").read_bytes()), {"mode": "observe"})
            self.assertEqual(engine.check_installation(root, home)["status"], "ok")
            if back:
                self.assertEqual(lifecycle.perform(root, "rollback"), "rollback")
                assert_previous()
        self.assertEqual(lifecycle.perform(root, "uninstall"), "restored")
        self.assertEqual(inventory.capture(home, ui), original)
        self.assertEqual((root / "ready" / personal.CONFIG).read_bytes(), raw)
        self.assertEqual(candidate.verify(root), candidate.SOURCE)


if __name__ == "__main__":
    unittest.main()
