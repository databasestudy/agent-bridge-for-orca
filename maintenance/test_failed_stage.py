"""Only disposable profiles with an invalid build input. No application starts."""

import _winapi
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate
import failed_stage
import inventory


class FailedStage(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="ob-fail-"))).resolve()
        self.home = self.work / "profile"
        self.state = self.home / ".orca-agent-bridge"
        self.held = self.work / "failed-stage"
        (self.home / ".codex").mkdir(parents=True)
        (self.home / ".codex/config.toml").write_text("invalid = [", encoding="utf8")
        candidate.stage(self.work)
        self.doc = {
            "phase": "installing",
            "work": list(inventory.ident(self.work)),
            "home": list(inventory.ident(self.home)),
            "source": candidate.verify(self.work),
        }
        self.saved = []

    def fail_build(self):
        candidate.manage(self.work, self.home, "install", False)
        with self.assertRaisesRegex(ValueError, "install .+1"):
            candidate.manage(self.work, self.home, "install", True)
        (archive,) = (self.state / "archive").iterdir()
        self.assertRegex(archive.name, "^failed-[0-9a-f]{32}$")
        self.assertTrue((archive / "plugin/hooks.json").is_file())
        self.assertFalse((self.state / "installed.json").exists())
        return archive

    def retain(self, persist=None, guard=lambda: None):
        failed_stage.retain(
            self.work,
            self.home,
            self.doc,
            persist or (lambda: self.saved.append(json.loads(json.dumps(self.doc)))),
            guard,
        )

    def test_real_invalid_build_retain_and_resume(self):
        self.fail_build()
        inputs = inventory.tree(self.state)
        original = inventory.ident(self.state)
        self.retain()
        self.assertFalse(self.state.exists())
        self.assertEqual(inventory.ident(self.held), original)
        self.assertEqual(inventory.tree(self.held), inputs)
        self.assertEqual(self.saved, [self.doc])
        self.doc = self.saved[0]
        self.doc["phase"] = "reverting"
        self.retain()
        self.assertEqual(inventory.tree(self.held), inputs)
        (self.held / "operation.lock").touch()
        with self.assertRaises(ValueError):
            self.retain()

    def test_empty_and_missing(self):
        self.retain()
        self.assertFalse(self.held.exists())
        self.assertFalse(self.saved)
        self.state.mkdir()
        self.retain()
        self.assertTrue(self.held.is_dir())
        self.assertFalse(self.state.exists())
        self.held.rmdir()
        with self.assertRaises(ValueError):
            self.retain()

    def test_dangerous_residue_blocks(self):
        archive = self.fail_build()
        original = inventory.tree(self.state)
        for path in (
            self.state / "operation.lock",
            self.state / "operation.json",
            self.state / "installed.json",
            self.state / "extra",
            archive / "extra",
            archive / "launcher-v2.exe",
            self.held,
            self.home / ".codex/orca-agent-bridge",
            self.work / "settled",
        ):
            with self.subTest(name=path.name):
                path.touch()
                with self.assertRaises(ValueError):
                    self.retain()
                self.assertTrue(path.exists())
                path.unlink()
                self.assertEqual(inventory.tree(self.state), original)
        extra = archive.with_name("failed-" + "0" * 32)
        extra.mkdir()
        with self.assertRaises(ValueError):
            self.retain()
        extra.rmdir()
        _winapi.CreateJunction(str(self.work / "source"), str(extra))
        with self.assertRaises(ValueError):
            self.retain()
        extra.rmdir()
        hard = archive / "copy"
        os.link(archive / "plugin/hooks.json", hard)
        with self.assertRaises(ValueError):
            self.retain()
        hard.unlink()
        (archive / "plugin/hooks.json").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.retain()
        self.assertTrue(archive.is_dir())
        self.assertFalse(self.saved)

    def test_name_alone_never_suffices(self):
        directory = self.state / "archive" / ("failed-" + "1" * 32)
        directory.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.retain()
        self.assertTrue(directory.exists())

    def test_replaced_source_cannot_claim_a_failed_install(self):
        self.fail_build()
        (self.work / "source" / candidate.GATE).write_bytes(candidate._read_archive()[candidate.GATE])
        self.assertEqual(candidate.verify(self.work), candidate.SOURCE)
        with self.assertRaises(ValueError):
            self.retain()
        self.assertTrue(self.state.exists())
        self.assertFalse(self.saved)

    def test_guard_and_interruption(self):
        self.fail_build()

        def interrupt():
            self.saved.append(json.loads(json.dumps(self.doc)))
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            self.retain(persist=interrupt)
        self.assertTrue(self.state.exists())
        self.doc = self.saved[0]

        def deny():
            raise PermissionError

        with self.assertRaises(PermissionError):
            self.retain(guard=deny)
        self.assertTrue(self.state.exists())
        self.retain()
        self.assertTrue(self.held.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
