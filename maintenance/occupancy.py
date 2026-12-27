"""Read-only Windows occupancy checks."""

import ctypes as c
import os
import stat
from collections.abc import Iterable
from ctypes import wintypes as w
from pathlib import Path


class Busy(ValueError):
    """A confirmed owner may exit normally. Other failures must abort the wait."""


class _IOStatus(c.Structure):
    _fields_ = [("status", c.c_void_p), ("information", c.c_size_t)]


_kernel = c.WinDLL("kernel32", use_last_error=True)
_nt = c.WinDLL("ntdll")
_kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
_kernel.CreateFileW.restype = w.HANDLE
_kernel.CloseHandle.argtypes = (w.HANDLE,)
_kernel.CloseHandle.restype = w.BOOL
_nt.NtQueryInformationFile.argtypes = (w.HANDLE, c.POINTER(_IOStatus), c.c_void_p, w.ULONG, c.c_int)
_nt.NtQueryInformationFile.restype = w.LONG
_INVALID = c.c_void_p(-1).value
_UNKNOWN = "无法核实文件或目录的使用状态，已停止。"


def _ident(path: Path) -> os.stat_result:
    if not path.is_absolute() or ".." in path.parts or path.anchor.startswith("\\\\"):
        raise ValueError(_UNKNOWN)
    for node in (*reversed(path.parents), path):
        st = node.lstat()
        if st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(_UNKNOWN)
    if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1):
        raise ValueError(_UNKNOWN)
    return st


def _check(path: Path) -> set[int]:
    before = _ident(path)
    # Read attributes only. Share read/write/delete and never follow a final reparse point.
    flags = 0x00200000 | (0x02000000 if stat.S_ISDIR(before.st_mode) else 0)
    handle = _kernel.CreateFileW(str(path), 0x80, 7, None, 3, flags, None)
    if handle in (None, _INVALID):
        raise ValueError(_UNKNOWN)
    try:
        ios = _IOStatus()
        buf = c.create_string_buffer(65536)
        # FileProcessIdsUsingFileInformation = ULONG count, then aligned ULONG_PTRs.
        if _nt.NtQueryInformationFile(handle, c.byref(ios), buf, len(buf), 47) != 0:
            raise ValueError(_UNKNOWN)
        count = w.ULONG.from_buffer(buf).value
        size = c.sizeof(c.c_size_t)
        if not (count + 1) * size <= ios.information <= len(buf):
            raise ValueError(_UNKNOWN)
        owners = (c.c_size_t * count).from_buffer(buf, size)
        if any(not 0 < pid <= 0xFFFFFFFF for pid in owners):
            raise ValueError(_UNKNOWN)
        if not os.path.samestat(before, _ident(path)):
            raise ValueError(_UNKNOWN)
        return set(owners) - {os.getpid()}
    finally:
        if not _kernel.CloseHandle(handle):
            raise ValueError(_UNKNOWN)


def _category(path: Path) -> str:
    parts = set(path.parts)
    if "skills" in parts or path.name == ".skill-lock.json":
        return "技能"
    if parts & {"worker-launcher", "orca-agent-bridge"}:
        return "启动器或运行组件"
    if "plugins" in parts or path.name == "hooks.json":
        return "插件或钩子"
    return "配置或维护文件"


def ensure_unused(paths: Iterable[Path]) -> None:
    """Check the exact existing paths, without enumerating any other content."""
    owners = set()
    targets = set()
    try:
        for path in paths:
            pids = _check(path)
            if pids:
                owners.update(pids)
                targets.add(_category(path))
    except OSError:
        raise ValueError(_UNKNOWN) from None
    if owners:
        # The PID list is a point-in-time sample. Only display known labels and
        # never expose account paths, arbitrary executable names or process IDs.
        rows = _snapshot()
        labels = {_OWNER_NAMES.get(rows.get(pid), "其他程序") for pid in owners}
        raise Busy(
            "检测到其他进程占用" + "、".join(sorted(targets)) + "，请检查" + "、".join(sorted(labels)) + "。"
        )


class _Process(c.Structure):
    # PROCESSENTRY32W (tlhelp32.h).
    _fields_ = [
        ("dwSize", w.DWORD),
        ("cntUsage", w.DWORD),
        ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", c.c_size_t),
        ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD),
        ("th32ParentProcessID", w.DWORD),
        ("pcPriClassBase", w.LONG),
        ("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * 260),
    ]


_kernel.CreateToolhelp32Snapshot.argtypes = (w.DWORD, w.DWORD)
_kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
for _step in (_kernel.Process32FirstW, _kernel.Process32NextW):
    _step.argtypes = (w.HANDLE, c.POINTER(_Process))
    _step.restype = w.BOOL
_kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
_kernel.OpenProcess.restype = w.HANDLE
_kernel.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
_kernel.QueryFullProcessImageNameW.restype = w.BOOL
_NO_SNAPSHOT = "无法核实宿主进程，已停止。"
_HOSTS = {
    "orca.exe": "Orca",
    "orca-terminal-host.exe": "Orca 后台终端",
    "launcher-v2.exe": "Bridge 启动器",
    "codex.exe": "Codex",
    "codex-code-mode-host.exe": "Codex 代码服务",
    "codex-computer-use-swift.exe": "Codex 桌面控制",
    "codex-app-server.exe": "Codex 后台服务",
    "agy.exe": "Antigravity CLI",
    "antigravity.exe": "Antigravity",
    "antigravity-cli.exe": "Antigravity CLI",
}
_OWNER_NAMES = {
    **_HOSTS,
    "chatgpt.exe": "ChatGPT.exe",
    "feishu.exe": "飞书",
    "lark.exe": "Lark",
    "code.exe": "VS Code",
    "explorer.exe": "资源管理器",
    "python.exe": "Python",
}


def _unavailable_image(pid):
    # Only a compatible Win32 failure *and* a second complete enumeration
    # without this PID count as an exit. An inaccessible or reused PID blocks.
    error = c.get_last_error()
    if error in (31, 87, 1168) and pid not in _snapshot():
        raise Busy("检测到 ChatGPT.exe 进程退出，等待重新核实。")
    raise ValueError(_NO_SNAPSHOT)


def _codex_desktop(pid: int) -> bool:
    # Desktop Codex and the unrelated ChatGPT app can have the same image name.
    h = _kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        _unavailable_image(pid)
    try:
        buf = c.create_unicode_buffer(32768)
        count = w.DWORD(len(buf))
        if not _kernel.QueryFullProcessImageNameW(h, 0, buf, c.byref(count)):
            _unavailable_image(pid)
        if not buf.value:
            raise ValueError(_NO_SNAPSHOT)
        name = Path(buf.value.casefold())
        if not name.is_absolute() or name.name != "chatgpt.exe":
            raise ValueError(_NO_SNAPSHOT)
        return any(part.startswith("openai.codex_") for part in name.parts) or "codex" in name.parts
    finally:
        if not _kernel.CloseHandle(h):
            raise ValueError(_NO_SNAPSHOT)


def _snapshot() -> dict[int, str]:
    # Inspect all processes, not just children of the desktop window: a daemon
    # may outlive it, or the maintenance shell may itself descend from Codex.
    snap = _kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snap in (None, _INVALID):
        raise ValueError(_NO_SNAPSHOT)
    try:
        p = _Process()
        p.dwSize = c.sizeof(p)
        found = _kernel.Process32FirstW(snap, c.byref(p))
        seen = {}
        while found:
            pid = p.th32ProcessID
            exe = p.szExeFile.casefold()
            if pid in seen or not exe:
                raise ValueError(_NO_SNAPSHOT)
            seen[pid] = exe
            found = _kernel.Process32NextW(snap, c.byref(p))
        if c.get_last_error() != 18 or os.getpid() not in seen:  # ERROR_NO_MORE_FILES
            raise ValueError(_NO_SNAPSHOT)
        return seen
    finally:
        if not _kernel.CloseHandle(snap):
            raise ValueError(_NO_SNAPSHOT)


def _check_processes():
    active = set()
    exited = ""
    for pid, exe in _snapshot().items():
        if exe in _HOSTS:
            active.add(_HOSTS[exe])
        elif exe == "chatgpt.exe":
            try:
                if _codex_desktop(pid):
                    active.add("Codex 桌面端")
            except Busy as exc:
                exited = str(exc)
    if active:
        raise Busy("、".join(sorted(active)) + "进程仍在运行。" + exited)
    if exited:
        raise Busy(exited)


_COORD = "orca-codex-orchestrator"
_TARGETS = (
    ".agents/skills",
    f".agents/skills/{_COORD}",
    f".agents/skills/{_COORD}/SKILL.md",
    ".agents/.skill-lock.json",
    ".codex/skills",
    ".codex/skills/orca-worker",
    ".codex/skills/orca-review",
    ".codex/skills/orca-worker/SKILL.md",
    ".codex/skills/orca-review/SKILL.md",
    ".codex/config.toml",
    ".codex/AGENTS.md",
    ".codex/hooks.json",
    ".codex/local-worker.config.toml",
    ".gemini/config/config.json",
    ".gemini/config/hooks.json",
    ".gemini/config/skills",
    ".gemini/antigravity-cli/settings.json",
    ".gemini/config/plugins",
    ".orca-agent-bridge",
    ".orca-agent-bridge/installed.json",
    ".gemini/config/plugins/orca-agent-bridge/skills/" + _COORD,
    f".gemini/config/plugins/orca-agent-bridge/skills/{_COORD}/SKILL.md",
    *(
        f".codex/{directory}{file}"
        for directory in ("worker-launcher", "orca-agent-bridge")
        for file in ("", "/launcher-v2.exe", "/policy.json", "/profile_gate.py", "/binding.json")
    ),
    *(
        f".gemini/config/plugins/{directory}{file}"
        for directory in ("personal-guardrails", "personal-workflow", "orca-agent-bridge")
        for file in (
            "",
            "/plugin.json",
            "/hooks",
            "/hooks.json",
            "/rules/AGENTS.md",
            "/hooks/captain_crew_guard.py",
            "/hooks/orca_subagent_route_guard.py",
            "/hooks/orca_dispatch_guard.py",
            "/hooks/dispatch_guard.py",
            "/hooks/pre_tool_use.py",
        )
    ),
)


def ensure_idle(home: Path) -> None:
    """Reject active hosts and filesystem users. This snapshot is not a queue check."""
    # Complete every probe before treating a busy result as safe to retry.
    busy = []
    try:
        try:
            _check_processes()
        except Busy as exc:
            busy.append(str(exc))
        if not stat.S_ISDIR(_ident(home).st_mode):
            raise ValueError(_UNKNOWN)
        targets = []
        for relative in _TARGETS:
            path = home / relative
            try:
                _ident(path)
            except FileNotFoundError:
                continue
            targets.append(path)
        link = home / ".gemini/config/skills" / _COORD
        try:
            link.lstat()
        except FileNotFoundError:
            pass
        else:
            shared = home / ".agents/skills" / _COORD
            if (
                not link.is_junction()
                or link.is_symlink()
                or link.resolve(strict=True) != shared
                or not link.samefile(shared)
            ):
                raise ValueError(_UNKNOWN)
        try:
            ensure_unused(targets)
        except Busy as exc:
            busy.append(str(exc))
        try:
            _check_processes()
        except Busy as exc:
            busy.append(str(exc))
        if busy:
            raise Busy("".join(dict.fromkeys(busy)))
    except OSError:
        raise ValueError(_UNKNOWN) from None
