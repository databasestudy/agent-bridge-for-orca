"""Run the source builder only on throwaway profiles. No Git or account required."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = "scripts/source-files.txt"
SCRIPT = "scripts/source_archive.py"
ZIP = "orca-agent-bridge-source.zip"
PREFIX = "orca-agent-bridge/"


class SourceArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bridge-source-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.src = self.base / "source with spaces"
        self.dest = self.base / "output"
        self.files = (ROOT / LIST).read_text("utf8").splitlines()
        for name in self.files:
            path = (ROOT / name).resolve()
            self.assertTrue(path.is_relative_to(ROOT))
            copy = self.src / name
            copy.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, copy)

    def invoke(self, *, build=True, reason=None, dest=None):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                self.src / SCRIPT,
                "build" if build else "verify",
                dest or self.dest,
            ],
            cwd=self.base,
            capture_output=True,
            timeout=12,
        )
        self.assertEqual(result.stderr, b"")
        self.assertNotIn(str(self.base).encode(), result.stdout)
        self.assertNotIn(b"private-fixture", result.stdout)
        self.assertEqual(result.returncode, int(reason is not None), result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report.get("reason"), reason)
        return report

    def test_uses_only_reviewed_files_and_keeps_license(self):
        for name in (
            ".local/run.json",
            "TODO.md",
            "HANDOVER.md",
            "docs/candidate-0.2.md",
            ".env",
            "auth.json",
            "logs/test.log",
            "backups/old.py",
            "skills/new/SKILL.md",
            "runtime/binding.json",
            "scripts/unreviewed.py",
            "benchmarks/user-run.json",
            "benchmarks/preflight.meter.json",
            ".local/hooks.json",
            "sample.exe",
            "tests/private-fixture.py",
        ):
            extra = self.src / name
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_bytes(b"private-fixture")
        report = self.invoke()
        self.assertEqual(report["files"], len(self.files))
        self.assertEqual(report["status"], "built")
        with zipfile.ZipFile(self.dest / ZIP) as archive:
            self.assertEqual(archive.namelist(), [PREFIX + name for name in sorted(self.files)])
            self.assertIsNone(archive.testzip())
            for name in (
                "LICENSE",
                "bridge.py",
                "hooks.json",
                ".antigravity-plugin/plugin.json",
                "assets/logo.svg",
                "scripts/build.py",
                "skills/orca-worker/SKILL.md",
                "skills/orca-review/SKILL.md",
                "skills/orca-codex-orchestrator/SKILL.md",
                SCRIPT,
                LIST,
                "docs/quickstart.en.md",
                "benchmarks/billing_signals.py",
                "benchmarks/preflight_hooks.py",
                "benchmarks/preflight_ledger.py",
                "benchmarks/preflight.meter.example.json",
                "tests/test_preflight_ledger.py",
                "docs/quickstart.md",
            ):
                self.assertIn(PREFIX + name, archive.namelist())
            for name in self.files:
                self.assertEqual(archive.read(PREFIX + name), (self.src / name).read_bytes())

    def test_missing_input_and_omitted_license_stop_before_output(self):
        (self.src / "assets/logo.svg").unlink()
        self.invoke(reason="source")
        self.assertFalse(self.dest.exists())
        shutil.copyfile(ROOT / "assets/logo.svg", self.src / "assets/logo.svg")
        self.files.remove("LICENSE")
        (self.src / LIST).write_text("\n".join(self.files) + "\n", "utf8")
        self.invoke(reason="manifest")
        self.assertFalse(self.dest.exists())

    def test_manifest_rejects_unreviewed_types_internal_paths_and_aliases(self):
        outside = self.base / "private-fixture.md"
        outside.write_bytes(b"not public")
        for name in (
            "../private-fixture.md",
            outside.as_posix(),
            ".local/private-fixture.md",
            "TODO.md",
            ".git/config",
            ".env",
            "auth.json",
            "runtime/policy.json",
            "benchmarks/user.json",
            "runtime/cache.log",
            "backups/copy.py",
            "sample.exe",
            "README.md",
            "readme.md",
            "docs/../README.md",
            "docs\\release.md",
            "docs/NUL.md",
            "docs/private-fixture.md:alt",
        ):
            with self.subTest(name=name):
                self.dest = self.base / ("case-" + hashlib.sha256(name.encode()).hexdigest()[:8])
                names = sorted([*self.files, name])
                (self.src / LIST).write_text("\n".join(names) + "\n", "utf8")
                self.invoke(reason="manifest")
                self.assertFalse(self.dest.exists())

    def test_never_packages_links_to_unreviewed_content(self):
        personal = self.base / "private-fixture"
        personal.write_bytes(b"not public")
        page = self.src / "docs/setup.md"
        page.unlink()
        page.hardlink_to(personal)
        self.invoke(reason="source")
        self.assertFalse(self.dest.exists())

    def test_rejects_binary_machine_paths_and_credentials_without_printing_them(self):
        page = self.src / "docs/setup.md"
        for data in (
            b"\x00text",
            b"\xff",
            b"C:/Us" + b"ers/private-fixture/Desktop/",
            b"/ho" + b"me/private-fixture/config",
            b"ghp_" + b"X" * 36,
            b"github_pat_" + b"x" * 24,
            b"sk-" + b"y" * 28,
            b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----",
            b"api_" + b'key = "private-fixture"',
            b"Authorization" + b": Bearer private-fixture",
            b"z" * (2 * 1024 * 1024 + 1),
        ):
            with self.subTest(length=len(data)):
                self.dest = self.base / ("case-" + hashlib.sha256(data).hexdigest()[:8])
                page.write_bytes(data)
                self.invoke(reason="content")
                self.assertFalse(self.dest.exists())

    def test_reproducible_from_fresh_destinations_and_unaffected_by_mtime(self):
        first = self.invoke()
        file = self.dest / ZIP
        data = file.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(first["sha256"], digest)
        self.assertEqual((self.dest / (ZIP + ".sha256")).read_bytes(), f"{digest}  {ZIP}\n".encode())
        self.assertEqual(self.invoke(build=False), dict(first, status="verified"))
        (self.src / "README.md").touch()
        new = self.base / "another"
        self.assertEqual(self.invoke(dest=new), first)
        self.assertEqual((new / ZIP).read_bytes(), data)

    def test_no_overwrite_and_verify_never_creates_files(self):
        self.invoke(build=False, reason="archive")
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        output = self.dest / ZIP
        output.write_bytes(b"preserve")
        self.invoke(reason="destination")
        self.assertEqual(output.read_bytes(), b"preserve")
        self.assertEqual(list(self.dest.iterdir()), [output])

    def test_archive_and_checksum_together_cannot_override_reviewed_source(self):
        self.invoke()
        checksum = self.dest / (ZIP + ".sha256")
        original = checksum.read_bytes()
        checksum.write_bytes(b"mismatch\n")
        self.invoke(build=False, reason="checksum")
        checksum.write_bytes(original)
        file = self.dest / ZIP
        data = file.read_bytes()
        changed = data[:150] + bytes([data[150] ^ 1]) + data[151:]
        file.write_bytes(changed)
        self.invoke(build=False, reason="archive")
        forged = f"{hashlib.sha256(changed).hexdigest()}  {ZIP}\n".encode()
        checksum.write_bytes(forged)
        self.invoke(build=False, reason="archive")
        self.assertEqual(file.read_bytes(), changed)
        self.assertEqual(checksum.read_bytes(), forged)

    def test_new_source_no_longer_verifies_against_old_archive(self):
        self.invoke()
        with (self.src / "README.md").open("ab") as handle:
            handle.write(b"\nupdated\n")
        self.invoke(build=False, reason="archive")

    def test_verify_rejects_hardlinked_outputs(self):
        self.invoke()
        for name in (ZIP, ZIP + ".sha256"):
            with self.subTest(name=name):
                extra = self.base / ("linked-" + name)
                extra.hardlink_to(self.dest / name)
                self.invoke(build=False, reason="archive" if name == ZIP else "checksum")
                extra.unlink()

    def test_manifest_cannot_drop_an_installation_dependency_or_a_guide(self):
        for index, name in enumerate(
            (
                "scripts/doctor.py",
                "scripts/build.py",
                "runtime/Launcher.cs",
                "hooks/dispatch_guard.py",
                "docs/setup.md",
                "docs/quickstart.md",
                "benchmarks/cases/ledger.md",
                "benchmarks/preflight_ledger.py",
                "benchmarks/preflight.meter.example.json",
                "tests/windows/probe.py",
            )
        ):
            with self.subTest(name=name):
                names = [p for p in self.files if p != name]
                (self.src / LIST).write_bytes(("\n".join(names) + "\n").encode())
                dest = self.base / f"omission-{index}"
                self.invoke(reason="manifest", dest=dest)
                self.assertFalse(dest.exists())

    def test_missing_build_helpers_report_an_error_without_importing_the_source(self):
        for name in ("scripts/doctor.py", "scripts/build.py"):
            with self.subTest(name=name):
                path = self.src / name
                original = path.read_bytes()
                try:
                    path.unlink()
                    self.invoke(reason="source")
                    self.assertFalse(self.dest.exists())
                finally:
                    path.write_bytes(original)

    def test_build_does_not_execute_other_repository_files(self):
        marker = self.base / "imported"
        (self.src / "scripts/doctor.py").write_text(
            'from pathlib import Path\nPath("imported").touch()\n', "utf8"
        )
        self.invoke()
        self.assertFalse(marker.exists())
