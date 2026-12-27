import os
import shutil
import subprocess as sp
import tempfile
import time
import unittest
from pathlib import Path

import build
from fixtures import PROFILE, WORK


class LauncherCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=WORK, prefix="launcher test ")
        cls.path = Path(cls.tmp.name)
        f = cls.path / "stub.cs"
        f.write_text(
            r"""using System;
using System.Text;
class Test {
public static int Main(string[] args){
 foreach (var a in args) Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(a)));
 Console.WriteLine(Console.ReadLine());
 Console.Error.Write("expected error channel");
 return 17;
}}""",
            "utf-8-sig",
        )
        stub = cls.path / "stub.exe"
        sp.run(
            [
                str(Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"),
                "/nologo",
                "/out:" + str(stub),
                str(f),
            ],
            check=True,
            cwd=cls.path,
        )
        cls.exe = build.build(cls.path, where=stub, home=PROFILE)
        cls.env = {
            k: v for k, v in os.environ.items() if not k.startswith(("ORCA_", "CODEX_", "ANTIGRAVITY_"))
        }
        cls.worker = dict(
            cls.env,
            ORCA_TERMINAL_HANDLE="structworker_00000000-0000-0000-0000-000000000000",
            ORCA_AGENT_SESSION_ID="session",
            ORCA_STRUCTURED_SESSION="1",
            ORCA_APP_VERSION="1.4.322",
            ORCA_CLI_COMMAND=str(WORK / "orca.exe"),
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_probe(self, args, code="print('local')", worker=True):
        import base64

        (self.path / "profile_gate.py").write_text(code, encoding="utf8")
        v = sp.run(
            [str(self.exe), *args],
            cwd=self.path,
            env=self.worker if worker else self.env,
            input=b"plain-probe\n",
            capture_output=True,
            timeout=5,
            creationflags=sp.CREATE_NO_WINDOW,
        )
        self.assertEqual(v.returncode, 17, v.stderr[:180])
        lines = v.stdout.splitlines()
        self.assertTrue(lines and lines[-1] == b"plain-probe", v.stdout[:120])
        self.assertEqual(v.stderr, b"expected error channel")
        return [base64.b64decode(x).decode() for x in lines[:-1]]

    def test_1_transparency(self):
        args = [
            "-c",
            'user="abc abc"',
            "--model",
            "sample-model",
            "兼容",
            "",
            r"a\b\\",
            "\\",
            '\\\\"x',
            "app-server",
        ]
        self.assertEqual(self.run_probe(args, worker=False), args)

    def test_2_pass_through_executable(self):
        for args in [
            ["--version"],
            ["app-server", "--help"],
            ["exec", "app-server"],
            ["login"],
            ["app-server", "generate-ts"],
        ]:
            self.assertEqual(self.run_probe(args), args)

    def test_3_worker(self):
        args = ["-c", "hooks.state.a.enabled=false", "app-server"]
        got = self.run_probe(args)
        self.assertEqual(got[:2], args[:2])
        self.assertEqual(got[-1], "app-server")
        self.assertEqual(got[2:4], ["--disable", "apps"])
        self.assertEqual(len(got), 39)
        self.assertIn("image_generation", got)
        self.assertIn('web_search="disabled"', got)
        self.assertIn("mcp_servers.MCP_DOCKER.enabled=false", got)
        self.assertEqual(sum(x.startswith("plugins.") for x in got), 10)
        self.assertNotIn("approval_policy", " ".join(got))

    def test_4_no_unvalidated_flags(self):
        for code in [
            "print('local --yolo')",
            "raise RuntimeError()",
            "print('full')",
            "print('local');raise SystemExit(1)",
            "print('local\\nlocal')",
        ]:
            self.assertEqual(self.run_probe(["app-server"], code), ["app-server"])

    def test_5_timeout(self):
        start = time.monotonic()
        self.assertEqual(self.run_probe(["app-server"], "import time;time.sleep(4)"), ["app-server"])
        self.assertLess(time.monotonic() - start, 1.45)

    def test_timeout_releases_helper_descendant_lock(self):
        lock = self.path / "query.lock"
        stop = self.path / "query.stop"
        child = """import time
from pathlib import Path
with Path("query.lock").open("xb"):
    end = time.monotonic() + 5
    while not Path("query.stop").exists() and time.monotonic() < end:
        time.sleep(0.01)
"""
        code = f"""import subprocess, sys
subprocess.run([sys.executable, "-I", "-S", "-c", {child!r}], stdin=subprocess.DEVNULL,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
"""
        try:
            self.assertEqual(self.run_probe(["app-server"], code), ["app-server"])
            self.assertTrue(lock.is_file(), "descendant did not start")
            lock.unlink()  # A live child denies deletion, even after the direct helper died.
        finally:
            stop.touch()
            end = time.monotonic() + 6
            while lock.exists():
                try:
                    lock.unlink()
                except PermissionError:
                    if time.monotonic() >= end:
                        raise
                    time.sleep(0.01)

    def test_6_no_conflict(self):
        for args in [
            ["--profile", "xyz", "app-server"],
            ["--enable", "apps", "app-server"],
            ["-c", "plugins.custom.enabled=true", "app-server"],
            ["-c", "mcp_servers.foo.enabled=true", "app-server"],
            ["-c", 'web_search="cached"', "app-server"],
        ]:
            self.assertEqual(self.run_probe(args), args)

    def test_7_local_stdio_variants(self):
        for tail in (["--stdio"], ["--listen", "stdio://"], ["--listen=stdio://"]):
            with self.subTest(transport=tail):
                args = ["-m", "local-model", "app-server", *tail]
                got = self.run_probe(args)
                self.assertEqual(got[-len(tail) - 1 :], ["app-server", *tail])
                self.assertEqual(got[2:4], ["--disable", "apps"])

    def test_8_nonstdio(self):
        for tail in (
            ["--listen", "ws://example.invalid"],
            ["--listen", "off"],
            ["--unknown"],
            ["--startup-sign-out"],
            ["proxy"],
        ):
            args = ["app-server", *tail]
            self.assertEqual(self.run_probe(args), args)

    def test_9_rediscover_without_ambient_path(self):
        import base64

        stub = self.path / "stub.exe"
        replacement = self.path / "codex.exe"
        shutil.copy2(stub, replacement)
        code = (
            "import sys\nprint('"
            + base64.b64encode(str(replacement).encode()).decode("ascii")
            + "' if sys.argv[1]=='resolve' else 'full')"
        )
        parked = self.path / "previous-name.exe"
        stub.rename(parked)
        try:
            self.assertEqual(self.run_probe(["--version"], code, False), ["--version"])
        finally:
            parked.rename(stub)

    def test_10_resized_exe_after_certification(self):
        from fixtures import compile_cs

        old = self.path / "stub.exe"
        backup = self.path / "before.exe"
        source = (self.path / "stub.cs").read_text("utf-8-sig")
        update = self.path / "updated.cs"
        update.write_text(
            source.replace(
                "class Test {", 'class Test {\n public const string Description = "' + "x" * 3600 + '";\n'
            ),
            "utf-8-sig",
        )
        old.rename(backup)
        try:
            compile_cs(old, update)
            self.assertNotEqual(backup.stat().st_size, old.stat().st_size)
            self.assertIn("view_image", self.run_probe(["app-server"]))
            self.assertEqual(self.run_probe(["app-server"], "print('full')"), ["app-server"])
        finally:
            os.replace(backup, old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
