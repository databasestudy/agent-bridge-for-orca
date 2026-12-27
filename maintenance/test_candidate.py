"""Disposable Windows profiles only. Never start Orca, Codex or a model."""

import _winapi
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate  # noqa: E402


class Candidate(unittest.TestCase):
    def test_public_snapshot_has_no_personal_history_or_private_archive(self):
        history = candidate._read_archive()["docs/history.md"].decode()
        self.assertIn("公开兼容说明", history)
        self.assertNotRegex(history, r"\d|%|个人|订阅|用户确认")
        self.assertNotEqual(
            hashlib.sha256(candidate.archive_bytes()).hexdigest(),
            "a74ad389a83f08a998107c29a26dab85d718489514660e7dc85b57bef091ed68",
        )
        self.assertNotRegex(Path(candidate.__file__).read_text("utf8"), r'COMMIT = "[0-9a-f]{40}"')

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="bridge-check-"))).resolve()
        self.source = self.work / "source"
        self.home = self.work / "profile"
        self.home.mkdir()

    def test_clean_checkout_rebuilds_without_previous_artifacts(self):
        root = Path(__file__).resolve().parents[1]
        mirror = self.work / "clean"
        shutil.copytree(root / "compat", mirror / "compat")
        with patch.object(candidate, "__file__", str(mirror / "maintenance/candidate.py")):
            self.assertEqual(candidate._digest(candidate._read_archive()), candidate.SOURCE)
            self.assertFalse((mirror / "dist").exists())
            snap = mirror / "compat/legacy-1.0.0/source/bridge.py.txt"
            snap.write_bytes(snap.read_bytes() + b"# changed")
            with self.assertRaises(ValueError):
                candidate._read_archive()

    def test_pinned_source(self):
        candidate.stage(self.work)
        files = sorted(p for p in self.source.rglob("*") if p.is_file())
        self.assertEqual(len(files), 97)
        self.assertTrue((self.source / "bridge.py").is_file())
        digest = hashlib.sha256()
        for name in sorted(p.relative_to(self.source).as_posix() for p in files):
            digest.update(name.encode() + b"\0" + hashlib.sha256((self.source / name).read_bytes()).digest())
        original = candidate._read_archive()
        changed = {name for name, data in original.items() if (self.source / name).read_bytes() != data}
        self.assertEqual(changed, {"runtime/profile_gate.py"})
        gate = (self.source / "runtime/profile_gate.py").read_bytes()
        old = (Path(__file__).resolve().parents[1] / "runtime/profile_gate.py").read_bytes()
        self.assertNotEqual(hashlib.sha256(gate).digest(), hashlib.sha256(old).digest())
        loader = Path(__file__).with_name("slot_loader.py").read_bytes()
        footer = b'if __name__ == "__main__":\n    run()\n'
        self.assertTrue(old.endswith(footer))
        self.assertEqual(gate, old.removesuffix(footer) + loader)
        self.assertEqual(candidate.gate_bytes(), old)
        self.assertEqual(hashlib.sha256(gate).hexdigest(), candidate.BOOT_SHA)
        self.assertEqual(digest.hexdigest(), candidate.BOOT)
        self.assertEqual(candidate.verify(self.work), candidate.BOOT)
        self.assertEqual(candidate.OLD_LABEL, "9f3a6b5+d8b64d85acb6")
        self.assertEqual(candidate.LABEL, "9f3a6b5+" + candidate.BOOT[:12])
        self.assertEqual(candidate.PUBLIC_SOURCES, (candidate.SOURCE, candidate.PATCHED, candidate.BOOT))
        self.assertEqual(len(set(candidate.SOURCES)), 6)
        self.assertEqual(
            candidate.RECOVERY_LABELS, ("9f3a6b5", "9f3a6b5+d8b64d85acb6", "9f3a6b5+c96f4ae31a60")
        )
        self.assertTrue(set(candidate.RECOVERY_SOURCES).isdisjoint(candidate.PUBLIC_SOURCES))
        for recovery in candidate.RECOVERY_SOURCES:
            with self.assertRaises(ValueError):
                candidate._stage_source(self.work, recovery)
        with self.assertRaises((OSError, ValueError)):
            candidate.stage(self.work)

    def test_validate_new_installation_with_unchanged_legacy_source(self):
        candidate.stage(self.work)
        (self.home / ".codex").mkdir()
        (self.home / ".codex/config.toml").write_bytes(b"# isolated\n")
        candidate.manage(self.work, self.home, "install", True)
        bid = candidate.validate(self.work, self.home)
        legacy = candidate._read_archive()["runtime/profile_gate.py"]
        active = self.home / ".codex/orca-agent-bridge/profile_gate.py"
        self.assertNotEqual(active.read_bytes(), legacy)
        for data, pin in ((legacy, candidate.SOURCE), (candidate.gate_bytes(), candidate.PATCHED)):
            (self.source / "runtime/profile_gate.py").write_bytes(data)
            self.assertEqual(candidate.verify(self.work), pin)
            before = set(self.work.iterdir())
            self.assertEqual(candidate.validate(self.work, self.home), bid)
            self.assertEqual(set(self.work.iterdir()), before)
            self.assertEqual(candidate.verify(self.work), pin)
        candidate.manage(self.work, self.home, "rollback", True)
        self.assertFalse(active.exists())

    def test_validate_old_installations_from_boot_source(self):
        (self.home / ".codex").mkdir()
        (self.home / ".codex/config.toml").write_bytes(b"# isolated\n")
        candidate.stage(self.work)
        gate = self.source / candidate.GATE
        boot = gate.read_bytes()
        original = candidate._read_archive()[candidate.GATE]
        for data, pin in ((original, candidate.SOURCE), (candidate.gate_bytes(), candidate.PATCHED)):
            with self.subTest(pin=pin):
                gate.write_bytes(data)
                self.assertEqual(candidate.verify(self.work), pin)
                candidate.manage(self.work, self.home, "install", True)
                bid = candidate.validate(self.work, self.home)
                gate.write_bytes(boot)
                self.assertEqual(candidate.validate(self.work, self.home), bid)
                self.assertEqual(candidate.verify(self.work), candidate.BOOT)
                candidate.manage(self.work, self.home, "rollback", True)
                (self.home / ".orca-agent-bridge").rename(self.work / pin[:12])

    def test_legacy_sources_restore_without_bootstrap(self):
        (self.home / ".codex").mkdir()
        (self.home / ".codex/config.toml").write_bytes(b"# isolated\n")
        with patch.object(candidate, "boot_bytes", side_effect=AssertionError("requires new loader")):
            candidate._stage_source(self.work, candidate.SOURCE)
            gate = self.source / candidate.GATE
            original = gate.read_bytes()
            for source, other, pin in (
                (original, candidate.gate_bytes(), candidate.PATCHED),
                (candidate.gate_bytes(), original, candidate.SOURCE),
            ):
                with self.subTest(pin=pin):
                    self.assertEqual(gate.read_bytes(), source)
                    candidate.manage(self.work, self.home, "install", True)
                    bid = candidate.validate(self.work, self.home)
                    gate.write_bytes(other)
                    self.assertEqual(candidate.validate(self.work, self.home), bid)
                    self.assertEqual(candidate.verify(self.work), pin)
                    candidate.manage(self.work, self.home, "rollback", True)
                    (self.home / ".orca-agent-bridge").rename(self.work / pin[:12])

    def test_source_drift(self):
        candidate.stage(self.work)
        extra = self.source / "foreign"
        extra.mkdir()
        with self.assertRaises(ValueError):
            candidate.verify(self.work)
        extra.rmdir()
        _winapi.CreateJunction(str(self.home), str(extra))
        with self.assertRaises(ValueError):
            candidate.verify(self.work)
        extra.rmdir()
        entry = self.source / "bridge.py"
        entry.rename(self.work / "bridge.py")
        with self.assertRaises(ValueError):
            candidate.verify(self.work)
        entry.write_bytes(b"raise SystemExit(0)")
        with self.assertRaises(ValueError):
            candidate.manage(self.work, self.home, "install", False)

    def test_online_payload_does_not_replace_the_pinned_fallback(self):
        gate = candidate.gate_bytes()
        self.assertEqual(candidate.route_bytes(), gate)
        package = self.work / "portable"
        package.mkdir()
        (package / candidate.ARCHIVE).touch()
        (package / "profile_gate.py").write_bytes(gate)
        update = b"# separate reviewed gate\n"
        payload = package / "online_gate.py"
        with (
            patch.object(candidate, "__file__", str(package / "candidate.py")),
            patch.object(candidate, "ROUTE_SHA", hashlib.sha256(update).hexdigest()),
        ):
            with self.assertRaises(OSError):
                candidate.route_bytes()
            payload.write_bytes(gate)
            with self.assertRaises(ValueError):
                candidate.route_bytes()
            payload.write_bytes(update)
            self.assertEqual(candidate.route_bytes(), update)
            self.assertEqual(candidate.gate_bytes(), gate)

    def test_scope(self):
        candidate.stage(self.work)
        alternate = self.work / "other"
        alternate.mkdir()
        for outside in (alternate, self.work / "other/../profile"):
            with self.assertRaises(ValueError):
                candidate.manage(self.work, outside, "install", False)
        for unsupported in ("recover", "upgrade", "uninstall", "install --apply"):
            with self.assertRaises(ValueError):
                candidate.manage(self.work, self.home, unsupported, False)
        self.home.rmdir()
        _winapi.CreateJunction(str(alternate), str(self.home))
        with self.assertRaises(ValueError):
            candidate.manage(self.work, self.home, "install", False)
        self.assertEqual(list(alternate.iterdir()), [])

    def test_synthetic_account_requires_authorization(self):
        candidate.stage(self.work)
        account = self.work / "synthetic-account"
        account.mkdir()
        auth = types.ModuleType("authorization")

        def deny(work, home):
            self.assertEqual((work, home), (self.work, account))
            raise PermissionError("synthetic-denial")

        auth.check_live = deny
        with (
            patch.dict(os.environ, {"USERPROFILE": str(account)}),
            patch.dict(sys.modules, {"authorization": auth}),
        ):
            self.assertEqual(Path.home(), account)
            for operation, args in (
                (candidate.manage, ("install", True)),
                (candidate.manage, ("rollback", True)),
                (candidate.validate, ()),
                (candidate.doctors, (True,)),
            ):
                with self.assertRaisesRegex((ValueError, PermissionError), "synthetic-denial"):
                    operation(self.work, account, *args)
        self.assertEqual(list(account.iterdir()), [])

    def test_local_zip_cannot_be_substituted(self):
        package = self.work / "standalone"
        package.mkdir()
        shutil.copyfile(Path(candidate.__file__), package / "candidate.py")
        (package / "orca-agent-bridge-source.zip").write_bytes(b"untrusted")
        code = (
            "import sys,pathlib;sys.path.insert(0,sys.argv[1]);import candidate;"
            "candidate.stage(pathlib.Path(sys.argv[2]))"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, package, self.work],
            capture_output=True,
            timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ZIP 摘要不匹配", result.stderr.decode())
        self.assertFalse(self.source.exists())

    def test_doctors_restore_and_policy(self):
        candidate.stage(self.work)
        h = self.home
        old = h / ".codex/worker-launcher"
        skill = h / ".agents/skills/orca-codex-orchestrator"
        personal = h / ".gemini/config/plugins/personal-guardrails"
        for path in (old, skill, personal):
            path.mkdir(parents=True)
        (personal / "hooks.json").write_bytes(b"{}")
        (old / "launcher-v2.exe").write_bytes(b"fixture")
        (old / "policy.json").write_bytes(b'{"mode":"enabled"}')
        (h / ".codex/config.toml").write_bytes(b"# fixture\n")
        candidate.doctors(self.work, h, True)
        for path in (old, skill, personal):
            path.rename(self.work / path.name)
        candidate.doctors(self.work, h, False)
        state = h / ".orca-agent-bridge"
        candidate.manage(self.work, h, "install", False)
        self.assertFalse(state.exists())
        candidate.manage(self.work, h, "install", True)
        candidate.doctors(self.work, h, False)
        backup = candidate.validate(self.work, h)
        self.assertRegex(backup, "^[a-f0-9]{32}$")
        self.assertTrue((state / "backup" / backup / "installed.json").is_file())
        runtime = h / ".codex/orca-agent-bridge"
        policy = runtime / "policy.json"
        raw = policy.read_bytes()
        self.assertEqual(json.loads(raw), {"mode": "observe"})
        policy.write_bytes(b'{"mode":"enabled"}')
        with self.assertRaises(ValueError):
            candidate.validate(self.work, h)
        policy.write_bytes(raw)
        (self.work / "worker-launcher").rename(old)
        candidate.manage(self.work, h, "rollback", False)
        self.assertTrue((state / "installed.json").is_file())
        candidate.manage(self.work, h, "rollback", True)
        self.assertFalse(runtime.exists())
        self.assertFalse((state / "installed.json").exists())
        self.assertTrue((old / "launcher-v2.exe").is_file())
        self.assertEqual((h / ".codex/config.toml").read_bytes(), b"# fixture\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
