"""Only synthetic process snapshots and disposable Windows filesystem objects."""

import _winapi
import ctypes as c
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import occupancy  # noqa: E402


@contextmanager
def snapshot(extra=(), *, image="", error=18, next_extra=None):
    # Simulate only the native process API. Real file handles remain visible.
    kernel = occupancy._kernel
    base = [(os.getpid(), 101, "python.exe"), (101, 102, "powershell.exe")]
    rows = iter(())
    current = extra
    close = kernel.CloseHandle

    def take(*_):
        nonlocal rows, current
        rows = iter([*base, *current])
        if next_extra is not None:
            current = next_extra
        return 11111

    def step(handle, entry):
        row = next(rows, None)
        if row is None:
            c.set_last_error(error)
            return False
        entry._obj.th32ProcessID, entry._obj.th32ParentProcessID, entry._obj.szExeFile = row
        return True

    def path(handle, flags, buf, size):
        buf.value = image
        return bool(image)

    with ExitStack() as stack:
        for name, fn in {
            "CreateToolhelp32Snapshot": take,
            "Process32FirstW": step,
            "Process32NextW": step,
            "OpenProcess": lambda *_: 22222,
            "QueryFullProcessImageNameW": path,
            "CloseHandle": lambda h: True if h in (11111, 22222) else close(h),
        }.items():
            stack.enter_context(patch.object(kernel, name, fn))
        yield


@contextmanager
def held(path):
    # A separate process is important: Windows also lists the querying process.
    code = """
import ctypes as c, os, sys
k = c.WinDLL("kernel32")
k.CreateFileW.restype = c.c_void_p
h = k.CreateFileW(sys.argv[1], 128, 7, None, 3, 0x02000000 if os.path.isdir(sys.argv[1]) else 0, None)
assert h != c.c_void_p(-1).value
print("ready", flush=True)
sys.stdin.readline()
assert k.CloseHandle(c.c_void_p(h))
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, path],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            if proc.stdout.readline().strip() != b"ready":
                raise RuntimeError("test holder unavailable")
            yield
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    if proc.returncode:
        raise RuntimeError("test holder exit")


class Occupancy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.root / "fixture.txt"
        self.file.write_bytes(b"fixture")

    def test_query_file_and_directory(self):
        for item in (self.root, self.file):
            with self.subTest(kind="directory" if item.is_dir() else "file"):
                with held(item), self.assertRaisesRegex(ValueError, "占用"):
                    occupancy.ensure_unused([item])
                self.assertIsNone(occupancy.ensure_unused([item]))
        self.assertEqual(self.file.read_bytes(), b"fixture")

    def test_only_confirmed_owners_are_waitable(self):
        for item in (self.root, self.file):
            with self.subTest(directory=item.is_dir()), held(item):
                with self.assertRaisesRegex(occupancy.Busy, "其他进程占用"):
                    occupancy.ensure_unused([item])
        with snapshot([(102, 0, "orca-terminal-host.exe")]):
            with self.assertRaisesRegex(occupancy.Busy, "仍在运行"):
                occupancy.ensure_idle(self.root)

    def test_host_restart_before_last_handle_check_returns(self):
        with snapshot(next_extra=[(110, 0, "Codex.exe")]):
            with self.assertRaisesRegex(occupancy.Busy, "仍在运行"):
                occupancy.ensure_idle(self.root)

    def test_incomplete_snapshot_takes_precedence_over_host(self):
        with snapshot([(102, 0, "Codex.exe")], error=5):
            with self.assertRaisesRegex(ValueError, "无法核实") as error:
                occupancy.ensure_idle(self.root)
            self.assertIs(type(error.exception), ValueError)

    def test_invalid_path_takes_precedence_over_known_owner(self):
        with held(self.file):
            with self.assertRaisesRegex(ValueError, "无法核实") as error:
                occupancy.ensure_unused([self.file, self.root / "missing"])
            self.assertIs(type(error.exception), ValueError)
        skills = self.root / ".codex/skills"
        skills.parent.mkdir()
        target = self.root / "other"
        target.mkdir()
        _winapi.CreateJunction(str(target), str(skills))
        try:
            with snapshot([(110, 0, "Codex.exe")]):
                with self.assertRaisesRegex(ValueError, "无法核实") as error:
                    occupancy.ensure_idle(self.root)
                self.assertIs(type(error.exception), ValueError)
        finally:
            skills.rmdir()

    def test_unusable_pid_never_offers_to_wait(self):
        def bad_pid(handle, ios, buf, length, query):
            size = c.sizeof(c.c_size_t)
            ios._obj.information = size * 2
            c.c_ulong.from_buffer(buf).value = 1
            c.c_size_t.from_buffer(buf, size).value = 0
            return 0

        with patch.object(occupancy._nt, "NtQueryInformationFile", bad_pid):
            with self.assertRaisesRegex(ValueError, "无法核实") as error:
                occupancy.ensure_unused([self.file])
            self.assertIs(type(error.exception), ValueError)

    def test_only_self_open(self):
        with self.file.open("rb"):
            self.assertIsNone(occupancy.ensure_unused(iter([self.root, self.file])))

    def test_incomplete_holder_query(self):
        for code in (0, -1):
            with patch.object(occupancy._nt, "NtQueryInformationFile", return_value=code):
                with self.assertRaises(ValueError):
                    occupancy.ensure_unused([self.file])

    def test_personal_hook_and_unrelated_file(self):
        hook = self.root / ".gemini/config/plugins/personal-guardrails/hooks/captain_crew_guard.py"
        hook.parent.mkdir(parents=True)
        hook.write_bytes(b"# fixture")
        with snapshot(), held(hook), self.assertRaisesRegex(ValueError, "占用"):
            occupancy.ensure_idle(self.root)
        with snapshot(), held(self.file):
            self.assertIsNone(occupancy.ensure_idle(self.root))

    def test_reparse_missing_and_hardlinks(self):
        folder = self.root / "folder"
        folder.mkdir()
        link = self.root / "link"
        _winapi.CreateJunction(str(folder), str(link))
        (folder / "test").write_bytes(b"test")
        hard = self.root / "hard"
        os.link(self.file, hard)
        for path in (link, link / "test", hard, self.root / "missing", self.root / "folder/../fixture.txt"):
            with self.subTest(path=path.name), self.assertRaises(ValueError):
                occupancy.ensure_unused([path])

    def test_reject_ancestors_and_background(self):
        for pid in (102, 999):
            for name in (
                "Orca.exe",
                "orca-terminal-host.exe",
                "launcher-v2.exe",
                "Codex.exe",
                "agy.exe",
                "Antigravity.exe",
            ):
                with self.subTest(pid=pid, name=name), snapshot([(pid, 103, name)]):
                    with self.assertRaisesRegex(ValueError, "进程"):
                        occupancy.ensure_idle(self.root)

    def test_native_codex_package_and_unknown_images(self):
        app = [(102, 0, "ChatGPT.exe")]
        with snapshot(app), self.assertRaises(ValueError) as error:
            occupancy.ensure_idle(self.root)
        self.assertIs(type(error.exception), ValueError)
        image = r"Q:\WindowsApps\OpenAI.Codex_2.1.2.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe"
        with snapshot(app, image=image), self.assertRaises(occupancy.Busy):
            occupancy.ensure_idle(self.root)
        with snapshot(app, image=r"Q:\WindowsApps\OpenAI.ChatGPT_2.1_x64\app\ChatGPT.exe"):
            self.assertIsNone(occupancy.ensure_idle(self.root))

    def test_disappearing_desktop_requires_new_idle_sample(self):
        for method, code in (("OpenProcess", 87), ("QueryFullProcessImageNameW", 31)):

            def gone(*_):
                c.set_last_error(code)
                return 0

            with self.subTest(method=method), snapshot([(103, 0, "ChatGPT.exe")], next_extra=[]):
                with patch.object(occupancy._kernel, method, gone):
                    with self.assertRaisesRegex(occupancy.Busy, "重新核实"):
                        occupancy.ensure_idle(self.root)
                    self.assertIsNone(occupancy.ensure_idle(self.root))

    def test_refuse_incomplete_resnapshot_reused_pid_and_unrelated_api_error(self):
        app = [(103, 0, "ChatGPT.exe")]
        for code, extra in (
            (87, app),
            (87, [(103, 0, "other.exe")]),
            (87, [(101, 0, "duplicate.exe")]),
            (5, []),
        ):

            def failure(*_):
                c.set_last_error(code)
                return 0

            with self.subTest(code=code, extra=extra), snapshot(app, next_extra=extra):
                with patch.object(occupancy._kernel, "OpenProcess", failure):
                    with self.assertRaises(ValueError) as error:
                        occupancy.ensure_idle(self.root)
                    self.assertIs(type(error.exception), ValueError)

    def test_summary_includes_only_known_programs_and_target_categories(self):
        target = self.root / ".codex/skills"
        target.mkdir(parents=True)
        rows = [(105, 0, "Codex.exe"), (107, 0, "Orca.exe"), (113, 0, "personal-secret.exe")]
        with snapshot(rows), held(target), self.assertRaises(occupancy.Busy) as error:
            occupancy.ensure_idle(self.root)
        result = str(error.exception)
        for expected in ("Codex", "Orca", "技能"):
            self.assertIn(expected, result)
        for forbidden in (self.root.name, "personal-secret", "105", "107", "113", str(target)):
            self.assertNotIn(forbidden, result)

    def test_holder_labels_never_publish_arbitrary_executable_names(self):
        rows = [(115, 0, "Feishu.exe"), (116, 0, "private-executable.exe")]
        with snapshot(rows), patch.object(occupancy, "_check", return_value={115, 116, 117}):
            with self.assertRaises(occupancy.Busy) as result:
                occupancy.ensure_unused([self.file])
        detail = str(result.exception)
        self.assertIn("飞书", detail)
        self.assertIn("其他程序", detail)
        for forbidden in ("115", "116", "117", "private-executable", self.file.name):
            self.assertNotIn(forbidden, detail)

    def test_snapshot_failure(self):
        with snapshot(error=5), self.assertRaises(ValueError):
            occupancy.ensure_idle(self.root)

    def test_direct_target_occupied_and_idle(self):
        for rel in (
            ".codex/worker-launcher/launcher-v2.exe",
            ".agents/skills",
            ".codex/skills",
            ".gemini/config/hooks.json",
        ):
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.suffix:
                target.write_bytes(b"test")
            else:
                target.mkdir()
            with self.subTest(rel=rel), snapshot(), held(target), self.assertRaisesRegex(ValueError, "占用"):
                occupancy.ensure_idle(self.root)
        with snapshot():
            self.assertIsNone(occupancy.ensure_idle(self.root))

    def test_only_recognized_coordinator_junction(self):
        link = self.root / ".gemini/config/skills/orca-codex-orchestrator"
        shared = self.root / ".agents/skills" / link.name
        link.parent.mkdir(parents=True)
        shared.mkdir(parents=True)
        _winapi.CreateJunction(str(shared), str(link))
        with snapshot():
            self.assertIsNone(occupancy.ensure_idle(self.root))
        link.rmdir()
        _winapi.CreateJunction(str(shared.parent), str(link))
        with snapshot(), self.assertRaises(ValueError):
            occupancy.ensure_idle(self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
