"""Public upgrade and uninstall commands. Use only disposable homes and synthetic releases."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ProfileCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Bridge 维护 ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "profile"
        self.home.mkdir()
        self.state = self.home / ".orca-agent-bridge"
        self.receipt = self.state / "installed.json"
        self.worker = self.home / ".codex/skills/orca-worker/SKILL.md"
        self.plugin = self.home / ".gemini/config/plugins/orca-agent-bridge"
        self.config = self.state / "config.toml"
        self.command = self.home / "synthetic-orca-command.txt"
        self.command.write_bytes(b"custom command --keep")
        self.script = ROOT / "bridge.py"
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "ORCA_", "ANTIGRAVITY_"))
        }
        self.env.update(USERPROFILE=str(self.home), HOME=str(self.home))

    def cli(self, action, *args, code=0):
        cmd = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-X",
            "utf8",
            self.script,
            action,
            "--home",
            self.home,
            *args,
        ]
        result = subprocess.run(cmd, cwd=self.home, env=self.env, timeout=15, capture_output=True)
        output = (result.stdout + result.stderr).decode("utf8")
        self.assertEqual(result.returncode, code, output)
        self.assertNotIn("Traceback", output)
        return output

    def snapshot(self):
        return {
            p.relative_to(self.home): p.read_bytes() if p.is_file() else None for p in self.home.rglob("*")
        }

    def release(self, version, marker="new"):
        tree = self.home.parent / ("release-" + marker)
        tree.mkdir()
        for folder in (".antigravity-plugin", "assets", "hooks", "skills", "scripts", "runtime"):
            shutil.copytree(ROOT / folder, tree / folder, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("bridge.py", "hooks.json"):
            shutil.copy2(ROOT / name, tree / name)
        manifest = tree / ".antigravity-plugin/plugin.json"
        doc = json.loads(manifest.read_bytes())
        doc["version"] = version
        manifest.write_text(json.dumps(doc), "utf8")
        (tree / "skills/orca-worker/SKILL.md").write_text(marker, "utf8")
        self.script = tree / "bridge.py"

    def fault_command(self, action, fault):
        script = f"""
import errno, os, runpy, shutil, sys
from pathlib import Path
sys.argv.pop(0)
home = Path.cwd()
state = home / ".orca-agent-bridge"
{fault}
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        return [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-X",
            "utf8",
            "-c",
            script,
            self.script,
            action,
            "--home",
            self.home,
            "--apply",
        ]

    def fault(self, action, fault, code=1):
        result = subprocess.run(
            self.fault_command(action, fault), cwd=self.home, env=self.env, timeout=15, capture_output=True
        )
        output = (result.stdout + result.stderr).decode("utf8")
        self.assertEqual(result.returncode, code, output)
        self.assertNotIn("Traceback", output)
        return output

    def interrupt(self, action, phase):
        script = f"""
phase = {phase!r}
rename = Path.rename
def inject(src, dst):
    if src.name == "review" and (phase == "double" or (phase == "error" and src.parent.name.startswith("stage-"))):
        raise PermissionError("simulated busy destination")
    result = rename(src, dst)
    if (phase == "out" and dst.name == "plugin") or (phase == "in" and src.name == "plugin"):
        os._exit(73)
    return result
Path.rename = inject
"""
        output = self.fault(action, script, 1 if phase in ("error", "double") else 73)
        if phase == "error":
            self.assertIn("simulated busy destination", output)


class Lifecycle(ProfileCase):
    def test_uninstall(self):
        self.cli("install", "--apply")
        self.config.write_bytes(b"schema_version=1")
        before = self.snapshot()
        preview = self.cli("uninstall")
        for word in ("Preview", "archive", "Orca", "config.toml"):
            self.assertIn(word, preview)
        self.assertEqual(before, self.snapshot())
        self.cli("uninstall", "--apply")
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.worker.exists())
        (archived,) = (self.state / "archive").iterdir()
        self.assertEqual(
            (archived / "installed.json").read_bytes(), before[self.receipt.relative_to(self.home)]
        )
        self.assertEqual(self.config.read_bytes(), b"schema_version=1")
        self.assertEqual(self.command.read_bytes(), b"custom command --keep")
        self.cli("uninstall", "--apply", code=1)

    def test_uninstall_preserves_unknown_content(self):
        self.cli("uninstall", code=1)
        self.cli("install", "--skills", "--apply")
        personal = self.worker.with_name("custom.md")
        personal.write_bytes(b"mine")
        before = self.snapshot()
        self.cli("uninstall", "--apply", code=1)
        self.cli("uninstall", "--with-runtime", code=2)
        self.assertEqual(before, self.snapshot())

    def test_upgrade(self):
        self.cli("install", "--apply")
        before = self.receipt.read_bytes()
        self.config.write_bytes(b"schema_version=1")
        self.release("0.2.0")
        original = self.snapshot()
        preview = self.cli("upgrade")
        for word in ("0.1.0", "0.2.0", "archive", "backup", "plugin", "Preview"):
            self.assertIn(word, preview)
        self.assertEqual(original, self.snapshot())
        self.cli("upgrade", "--apply")
        self.assertEqual(self.worker.read_text("utf8"), "new")
        current = json.loads(self.receipt.read_bytes())
        self.assertEqual(current["version"], "0.2.0")
        self.assertEqual(json.loads(self.cli("doctor", "--json"))["installation"], "managed")
        (archive,) = (self.state / "archive").iterdir()
        self.assertEqual((archive / "installed.json").read_bytes(), before)
        self.assertEqual(
            (archive / "worker/SKILL.md").read_bytes(), original[self.worker.relative_to(self.home)]
        )
        self.assertEqual(
            (self.state / "backup" / archive.name / "installed.json").read_bytes(), self.receipt.read_bytes()
        )
        self.assertEqual(self.config.read_bytes(), b"schema_version=1")
        self.assertEqual(self.command.read_bytes(), b"custom command --keep")
        upgraded = self.snapshot()
        self.cli("upgrade", "--apply")
        self.assertEqual(upgraded, self.snapshot())

    def test_upgrade_same_version_preserves_skills_layer(self):
        self.cli("install", "--skills", "--apply")
        self.release("0.1.0")
        self.cli("upgrade", "--apply")
        self.assertEqual(self.worker.read_text("utf8"), "new")
        self.assertFalse(self.plugin.exists())
        self.assertEqual(json.loads(self.receipt.read_bytes())["layer"], "skills")

    def test_upgrade_rejects_wrong_target(self):
        self.cli("upgrade", "--apply", code=1)
        self.cli("install", "--plugin", "--apply")
        original = self.snapshot()
        self.release("0.0.9")
        self.cli("upgrade", "--apply", code=1)
        self.assertEqual(original, self.snapshot())
        self.release("0.2.0", "other")
        self.cli("upgrade", "--skills", code=2)
        self.cli("upgrade", "--with-runtime", code=2)
        hook = self.plugin.parent / "personal-guardrails/hooks.json"
        hook.parent.mkdir()
        hook.touch()
        blocked = self.snapshot()
        self.cli("upgrade", "--apply", code=1)
        self.assertEqual(blocked, self.snapshot())
        hook.unlink()
        (self.plugin / "hooks.json").write_bytes(b"modified")
        modified = self.snapshot()
        self.cli("upgrade", "--apply", code=1)
        self.assertEqual(modified, self.snapshot())

    def test_restore_version_chain_and_uninstall(self):
        self.cli("install", "--apply")
        first = self.receipt.read_bytes()
        original = self.worker.read_bytes()
        self.config.write_bytes(b"schema_version=1")
        self.release("0.2.0", "second")
        self.cli("upgrade", "--apply")
        second = self.receipt.read_bytes()
        self.release("0.3.0", "third")
        self.cli("upgrade", "--apply")
        self.config.write_bytes(b"schema_version=1\n# updated preference")
        before = self.snapshot()
        preview = self.cli("rollback")
        self.assertIn("Restore", preview)
        self.assertIn("0.2.0", preview)
        self.assertEqual(self.snapshot(), before)
        self.cli("rollback", "--apply")
        self.assertEqual(self.worker.read_text("utf8"), "second")
        self.assertEqual(self.receipt.read_bytes(), second)
        self.cli("rollback", "--apply")
        self.assertEqual(self.worker.read_bytes(), original)
        self.assertEqual(self.receipt.read_bytes(), first)
        self.cli("uninstall", "--apply")
        self.assertFalse(self.worker.exists())
        self.assertEqual(self.config.read_bytes(), b"schema_version=1\n# updated preference")
        self.assertEqual(self.command.read_bytes(), b"custom command --keep")

    def test_uninstall_after_upgrade_does_not_restore(self):
        self.cli("install", "--plugin", "--apply")
        self.release("0.2.0")
        self.cli("upgrade", "--apply")
        self.cli("uninstall", "--apply")
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(len(list((self.state / "archive").glob("*/installed.json"))), 2)

    def test_restore_refuses_changed_archive(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.cli("upgrade", "--apply")
        (archive,) = (self.state / "archive").iterdir()
        for file in (archive / "installed.json", archive / "worker/SKILL.md"):
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            before = self.snapshot()
            self.cli("rollback", "--apply", code=1)
            self.assertEqual(self.snapshot(), before)
            file.write_bytes(original)
        archive.rename(self.home / "saved")
        self.cli("rollback", code=1)
        self.assertEqual(self.worker.read_text("utf8"), "new")

    def test_restore_invalid_history_link(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.cli("upgrade", "--apply")
        doc = json.loads(self.receipt.read_bytes())
        for link in (None, [], {"archive": "../elsewhere", "digest": "a" * 64}):
            doc["previous"] = link
            self.receipt.write_text(json.dumps(doc), "utf8")
            before = self.snapshot()
            self.cli("rollback", "--apply", code=1)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(json.loads(self.cli("doctor", "--json", code=1))["installation"], "damaged")

    def test_upgrade_mid_archive(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.interrupt("upgrade", "out")
        before = self.snapshot()
        plan = self.cli("recover")
        self.assertIn("Reverse archive plugin", plan)
        self.assertIn("Pending archive worker", plan)
        self.cli("upgrade", "--apply", code=1)
        self.cli("uninstall", "--apply", code=1)
        self.assertEqual(before, self.snapshot())
        self.plugin.mkdir()
        self.cli("recover", code=1)
        self.assertTrue(self.plugin.exists())

    def test_restore_mid_activation(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.cli("upgrade", "--apply")
        self.interrupt("rollback", "in")
        before = self.snapshot()
        plan = self.cli("recover")
        self.assertLess(plan.index("Reverse deploy plugin"), plan.index("Reverse archive installed.json"))
        self.assertEqual(before, self.snapshot())
        (self.plugin / "hooks.json").write_bytes(b"user edit")
        self.cli("recover", code=1)
        self.assertEqual((self.plugin / "hooks.json").read_bytes(), b"user edit")

    def test_replace_error_reverses_both_phases(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        for action in ("upgrade", "rollback"):
            current = self.receipt.read_bytes()
            worker = self.worker.read_bytes()
            self.interrupt(action, "error")
            self.assertEqual(self.receipt.read_bytes(), current)
            self.assertEqual(self.worker.read_bytes(), worker)
            self.assertFalse((self.state / "operation.json").exists())
            self.assertFalse((self.state / "operation.lock").exists())
            self.assertEqual(json.loads(self.cli("doctor", "--json"))["installation"], "managed")
            self.cli(action, "--apply")

    def test_second_io_failure_keeps_recovery_plan(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.interrupt("upgrade", "double")
        self.assertTrue((self.state / "operation.json").exists())
        self.assertIn("Reverse archive review", self.cli("recover"))
        self.cli("upgrade", "--apply", code=1)
        self.assertTrue((self.state / "operation.json").exists())

    def test_upgrade_preview_checks_source_files_before_changes(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        (self.script.parent / "skills/orca-worker/SKILL.md").unlink()
        before = self.snapshot()
        for options in ((), ("--apply",)):
            self.cli("upgrade", *options, code=1)
            self.assertEqual(before, self.snapshot())

    def test_rollback_preview_distinguishes_first_install(self):
        self.cli("install", "--apply")
        self.assertIn("Already up to date", self.cli("upgrade", "--apply"))
        self.assertIn("No previous release", self.cli("rollback"))
        self.assertTrue(self.worker.is_file())


class Recovery(ProfileCase):
    def assert_retries_blocked(self):
        before = self.snapshot()
        for action in ("uninstall", "rollback", "upgrade", "install"):
            with self.subTest(action=action):
                output = self.cli(action, "--apply", code=1)
                self.assertIn("recover --home", output)
                self.assertEqual(self.snapshot(), before)

    def test_prejournal_interruption(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.fault(
            "upgrade",
            """
copy = shutil.copyfile
def stop(src, dst, **kw):
    copy(src, dst, **kw)
    os._exit(74)
shutil.copyfile = stop
""",
            74,
        )
        self.assertFalse((self.state / "operation.json").exists())
        (stage,) = self.state.glob("stage-*")
        lock = self.state / "operation.lock"
        before = self.snapshot()
        report = self.cli("recover", code=1)
        self.assertEqual(self.snapshot(), before)
        self.assertIn(stage.name, report)
        self.assertIn(lock.name, report)
        self.assertIn("back up", report)
        self.assert_retries_blocked()
        # Missing lock is not proof that this staging area is safe to ignore.
        lock.unlink()
        self.assert_retries_blocked()

    def test_lock_after_commit(self):
        self.fault(
            "install",
            """
unlink = Path.unlink
def stop(path, *args, **kwargs):
    if path == state / "operation.lock":
        os._exit(75)
    return unlink(path, *args, **kwargs)
Path.unlink = stop
""",
            75,
        )
        self.assertTrue(self.receipt.is_file())
        self.assertFalse((self.state / "operation.json").exists())
        self.assertFalse(list(self.state.glob("stage-*")))
        self.assert_retries_blocked()
        before = self.snapshot()
        report = self.cli("recover", code=1)
        self.assertIn("operation.lock", report)
        self.assertIn("doctor --home", report)
        self.assertEqual(self.snapshot(), before)

    def test_orphan_stage_blocks_removal(self):
        self.cli("install", "--apply")
        orphan = self.state / "stage-orphan"
        orphan.mkdir()
        (orphan / "mine").write_bytes(b"local change")
        before = self.snapshot()
        self.cli("rollback", "--apply", code=1)
        self.assertEqual(before, self.snapshot())
        self.cli("uninstall", "--apply", code=1)
        self.assertEqual(before, self.snapshot())

    def test_concurrent_install(self):
        # Both processes finish preflight before opening the same lock. Hold the
        # winning claim until the other process has actually tried to acquire it.
        barrier = """
import time
opened = Path.open
def wait_for(path):
    end = time.monotonic() + 8
    while not path.exists():
        if time.monotonic() > end:
            raise TimeoutError("install barrier")
        time.sleep(0.01)
def compete(path, *args, **kwargs):
    if path != state / "operation.lock" or "x" not in args[0]:
        return opened(path, *args, **kwargs)
    Path("../ready-" + me).touch()
    wait_for(Path("../ready-" + other))
    try:
        stream = opened(path, *args, **kwargs)
    except FileExistsError:
        Path("../contended").touch()
        raise
    wait_for(Path("../contended"))
    return stream
Path.open = compete
"""

        def start(me, other):
            cmd = self.fault_command("install", f"me, other = '{me}', '{other}'\n" + barrier)
            return subprocess.Popen(
                cmd, cwd=self.home, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )

        with start("a", "b") as a, start("b", "a") as b:
            logs = [b"".join(proc.communicate(timeout=15)) for proc in (a, b)]
            codes = [a.returncode, b.returncode]
        self.assertEqual(sorted(codes), [0, 1], logs)
        self.assertTrue((self.home.parent / "contended").exists())
        self.assertNotIn(b"Traceback", b"".join(logs))
        (copy,) = (self.state / "backup").iterdir()
        self.assertEqual((copy / "installed.json").read_bytes(), self.receipt.read_bytes())
        self.assertFalse((self.state / "operation.lock").exists())
        self.assertFalse((self.state / "operation.json").exists())
        self.assertFalse(list(self.state.glob("stage-*")))
        self.assertEqual(json.loads(self.cli("doctor", "--json"))["installation"], "managed")
        self.assertIn(b"recover --home", logs[codes.index(1)])

    def test_replaced_lock(self):
        self.fault(
            "install",
            """
copy = shutil.copytree
def replace_lock(src, dst, *args, **kwargs):
    result = copy(src, dst, *args, **kwargs)
    if Path(src).name.startswith("stage-"):
        lock = state / "operation.lock"
        lock.rename(state / "displaced")
        lock.write_bytes(b"other owner")
    return result
shutil.copytree = replace_lock
""",
        )
        self.assertEqual((self.state / "operation.lock").read_bytes(), b"other owner")
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.plugin.exists())
        self.assert_retries_blocked()

    def test_edit_during_failed_install(self):
        output = self.fault(
            "install",
            """
rename = Path.rename
def inject(src, dst):
    if src.name == "review":
        (home / ".codex/skills/orca-worker/SKILL.md").write_bytes(b"my edit")
        raise PermissionError("busy review")
    return rename(src, dst)
Path.rename = inject
""",
        )
        self.assertTrue(self.worker.is_file())
        self.assertEqual(self.worker.read_bytes(), b"my edit")
        self.assertIn("recover --home", output)
        self.assertTrue((self.state / "operation.json").exists())
        self.assertIn("Changed component", self.cli("recover", code=1))
        self.assert_retries_blocked()

    def test_edit_during_uninstall(self):
        self.cli("install", "--apply")
        original = self.receipt.read_bytes()
        self.fault(
            "uninstall",
            """
rename = Path.rename
def inject(src, dst):
    result = rename(src, dst)
    if dst.name == "plugin":
        (home / ".codex/skills/orca-worker/SKILL.md").write_bytes(b"keep me")
    return result
Path.rename = inject
""",
        )
        self.assertEqual(self.worker.read_bytes(), b"keep me")
        self.assertTrue(self.plugin.is_dir())
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertFalse((self.state / "operation.json").exists())

    def test_collision_during_uninstall(self):
        self.cli("install", "--apply")
        old = (self.plugin / "hooks.json").read_bytes()
        result = self.fault(
            "uninstall",
            """
rename = Path.rename
def inject(src, dst):
    if dst.name == "worker":
        extra = home / ".gemini/config/plugins/orca-agent-bridge/hooks.json"
        extra.parent.mkdir()
        extra.write_bytes(b"user file")
        raise PermissionError("busy worker")
    return rename(src, dst)
Path.rename = inject
""",
        )
        self.assertEqual((self.plugin / "hooks.json").read_bytes(), b"user file")
        (saved,) = (self.state / "archive").glob("*/plugin/hooks.json")
        self.assertEqual(saved.read_bytes(), old)
        self.assertIn("recover --home", result)
        before = self.snapshot()
        self.assertIn("Recovery conflict", self.cli("recover", code=1))
        self.assertEqual(self.snapshot(), before)

    def test_disk_full_stage(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        before = self.receipt.read_bytes()
        result = self.fault(
            "upgrade",
            """
def full(src, dst, **kwargs):
    Path(dst).write_bytes(b"partial")
    raise OSError(errno.ENOSPC, "simulated disk full")
shutil.copyfile = full
""",
        )
        self.assertIn("simulated disk full", result)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(json.loads(self.cli("doctor", "--json"))["installation"], "managed")
        self.assertIn("doctor --home", result)
        self.cli("upgrade", "--apply")
        self.assertEqual(self.worker.read_bytes(), b"new")

    def test_disk_full_backup(self):
        self.state.mkdir()
        self.config.write_bytes(b"schema_version = 1")
        result = self.fault(
            "install",
            """
def full(src, dst, **kwargs):
    Path(dst).mkdir(parents=True)
    (Path(dst) / "installed.json").write_bytes(b"partial")
    raise OSError(errno.ENOSPC, "simulated backup failure")
shutil.copytree = full
""",
        )
        self.assertIn("simulated backup failure", result)
        self.assertNotIn("Verified backup", result)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.config.read_bytes(), b"schema_version = 1")
        self.assertEqual(json.loads(self.cli("doctor", "--json"))["installation"], "fresh")
        self.assertFalse(list((self.state / "backup").glob("*/installed.json")))
        self.assertTrue(list((self.state / "archive").glob("failed-*/installed.json")))
        (partial,) = (self.state / "archive").glob("partial-*/installed.json")
        self.assertEqual(partial.read_bytes(), b"partial")
        self.assertIn("doctor --home", result)
        self.cli("install", "--apply")
        self.assertTrue(self.receipt.exists())

    def test_journal_sync_failure(self):
        self.cli("install", "--apply")
        before = self.receipt.read_bytes()
        output = self.fault(
            "uninstall",
            """
def full(fd):
    raise OSError(errno.ENOSPC, "simulated journal sync failure")
os.fsync = full
""",
        )
        self.assertIn("simulated journal sync failure", output)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertTrue(self.worker.exists())
        self.assertTrue((self.state / "operation.json").is_file())
        self.assertIn("recover --home", output)
        preview = self.cli("recover")
        self.assertIn("Pending plugin", preview)
        self.assertNotIn("Reverse", preview)
        self.assert_retries_blocked()

    def test_journal_sync_truncated(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        before = self.receipt.read_bytes()
        original = self.worker.read_bytes()
        result = self.fault(
            "upgrade",
            """
sync = os.fsync
def truncate(fd):
    os.ftruncate(fd, 5)
    sync(fd)
os.fsync = truncate
""",
        )
        self.assertIn("recover --home", result)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(self.worker.read_bytes(), original)
        self.assertEqual((self.state / "operation.json").stat().st_size, 5)
        self.assertTrue(list(self.state.glob("stage-*/installed.json")))
        self.assert_retries_blocked()
        self.cli("recover", code=1)

    def test_journal_cleanup_failure(self):
        result = self.fault(
            "install",
            """
unlink = Path.unlink
def busy(path, *args, **kw):
    if path == state / "operation.json":
        raise PermissionError("simulated cleanup failure")
    return unlink(path, *args, **kw)
Path.unlink = busy
""",
        )
        self.assertIn("simulated cleanup failure", result)
        self.assertIn("recover --home", result)
        before = self.snapshot()
        self.assertIn("All moves complete", self.cli("recover"))
        self.assertEqual(before, self.snapshot())
        self.assert_retries_blocked()

    def test_damaged_receipt_guidance(self):
        self.cli("install", "--apply")
        for content in (b"{", b"[" * 1800 + b"]" * 1800, b"x" * 65537):
            with self.subTest(size=len(content)):
                self.receipt.write_bytes(content)
                before = self.snapshot()
                for action in ("uninstall", "rollback", "upgrade"):
                    output = self.cli(action, "--apply", code=1)
                    self.assertIn("installed.json", output)
                    self.assertIn("doctor --home", output)
                    self.assertIn("backup", output)
                self.assertEqual(json.loads(self.cli("doctor", "--json", code=1))["installation"], "damaged")
                self.assertEqual(self.snapshot(), before)

    def test_damaged_journal_guidance(self):
        self.interrupt("install", "in")
        journal = self.state / "operation.json"
        original = journal.read_bytes()
        for raw in (
            b'{"action":',
            b'{"action":"install",' + original[1:],
            b"[" * 1800 + b"]" * 1800,
            json.dumps(dict(json.loads(original), prior="a" * 64)).encode(),
        ):
            with self.subTest(size=len(raw)):
                journal.write_bytes(raw)
                before = self.snapshot()
                output = self.cli("recover", code=1)
                self.assertIn("operation.json", output)
                self.assertIn("back up", output)
                self.assertNotIn("Reverse ", output)
                self.assertEqual(self.snapshot(), before)
        self.assert_retries_blocked()

    def test_changed_backup_receipt(self):
        self.cli("install", "--apply")
        self.release("0.2.0")
        self.interrupt("upgrade", "out")
        token = json.loads((self.state / "operation.json").read_bytes())["token"]
        backup = self.state / "backup" / token / "installed.json"
        raw = backup.read_bytes()
        for damaged in (raw + b" ", b"{"):
            with self.subTest(size=len(damaged)):
                backup.write_bytes(damaged)
                before = self.snapshot()
                output = self.cli("recover", code=1)
                self.assertIn("backup", output)
                self.assertNotIn("Reverse ", output)
                self.assertEqual(self.snapshot(), before)
        backup.write_bytes(raw)
        self.assertIn("Reverse archive plugin", self.cli("recover"))

    def test_journal_replaced_before_cleanup(self):
        result = self.fault(
            "install",
            """
rename = Path.rename
def change(src, dst):
    result = rename(src, dst)
    if dst == state / "installed.json":
        (state / "operation.json").write_bytes(b"keep this change")
    return result
Path.rename = change
""",
        )
        self.assertIn("recover --home", result)
        self.assertEqual((self.state / "operation.json").read_bytes(), b"keep this change")
        self.assertTrue(self.receipt.exists())
        self.assert_retries_blocked()
        self.cli("recover", code=1)

    def test_receipt_changed_before_archive(self):
        self.cli("install", "--apply")
        self.fault(
            "uninstall",
            """
mkdir = Path.mkdir
def change(path, *args, **kwargs):
    result = mkdir(path, *args, **kwargs)
    if path.parent == state / "archive":
        (state / "installed.json").write_bytes(b"changed by another process")
    return result
Path.mkdir = change
""",
        )
        self.assertEqual(self.receipt.read_bytes(), b"changed by another process")
        self.assertTrue(self.plugin.exists())
        self.assertTrue(self.worker.exists())
        self.assertFalse((self.state / "operation.json").exists())

    def test_lock_lost_mid_install(self):
        result = self.fault(
            "install",
            """
rename = Path.rename
def change(src, dst):
    result = rename(src, dst)
    if src.name == "plugin":
        (state / "operation.lock").write_bytes(b"foreign owner")
    return result
Path.rename = change
""",
        )
        self.assertIn("recover --home", result)
        self.assertFalse(self.worker.exists())
        self.assertTrue(self.plugin.is_dir())
        self.assertEqual((self.state / "operation.lock").read_bytes(), b"foreign owner")
        self.assertIn("Reverse plugin", self.cli("recover"))
        self.assert_retries_blocked()
