"""Only the pinned launcher and a disposable echo terminal are used as child programs."""

import _winapi
import base64
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate  # noqa: E402
import fixed_entry  # noqa: E402

ECHO = r"""
using System;
using System.IO;
using System.Text;
class Fixture {
    public static int Main(string[] args) {
        File.WriteAllText(Environment.GetEnvironmentVariable("TEST_CALL"), "called");
        foreach(var value in args)
            Console.Error.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(value)));
        Console.Error.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(Environment.CurrentDirectory)));
        Console.Error.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(Environment.GetEnvironmentVariable("TEST_VALUE"))));
        Console.OpenStandardInput().CopyTo(Console.OpenStandardOutput());
        return 17;
    }
}
"""


def compile_fixture(out, *sources):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    scratch = str(out.parent)
    subprocess.run(
        [compiler, "/nologo", "/codepage:65001", "/out:" + str(out), *sources],
        cwd=out.parent,
        env={"SYSTEMROOT": os.environ["SYSTEMROOT"], "TMP": scratch, "TEMP": scratch},
        capture_output=True,
        check=True,
        timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


class FixedEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="固定 入口 "))).resolve()
        source = cls.root / "echo.cs"
        source.write_text(ECHO, encoding="utf-8-sig")
        cls.stub = cls.root / "echo.exe"
        compile_fixture(cls.stub, source)

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.root)))
        self.base = self.temp / "profile/.codex"
        self.target = self.base / "orca-agent-bridge/launcher-v2.exe"
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(self.stub.read_bytes())
        self.policy = self.target.with_name("policy.json")
        self.policy.write_bytes(b'{"mode":"observe"}\n')
        self.folder = self.base / "worker-launcher"
        self.entry = self.folder / "launcher-v2.exe"
        self.called = self.temp / "called"
        self.env = {
            "SYSTEMROOT": os.environ["SYSTEMROOT"],
            "TEST_CALL": str(self.called),
            "TEST_VALUE": "空 格=|测试",
            "ORCA_BRIDGE_NO_UI": "1",
        }

    def install(self):
        stage = self.temp / "staged"
        self.pin = fixed_entry.build(stage, self.target)
        self.assertEqual([item.name for item in stage.iterdir()], [self.entry.name])
        stage.rename(self.folder)
        self.assertEqual(self.pin, hashlib.sha256(self.entry.read_bytes()).hexdigest())

    def invoke(self, args, data=b""):
        return subprocess.run(
            [self.entry, *args],
            cwd=self.temp,
            env=self.env,
            input=data,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
        )

    def test_staged_binding_and_probe_do_not_launch_target(self):
        self.install()
        fixed_entry.verify(self.folder, self.target, self.pin)
        self.assertFalse(self.called.exists())
        self.assertEqual(self.target.read_bytes(), self.stub.read_bytes())
        self.assertEqual(set(self.target.parent.iterdir()), {self.target, self.policy})
        with self.assertRaises(ValueError):
            fixed_entry.verify(self.folder, self.stub, self.pin)
        with self.assertRaises(ValueError):
            fixed_entry.verify(self.folder, self.target, "0" * 64)

    def assert_forward(self, args):
        data = bytes(range(256)) * 4096
        result = self.invoke(args, data)
        self.assertEqual(result.returncode, 17, result.stderr[:128])
        self.assertEqual(result.stdout, data)
        self.assertEqual(
            [base64.b64decode(line).decode() for line in result.stderr.splitlines()],
            [*args, str(self.temp), self.env["TEST_VALUE"]],
        )
        self.assertTrue(self.called.is_file())
        self.called.unlink()

    def test_forward_argv_binary_streams_cwd_environment_and_exit_code(self):
        self.install()
        for args in (
            [],
            ["--version"],
            ["--self-test", "--check", "", '"', "a b\\", 'c\\\\"d', "中文 🐋", "app-server", "--stdio"],
        ):
            self.assert_forward(args)

    def test_pinned_candidate_chain_to_isolated_echo(self):
        # Use the release's exact Launcher.cs without build-time discovery of real agents.
        # All secondary executables are unavailable, even if the stub cannot start.
        candidate.stage(self.temp)
        binding = self.temp / "Binding.cs"
        binding.write_text(
            f'static class Binding {{ public const string Codex=@"{self.stub}", Node="", Python="", CliJs="";'
            " public static readonly string[] Flags = {}; }",
            encoding="utf-8-sig",
        )
        self.target.unlink()
        compile_fixture(self.target, self.temp / "source/runtime/Launcher.cs", binding)
        self.install()
        fixed_entry.verify(self.folder, self.target, self.pin)
        self.assertFalse(self.called.exists())
        self.assert_forward(["--model", "测试", "app-server", "--stdio"])

    def assert_blocked(self):
        with self.assertRaises(ValueError):
            fixed_entry.verify(self.folder, self.target, self.pin)
        result = self.invoke(["secret-argument"])
        self.assertEqual((result.returncode, result.stdout), (126, b""))
        message = result.stderr.decode()
        self.assertIn("固定入口", message)
        self.assertNotIn("secret", message)
        self.assertNotIn(str(self.temp), message)
        self.assertFalse(self.called.exists())

    def test_target_missing_or_replaced_even_if_executable(self):
        self.install()
        self.target.unlink()
        self.assert_blocked()
        self.target.write_bytes(self.stub.read_bytes() + b"x")
        self.assert_blocked()

    def test_policy_must_be_observe_at_build_and_stay_unchanged(self):
        original = self.policy.read_bytes()
        for raw in (b'{"mode":"enabled"}', b'{"mode":"enabled","mode":"observe"}', b"[]"):
            self.policy.write_bytes(raw)
            with self.assertRaises(ValueError):
                fixed_entry.build(self.folder, self.target)
        self.policy.write_bytes(original)
        self.install()
        self.policy.write_bytes(b'{"mode":"enabled"}')
        self.assert_blocked()
        self.policy.write_bytes(original + b" ")
        self.assert_blocked()
        self.policy.unlink()
        self.assert_blocked()

    def test_only_the_canonical_sibling_layout_can_launch(self):
        self.install()
        moved = self.base.with_name("other")
        self.base.rename(moved)
        self.target = moved / self.target.relative_to(self.base)
        self.folder = moved / self.folder.name
        self.entry = self.folder / self.entry.name
        self.assert_blocked()

    def test_only_the_pinned_entry_may_be_executed(self):
        self.install()
        hardlink = self.temp / "extra-link"
        hardlink.hardlink_to(self.entry)
        self.assert_blocked()
        hardlink.unlink()
        alternate = self.temp / "elsewhere"
        self.folder.rename(alternate)
        _winapi.CreateJunction(str(alternate), str(self.folder))
        self.assert_blocked()

    def test_refuses_linked_file_or_directory(self):
        self.install()
        hardlink = self.temp / "link"
        hardlink.hardlink_to(self.target)
        self.assert_blocked()
        hardlink.unlink()
        alternate = self.temp / "other"
        self.target.parent.rename(alternate)
        _winapi.CreateJunction(str(alternate), str(self.target.parent))
        self.assert_blocked()

    def test_existing_stage_is_not_reused_and_foreign_files_are_rejected(self):
        self.install()
        before = self.entry.read_bytes()
        with self.assertRaises(ValueError):
            fixed_entry.build(self.folder, self.target)
        self.assertEqual(self.entry.read_bytes(), before)
        (self.folder / "extra").touch()
        with self.assertRaises(ValueError):
            fixed_entry.verify(self.folder, self.target, self.pin)

    def test_replaced_entry_never_executed_during_verification(self):
        self.install()
        self.entry.write_bytes(self.stub.read_bytes())
        with self.assertRaises(ValueError):
            fixed_entry.verify(self.folder, self.target, self.pin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
