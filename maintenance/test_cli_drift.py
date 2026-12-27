"""Exercise the real local installation engine only in disposable synthetic profiles."""

import _winapi
import copy
import json
import os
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


class BuildScratch(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="ob-build-"))).resolve()

    def test_interruption_cleans_only_the_new_child_and_allows_retry(self):
        marker = self.work / "keep"
        marker.write_bytes(b"original")
        with self.assertRaises(InterruptedError):
            with lifecycle._build_root(self.work) as (root, _, _):
                self.assertEqual(root.parent, self.work)
                (root / "partial").touch()
                raise InterruptedError
        self.assertFalse(engine.exists(root))
        self.assertEqual(marker.read_bytes(), b"original")
        with lifecycle._build_root(self.work) as (retry, profile, identity):
            self.assertEqual(list(retry.iterdir()), [profile])
            self.assertEqual(list(profile.iterdir()), [])
            self.assertEqual(inventory.ident(profile), identity)

    def test_replaced_scratch_is_preserved(self):
        saved = self.work / "original"
        with self.assertRaisesRegex(ValueError, "暂存目录"):
            with lifecycle._build_root(self.work) as (root, _, _):
                root.rename(saved)
                root.mkdir()
                (root / "keep").touch()
        self.assertTrue((root / "keep").is_file())
        self.assertTrue(saved.is_dir())

    def test_junction_never_becomes_a_build_or_cleanup_target(self):
        outside = self.work / "other"
        outside.mkdir()
        marker = outside / "keep"
        marker.write_bytes(b"original")
        with self.assertRaises(ValueError):
            with lifecycle._build_root(self.work) as (root, _, _):
                _winapi.CreateJunction(str(outside), str(root / "unexpected"))
        self.assertTrue((root / "unexpected").is_junction())
        self.assertEqual(marker.read_bytes(), b"original")

    def test_existing_junction_is_not_followed_or_deleted(self):
        outside = self.work / "other"
        outside.mkdir()
        root = self.work / "b"
        _winapi.CreateJunction(str(outside), str(root))
        with self.assertRaisesRegex(ValueError, "暂存目录"):
            with lifecycle._build_root(self.work):
                self.fail("adopted an existing directory")
        self.assertTrue(root.is_junction())
        self.assertEqual(list(outside.iterdir()), [])

    def test_compact_home_is_exclusive_to_the_identified_build(self):
        root = self.work / "b"
        profile = root / "p"
        profile.mkdir(parents=True)
        identity = inventory.ident(profile)
        candidate.stage(root)
        with self.assertRaises(ValueError):
            candidate.manage(root, profile, "install", False)
        with self.assertRaises(ValueError):
            candidate.manage(root, profile, "rollback", False, build_id=identity)
        with patch.dict(os.environ, {"USERPROFILE": str(profile)}):
            self.assertEqual(Path.home(), profile)
            with self.assertRaises(ValueError):
                candidate.manage(root, profile, "install", False, build_id=identity)
        profile.rename(root / "saved")
        profile.mkdir()
        with self.assertRaises(ValueError):
            candidate.manage(root, profile, "install", False, build_id=identity)
        self.assertEqual(list(profile.iterdir()), [])

    def test_replaced_build_profile_is_not_cleaned_up(self):
        def interrupt(root):
            profile = root / "p"
            profile.rename(root / "original")
            profile.mkdir()
            (profile / "keep").touch()
            raise InterruptedError

        with patch.object(candidate, "stage", side_effect=interrupt):
            with self.assertRaisesRegex(ValueError, "暂存目录"):
                lifecycle._build(self.work, self.work / "unused", {})
        self.assertTrue((self.work / "b/p/keep").is_file())
        self.assertTrue((self.work / "b/original").is_dir())


class DirectoryRetry(unittest.TestCase):
    def test_retry_rejects_a_replacement_even_with_identical_bytes(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, parked = work / "profile", work / "parked"
        source = home / engine.STATE
        source.mkdir(parents=True)
        parked.mkdir()
        (source / "file").write_bytes(b"original")
        pin = engine.signature(home, engine.STATE)
        rename = Path.rename
        saved = work / "saved"

        def replace(path, target):
            if path == source and not saved.exists():
                try:
                    with (source / "file").open("rb"):
                        return rename(path, target)
                except PermissionError:
                    rename(source, saved)
                    source.mkdir()
                    (source / "file").write_bytes(b"original")
                    raise
            return rename(path, target)

        with patch.object(Path, "rename", replace), self.assertRaises(engine.Blocked):
            engine.move(home, parked, engine.STATE, pin, transaction=(work, home))
        self.assertTrue(saved.is_dir())
        self.assertEqual(engine.signature(home, engine.STATE), pin)
        self.assertFalse((parked / engine.STATE).exists())


class DeepUpgrade(unittest.TestCase):
    def prepare(self, depth=136):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="ob-depth-"))).resolve()
        count = depth - len(str(base).encode("utf-16-le")) // 2 - 1
        self.assertGreaterEqual(count, 6, f"Use a shorter TEMP for the {depth}-character fixture")
        root = self.work = base / ("深 " + "x" * (count - 2))
        root.mkdir()
        ui = self.ui = fixture.seed(root)
        ui["capture"] = "fixed"
        self.home = root / "profile"
        self.original = inventory.capture(self.home, ui)

        def legacy_stage(work):
            candidate._extract(work, candidate._read_archive(), candidate.SOURCE)

        with patch.object(candidate, "stage", legacy_stage), patch.object(lifecycle, "RELEASE", "1.0.0"):
            engine.install(root, ui)
        self.initial = engine.load(root)
        self.assertEqual(self.initial["release"], "1.0.0")
        self.assertEqual(self.initial["source"], candidate.SOURCE)
        self.before = lifecycle._pins(self.home)

    def assert_intact(self):
        self.assertEqual(engine.load(self.work), self.initial)
        self.assertEqual(candidate.verify(self.work), candidate.SOURCE)
        self.assertEqual(lifecycle._pins(self.home), self.before)
        self.assertEqual(engine.check_installation(self.work, self.home)["status"], "ok")
        backup = vault.open_backup(self.work / "vault", self.initial["pin"])
        self.assertEqual(vault.fingerprint(backup), vault.fingerprint(self.original))

    def check_and_restore(self):
        self.assertEqual(engine.load(self.work)["release"], lifecycle.RELEASE)
        self.assertEqual(engine.check_installation(self.work, self.home)["status"], "ok")
        policy = self.home / engine.TARGETS["runtime"] / "policy.json"
        self.assertEqual(json.loads(policy.read_bytes()), {"mode": "observe"})
        self.assertFalse(engine.exists(self.work / "b"))
        self.assertEqual(lifecycle.perform(self.work, "rollback"), "rollback")
        self.assert_intact()
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assertEqual(inventory.capture(self.home, self.ui), self.original)

    def test_deep_update_rollback_and_restore(self):
        self.prepare()
        self.assertEqual(lifecycle.perform(self.work, "update"), "update")
        self.check_and_restore()

    def test_busy_state_during_switch_rechecks_and_completes(self):
        self.prepare(144)
        state = self.home / engine.STATE
        rename = Path.rename
        denied = []

        def briefly_busy(path, target):
            if path == state and target.parent.name == "previous" and not denied:
                with (state / "installed.json").open("rb"):
                    try:
                        return rename(path, target)
                    except PermissionError as error:
                        denied.append(error.winerror)
                        raise
            return rename(path, target)

        with patch.object(Path, "rename", briefly_busy):
            self.assertEqual(lifecycle.perform(self.work, "update"), "update")
        self.assertEqual(denied, [5])
        self.check_and_restore()

    def test_busy_archive_during_uninstall_rechecks_and_completes(self):
        self.prepare(144)
        state = self.home / engine.STATE
        rename = Path.rename
        denied = []

        def briefly_busy(path, target):
            if path == state and target == self.work / "settled" and not denied:
                child = next(p for p in (state / "archive").rglob("*") if p.is_file())
                with child.open("rb"):
                    try:
                        return rename(path, target)
                    except PermissionError as error:
                        denied.append(error.winerror)
                        raise
            return rename(path, target)

        with patch.object(Path, "rename", briefly_busy):
            self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assertEqual(denied, [5])
        self.assertEqual(inventory.capture(self.home, self.ui), self.original)

    def test_persistent_busy_state_undoes_switch_and_allows_later_retry(self):
        self.prepare(144)
        state = self.home / engine.STATE
        with (state / "installed.json").open("rb"):
            with self.assertRaises(engine.Returned) as failure:
                lifecycle.perform(self.work, "update")
        self.assertIsInstance(failure.exception.__cause__, PermissionError)
        self.assertEqual(failure.exception.__cause__.winerror, 5)
        self.assert_intact()
        self.assertEqual(lifecycle.perform(self.work, "update"), "update")
        self.check_and_restore()

    def test_busy_archive_rejects_drift_then_resumes_uninstall(self):
        self.prepare(144)
        state = self.home / engine.STATE
        settled = self.work / "settled"
        rename = Path.rename
        marker = state / "archive" / "keep"

        def change_during_denial(path, target):
            if path == state and target == settled and not marker.exists():
                child = next(p for p in (state / "archive").rglob("*") if p.is_file())
                with child.open("rb"):
                    try:
                        return rename(path, target)
                    except PermissionError:
                        marker.touch()
                        raise
            return rename(path, target)

        with patch.object(Path, "rename", change_during_denial), self.assertRaises(engine.Blocked):
            lifecycle.perform(self.work, "uninstall")
        self.assertEqual(engine.load(self.work)["phase"], "reverting")
        self.assertFalse(settled.exists())
        self.assertTrue(marker.is_file())
        marker.unlink()
        self.assertEqual(lifecycle.perform(self.work, "uninstall"), "restored")
        self.assertEqual(inventory.capture(self.home, self.ui), self.original)

    def test_144_unit_update_leaves_room_for_full_compiler_resource_name(self):
        from lease import run_writer

        self.prepare(144)

        def check_writer(cmd, **options):
            # Measure the actual installer target. The legacy compiler can choose a
            # full 32-hex resource name even on runs where a shorter name would work.
            home = Path(cmd[cmd.index("--home") + 1])
            stage = home / ".orca-agent-bridge" / ("stage-" + "a" * 32)
            resource = stage / "runtime" / ("CSC" + "a" * 32 + ".TMP")
            self.assertTrue(home.is_relative_to(self.work / "b"))
            self.assertLess(len(str(resource).encode("utf-16-le")) // 2, 260)
            self.assertTrue(options["require_lock"])
            return run_writer(cmd, **options)

        with patch("lease.run_writer", side_effect=check_writer) as writer:
            self.assertEqual(lifecycle.perform(self.work, "update"), "update")
        writer.assert_called_once()
        self.check_and_restore()

    def test_writer_failure_keeps_old_image_and_reports_the_stage(self):
        self.prepare()
        # Simulate a nonzero installer exit after a real preview. No switch can begin.
        with patch("lease.run_writer", return_value=1) as writer:
            with self.assertRaisesRegex(engine.Blocked, "暂存.*尚未切换.*status"):
                lifecycle.perform(self.work, "update")
        writer.assert_called_once()
        self.assertFalse(engine.exists(self.work / "b"))
        self.assert_intact()

    def test_preexisting_scratch_blocks_without_touching_it(self):
        self.prepare()
        scratch = self.work / "b"
        scratch.mkdir()
        marker = scratch / "keep"
        marker.write_bytes(b"other transaction")
        with self.assertRaisesRegex(ValueError, "暂存目录"):
            lifecycle.perform(self.work, "update")
        self.assertEqual(marker.read_bytes(), b"other transaction")
        self.assert_intact()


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
