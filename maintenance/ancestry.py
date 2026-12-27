"""Verify a Windows desktop maintenance launch."""

import ctypes as c
import os
import re
import sys
import winreg
from ctypes import wintypes as w
from pathlib import Path

from occupancy import _INVALID, _kernel, _Process

_user = c.WinDLL("user32", use_last_error=True)
_shell = c.WinDLL("shell32", use_last_error=True)
_user.GetShellWindow.restype = w.HWND
_user.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
_shell.SHGetFolderPathW.argtypes = (w.HWND, c.c_int, w.HANDLE, w.DWORD, w.LPWSTR)
_kernel.GetProcessTimes.argtypes = (w.HANDLE, *([c.POINTER(w.FILETIME)] * 4))
_kernel.GetProcessTimes.restype = w.BOOL
_kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
_kernel.WaitForSingleObject.restype = w.DWORD
_DENIED = "无法确认独立启动，请从资源管理器重新打开维护工具。"


def _known(folder):
    buf = c.create_unicode_buffer(260)
    # Do not create or redirect folders based on inherited environment variables.
    if _shell.SHGetFolderPathW(None, folder | 0x4000, None, 0, buf) or not Path(buf.value).is_absolute():
        raise ValueError
    return Path(buf.value)


def _parents():
    snap = _kernel.CreateToolhelp32Snapshot(2, 0)
    if snap in (None, _INVALID):
        raise ValueError
    try:
        proc = _Process()
        proc.dwSize = c.sizeof(proc)
        rows = {}
        found = _kernel.Process32FirstW(snap, c.byref(proc))
        while found:
            if proc.th32ProcessID in rows:
                raise ValueError
            rows[proc.th32ProcessID] = (proc.th32ParentProcessID, proc.szExeFile.casefold())
            found = _kernel.Process32NextW(snap, c.byref(proc))
        if c.get_last_error() != 18:
            raise ValueError
        return rows
    finally:
        if not _kernel.CloseHandle(snap):
            raise ValueError


def _image(pid):
    # QUERY_LIMITED_INFORMATION | SYNCHRONIZE. Never read another process's arguments.
    handle = _kernel.OpenProcess(0x101000, False, pid)
    if not handle:
        raise ValueError
    try:
        path = c.create_unicode_buffer(32768)
        size = w.DWORD(len(path))
        birth, end, system, user = (w.FILETIME() for _ in range(4))
        if (
            not _kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(size))
            or not _kernel.GetProcessTimes(
                handle, c.byref(birth), c.byref(end), c.byref(system), c.byref(user)
            )
            or _kernel.WaitForSingleObject(handle, 0) != 258
        ):
            raise ValueError
        return Path(path.value), (birth.dwHighDateTime << 32) | birth.dwLowDateTime
    finally:
        if not _kernel.CloseHandle(handle):
            raise ValueError


def _observe():
    shell = _user.GetShellWindow()
    desktop = w.DWORD()
    if not shell or not _user.GetWindowThreadProcessId(shell, c.byref(desktop)) or not desktop.value:
        raise ValueError
    rows = _parents()
    chain = []
    pid = os.getpid()
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        parent, name = rows[pid]
        path, birth = _image(pid)
        if not birth or path.name.casefold() != name or (chain and birth >= chain[-1][3]):
            raise ValueError
        chain.append((pid, parent, path, birth))
        if pid == desktop.value:
            return chain
        pid = parent
    raise ValueError


def _git_shells(programs):
    roots = {programs / "Git"}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GitForWindows") as key:
            value, kind = winreg.QueryValueEx(key, "InstallPath")
        if kind == winreg.REG_SZ:
            root = Path(value)
            if root.is_absolute() and re.fullmatch("[a-zA-Z]:", root.drive) and ".." not in root.parts:
                roots.add(root)
    except OSError:
        pass
    return {
        root / name
        for root in roots
        for name in (
            "bin/bash.exe",
            "usr/bin/bash.exe",
            "usr/bin/sh.exe",
            "usr/bin/mintty.exe",
            "git-bash.exe",
        )
    }


def _trusted(images):
    win, local, programs = _known(0x24), _known(0x1C), _known(0x26)
    if images[-1] != win / "explorer.exe" or images[0] != Path(sys.executable):
        return False
    if images[0] not in (
        local / "Programs/Python/Python312/python.exe",
        programs / "Python312/python.exe",
        win.parent / "Python312/python.exe",
    ):
        return False
    middle = images[1:-1]
    if middle and middle[0] in (win / "py.exe", local / "Programs/Python/Launcher/py.exe"):
        middle = middle[1:]
    approved = {
        win / "System32/cmd.exe",
        win / "System32/WindowsPowerShell/v1.0/powershell.exe",
        programs / "PowerShell/7/pwsh.exe",
        programs / "nodejs/node.exe",
        *_git_shells(programs),
    }
    if (
        middle
        and middle[-1].parent.parent == programs / "WindowsApps"
        and (
            middle[-1].name.casefold() == "windowsterminal.exe"
            and re.fullmatch(
                r"Microsoft\.WindowsTerminal_\d+\.\d+\.\d+\.\d+_(x64|arm64|x86)__8wekyb3d8bbwe",
                middle[-1].parent.name,
                re.I,
            )
        )
    ):
        middle = middle[:-1]
    return bool(middle) and all(path in approved for path in middle)


def ensure_independent() -> None:
    """Require two identical live parent chains ending at the actual interactive shell."""
    try:
        observed = _observe()
        if _trusted([entry[2] for entry in observed]) and _observe() == observed:
            return
    except (OSError, KeyError, ValueError, c.ArgumentError):
        pass
    raise ValueError(_DENIED)
