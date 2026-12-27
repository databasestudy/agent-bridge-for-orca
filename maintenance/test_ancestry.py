"""Synthetic Win32 observations only. No child processes or UI actions."""

import ctypes as c
import os
import sys
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ancestry  # noqa: E402

WIN = Path("C:/Windows")
PF = Path("C:/Program Files")
LOCAL = Path("C:/Fixture/AppData/Local")
PYTHON = LOCAL / "Programs/Python/Python312/python.exe"
PS = WIN / "System32/WindowsPowerShell/v1.0/powershell.exe"
CMD = WIN / "System32/cmd.exe"
EXPLORER = WIN / "Explorer.EXE"
PY = WIN / "py.exe"
WT = PF / "WindowsApps/Microsoft.WindowsTerminal_1.22.3.0_x64__8wekyb3d8bbwe/WindowsTerminal.exe"
DENIAL = "无法确认独立启动，请从资源管理器重新打开维护工具。"


@contextmanager
def launch(*images, failure=None):
    ids = [os.getpid(), *range(100101, 100100 + len(images))]
    top = ids[-1]
    by_id = dict(zip(ids, images, strict=True))
    snapshot = 0
    rows = iter(())
    handles = {}

    def shell_id(hwnd, out):
        out._obj.value = top + 1 if failure == "wrong_shell" else top
        return 1

    def known(hwnd, key, token, flags, buf):
        buf.value = str({0x24: WIN, 0x26: PF, 0x1C: LOCAL}[key & 0xFF])
        return 0

    def take(flags, pid):
        nonlocal rows, snapshot
        snapshot += 1
        parents = ids[1:] + [999]
        if failure == "cut":
            parents[1] = 0
        if failure == "cycle":
            parents[1] = ids[0]
        rows = iter(zip(ids, parents, strict=True))
        return 123456

    def step(handle, row):
        item = next(rows, None)
        if item is None:
            c.set_last_error(18)
            return False
        pid, ppid = item
        row._obj.th32ProcessID = pid
        row._obj.th32ParentProcessID = ppid
        row._obj.szExeFile = by_id[pid].name
        return True

    def start(access, inherit, pid):
        if failure == "denied" and pid == ids[1]:
            return None
        handles[pid] = pid
        return pid

    def close(handle):
        if handle != 123456:
            del handles[handle]
        return True

    def image(handle, flags, buf, size):
        buf.value = str(by_id[handles[handle]])
        return True

    def times(handle, created, end, kernel, user):
        idx = ids.index(handles[handle])
        birth = 200 - idx * 10
        if failure == "reuse" and idx == 2:
            birth = 250
        if failure == "drift" and idx == 1:
            birth += snapshot
        created._obj.dwLowDateTime = birth
        return True

    with ExitStack() as stack:
        stack.enter_context(patch.object(sys, "executable", str(PYTHON)))
        stack.enter_context(patch.object(ancestry._shell, "SHGetFolderPathW", known))
        stack.enter_context(patch.object(ancestry._user, "GetShellWindow", lambda: 123))
        stack.enter_context(patch.object(ancestry._user, "GetWindowThreadProcessId", shell_id))
        for name, fn in {
            "CreateToolhelp32Snapshot": take,
            "Process32FirstW": step,
            "Process32NextW": step,
            "OpenProcess": start,
            "CloseHandle": close,
            "QueryFullProcessImageNameW": image,
            "GetProcessTimes": times,
            "WaitForSingleObject": lambda h, ms: 0 if failure == "dead" else 258,
        }.items():
            stack.enter_context(patch.object(ancestry._kernel, name, fn))
        try:
            yield
        finally:
            if handles:
                raise AssertionError("process handles leaked")


class Independent(unittest.TestCase):
    def test_double_click_and_desktop_terminal(self):
        for path in (
            (PYTHON, PY, PS, CMD, EXPLORER),
            (PYTHON, LOCAL / "Programs/Python/Launcher/py.exe", PS, CMD, EXPLORER),
            (PYTHON, PY, PS, CMD, PF / "PowerShell/7/pwsh.exe", WT, EXPLORER),
            (PYTHON, PS, EXPLORER),
        ):
            with self.subTest(path=path), launch(*path):
                self.assertIsNone(ancestry.ensure_independent())

    def test_other_host_or_untrusted_path(self):
        for component in (
            "Orca.exe",
            "codex.exe",
            "launcher-v2.exe",
            "bridge.exe",
            "ChatGPT.exe",
            "other.exe",
            "cmd.exe",
            "powershell.exe",
            "py.exe",
            "pwsh.exe",
            "WindowsTerminal.exe",
            "explorer.exe",
        ):
            with self.subTest(name=component), launch(PYTHON, PY, PS, LOCAL / component, EXPLORER):
                with self.assertRaisesRegex(ValueError, "^" + DENIAL + "$"):
                    ancestry.ensure_independent()

    def test_bad_anchor_or_interpreter(self):
        for path in ((LOCAL / "python.exe", PY, PS, EXPLORER), (PYTHON, PY, PS, LOCAL / "explorer.exe")):
            with self.subTest(path=path), launch(*path), self.assertRaisesRegex(ValueError, DENIAL):
                ancestry.ensure_independent()

    def test_missing_reused_or_changing_identity(self):
        for reason in ("wrong_shell", "cut", "cycle", "reuse", "drift", "denied", "dead"):
            with self.subTest(reason=reason), launch(PYTHON, PY, PS, CMD, EXPLORER, failure=reason):
                with self.assertRaisesRegex(ValueError, "^" + DENIAL + "$"):
                    ancestry.ensure_independent()


if __name__ == "__main__":
    unittest.main(verbosity=2)
