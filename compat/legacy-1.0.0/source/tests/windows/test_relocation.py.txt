"""Run the real installed Codex from a temporary alternative npm layout. No user tasks."""

import base64
import os
import shutil
import unittest
from pathlib import Path

import build
from fixtures import PROFILE, STAGE, executable_dir, lab, read, write
from probe import check


class Rediscovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = cls.enterClassContext(executable_dir("move-test-", "codex.exe"))
        cls.release = cls.dir / "candidate"
        cls.release.mkdir()
        cls.prefix = cls.dir / "测试位置 New prefix"
        cls.pkg = cls.prefix / "node_modules/@openai/codex"
        cls.native = Path(read(STAGE / "binding.json")["codex"])
        triple = (
            "aarch64-pc-windows-msvc"
            if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64"
            else "x86_64-pc-windows-msvc"
        )
        cls.old = cls.pkg / "node_modules/@openai/codex-win32-x64/vendor" / triple / "bin/codex.exe"
        cls.moved = cls.pkg / "vendor" / triple / "bin/codex.exe"
        cls.moved.parent.mkdir(parents=True)
        (cls.pkg / "bin").mkdir()
        (cls.pkg / "bin/codex.js").write_text("// Inert fixture, never executed.", "utf8")
        write(cls.pkg / "package.json", {"name": "@openai/codex", "version": "0.999.0"})
        shutil.copy2(cls.native, cls.moved)
        build.build(cls.release, where=cls.old, home=PROFILE)
        write(cls.release / "policy.json", {"mode": "enabled"})

    def test_1_relocated_real_binary(self):
        with lab(source=self.release) as h:
            actual = h.script("resolve", h.env)[0]
            self.assertEqual(Path(base64.b64decode(actual).decode("utf8")), self.moved)
            h.hook()
            a, pa = check("relocated-local", h.exe, h.path, h.worker(0))
            b, pb = check("relocated-full", h.exe, h.path, h.env)
            self.assertEqual(pa, pb)
            self.assertEqual(
                (a["apps"], a["search"], a["mcp_servers"], a["plugins"]), (False, "disabled", 2, 10)
            )
            self.assertEqual((b["mcp_servers"], b["plugins"]), (0, 0))
            self.assertIn("matched-local", h.stats()["reasons"])
            self.assertFalse((h.here / "DEGRADED.txt").exists())
            self.assertEqual(a["errors"] + b["errors"], 0)

    def test_2_no_cwd_or_ephemeral_path(self):
        with lab(source=self.release) as h:
            trap = h.here / "codex.exe"
            trap.write_bytes(b"not executable")
            h.env["PATH"] = str(h.here) + os.pathsep + h.env["PATH"]
            self.assertEqual(Path(base64.b64decode(h.script("resolve", h.env)[0]).decode("utf8")), self.moved)

    def test_3_no_ambiguous_installation(self):
        with lab(source=self.release) as h:
            f = self.pkg / "package.json"
            data = f.read_bytes()
            try:
                write(f, {"name": "some-other-cli"})
                raw = h.script("resolve", h.env)[0]
                if raw:
                    self.assertNotEqual(Path(base64.b64decode(raw).decode("utf8")), self.moved)
            finally:
                f.write_bytes(data)

    def test_4_same_path_binary_replaced(self):
        with lab(source=self.release) as h:
            h.hook()
            first = h.script("decide", h.worker(0), args=[self.moved])[0]
            self.assertEqual(first, "local", h.stats())
            t = self.moved.stat().st_mtime_ns
            os.utime(self.moved, ns=(t, t + 1000000000))
            self.assertEqual(h.script("decide", h.worker(0), args=[self.moved])[0], "full")
            i = h.add(extra="\n复核变更")
            h.hook(i)
            self.assertEqual(h.script("decide", h.worker(i), args=[self.moved])[0], "local", h.stats())
            self.assertEqual(h.calls("version"), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
