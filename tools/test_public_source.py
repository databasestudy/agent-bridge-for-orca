"""Black-box verification of a local export. No network, accounts or Git history."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = "tools/public-files.txt"
SCRIPT = "tools/public_source.py"


def invoke(root, *args, code=0):
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", root / SCRIPT, *args],
        cwd=root,
        capture_output=True,
        timeout=45,
    )
    if result.returncode != code or result.stderr or str(root).encode() in result.stdout:
        raise AssertionError((result.returncode, result.stdout[:300], result.stderr[:300]))
    return json.loads(result.stdout)


class PublicTree(unittest.TestCase):
    def test_two_clean_exports_reproduce_the_portable_package(self):
        other = self.tmp / "second"
        invoke(self.copy, "export", other)

        def build(root):
            self.assertFalse((root / "dist").exists())
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "maintenance/pack_cli.py"],
                cwd=root,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr[:250])
            (package,) = (root / "dist").glob("*.tgz")
            folder = package.with_suffix("")
            digest = hashlib.sha256(package.read_bytes()).hexdigest()
            self.assertTrue(folder.name.endswith(digest[:12]))
            self.assertEqual({package, folder}, set(package.parent.iterdir()))
            portable = {f.name: f.read_bytes() for f in folder.iterdir()}
            self.assertEqual(
                hashlib.sha256(portable["orca-agent-bridge-source.zip"]).hexdigest(),
                self.report["legacy_zip_sha256"],
            )
            return digest, portable

        self.assertEqual(build(self.copy), build(other))

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.copy = self.tmp / "copy"
        self.report = invoke(ROOT, "export", self.copy)

    def test_checkout_is_complete_without_private_material(self):
        names = set((self.copy / LIST).read_text("utf8").splitlines())
        self.assertEqual(
            names, {p.relative_to(self.copy).as_posix() for p in self.copy.rglob("*") if p.is_file()}
        )
        self.assertIn("maintenance/test_chain.py", names)
        self.assertIn("compat/legacy-1.0.0/source/.github/workflows/ci.yml.txt", names)
        self.assertEqual(
            [n for n in names if n.startswith(".github/workflows/")], [".github/workflows/ci.yml"]
        )
        for path in (".local", "dist", ".git", "HANDOVER.md", "TODO.md", "docs/candidate-0.2.md"):
            self.assertFalse((self.copy / path).exists())
        self.assertEqual(invoke(ROOT, "verify", self.copy), self.report)
        self.assertEqual(invoke(self.copy, "check"), self.report)
        invoke(ROOT, "export", self.copy, code=1)
        (self.copy / "extra.log").touch()
        invoke(ROOT, "verify", self.copy, code=1)

    def test_documented_exports_use_fresh_paths_without_parent_traversal(self):
        guide = (self.copy / "docs/release.md").read_text("utf8")
        for action, name in (
            ("export", "candidate"),
            ("verify", "candidate"),
            ("archive", "bundle"),
            ("verify-archive", "bundle"),
        ):
            self.assertIn(f'public_source.py {action} "${name}"', guide)
            self.assertIn(f"${name} = Join-Path ([IO.Path]::GetTempPath())", guide)
        invoke(self.copy, "export", self.tmp / "copy" / ".." / "bad", code=1)
        self.assertFalse((self.tmp / "bad").exists())

    def test_rejects_tampering_before_export(self):
        for path, tail in (
            (LIST, b"other.py\n"),
            ("tools/maintenance-files.txt", b"maintenance/missing.py\n"),
            ("scripts/source-files.txt", b"more.py\n"),
            ("compat/legacy-1.0.0/source/bridge.py.txt", b"# extra"),
            ("README.md", b"\n[bad](missing.md)"),
            ("README.md", b"\n[bad](docs/quickstart.md#missing-section)"),
            ("maintenance/README.md", b"\n[private](../TODO.md)"),
            ("maintenance/chain.py", b"\n# gh" + b"p_" + b"x" * 32),
            ("maintenance/chain.py", b"\n# D:" + b"/Internal/example.txt"),
            ("README.md", b"\n# 9f3a6b5" + b"1" * 33),
        ):
            with self.subTest(path=path):
                file = self.copy / path
                before = file.read_bytes()
                file.write_bytes(before + tail)
                dest = self.tmp / ("bad-" + hashlib.sha256(tail).hexdigest()[:12])
                try:
                    invoke(self.copy, "export", dest, code=1)
                    self.assertFalse(dest.exists())
                finally:
                    file.write_bytes(before)

    def test_ci_digest_includes_maintenance_and_excludes_unlisted_inputs(self):
        def digest():
            result = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    "import sys;sys.path.insert(0,'scripts');import verify_ci;print(verify_ci.source_digest())",
                ],
                cwd=self.copy,
            )
            return result.decode().strip()

        before = digest()
        self.assertEqual(before, self.report["source_sha256"])
        (self.copy / "TODO.md").write_bytes(b"unlisted")
        self.assertEqual(before, digest())
        code = self.copy / "maintenance/chain.py"
        code.write_bytes(code.read_bytes() + b"\n")
        after = digest()
        self.assertNotEqual(before, after)
        self.assertEqual(len(after), 64)
        self.assertNotEqual(invoke(self.copy, "check")["source_sha256"], before)
        code.unlink()
        self.assertEqual(digest(), "None")

    def test_output_has_stable_bytes_and_no_ambient_files(self):
        one, two = self.tmp / "one", self.tmp / "two"
        (self.copy / "private.log").write_bytes(b"private")
        (self.copy / "maintenance/temp.py").touch()
        for src, dest in ((ROOT, one), (self.copy, two)):
            report = invoke(src, "archive", dest)
            self.assertEqual(invoke(src, "verify-archive", dest), report)
        first = next(one.glob("*.zip"))
        second = next(two.glob("*.zip"))
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(hashlib.sha256(first.read_bytes()).hexdigest(), report["archive_sha256"])
        with zipfile.ZipFile(first) as z:
            self.assertEqual(len(z.namelist()), self.report["files"])
            self.assertTrue(all(n.startswith("orca-agent-bridge/") for n in z.namelist()))
            self.assertIsNone(z.testzip())
        second.write_bytes(second.read_bytes() + b"extra")
        invoke(ROOT, "verify-archive", two, code=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
