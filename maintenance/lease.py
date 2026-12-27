"""Exclusive Windows maintenance lease inherited by the writing installer."""

import _winapi
import ctypes
import signal
import stat
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w

_guard = threading.RLock()
_handles = set()
_invalid = "锁文件异常或其他维护程序正在运行，请保留现场并等待。"
_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
_kernel.CreateFileW.restype = w.HANDLE
_kernel.GetFileType.argtypes = (w.HANDLE,)
_kernel.GetFileType.restype = w.DWORD
_kernel.CreateMutexW.argtypes = (w.LPVOID, w.BOOL, w.LPCWSTR)
_kernel.CreateMutexW.restype = w.HANDLE


@contextmanager
def foreground(home):
    """One interactive operator per profile. No file, ownership wait or inherited handle."""
    from inventory import ident

    volume, index = ident(home)
    name = rf"Global\OrcaBridgeMaintenance-{volume:x}-{index:x}"
    ctypes.set_last_error(0)
    handle = _kernel.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        raise ValueError("无法确认独立维护窗口的唯一性。")
    try:
        if error:
            raise ValueError("另一个维护窗口正在等待或操作，请先核实。")
        yield
    finally:
        _winapi.CloseHandle(handle)


class _FileInfo(ctypes.Structure):
    _fields_ = [
        ("attributes", w.DWORD),
        ("creation", w.FILETIME),
        ("access", w.FILETIME),
        ("write", w.FILETIME),
        ("volume", w.DWORD),
        ("size_high", w.DWORD),
        ("size_low", w.DWORD),
        ("links", w.DWORD),
        ("index_high", w.DWORD),
        ("index_low", w.DWORD),
    ]


_kernel.GetFileInformationByHandle.argtypes = (w.HANDLE, ctypes.POINTER(_FileInfo))
_kernel.GetFileInformationByHandle.restype = w.BOOL
_kernel.GetFileInformationByHandleEx.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
_kernel.GetFileInformationByHandleEx.restype = w.BOOL


def _empty_stream(handle):
    # FileStreamInfo is queried through the exclusive handle, never through a second open.
    data = ctypes.create_string_buffer(1024)
    if not _kernel.GetFileInformationByHandleEx(handle, 7, data, len(data)):
        return False
    name = "::$DATA".encode("utf-16-le")
    return (
        w.DWORD.from_buffer(data).value == 0
        and w.DWORD.from_buffer(data, 4).value == len(name)
        and ctypes.c_longlong.from_buffer(data, 8).value == 0
        and data[24 : 24 + len(name)] == name
    )


def _open(path):
    # Opening a reparse point itself prevents the final component from redirecting creation.
    if (
        not path.is_absolute()
        or len(path.drive) != 2
        or not path.drive.endswith(":")
        or len(path.parts) < 2
        or any(part.endswith((" ", ".")) or ":" in part for part in path.parts[1:])
        or path.is_reserved()
        or _kernel.GetDriveTypeW(path.anchor) != 3
    ):
        raise ValueError(_invalid)
    for parent in reversed(path.parents):
        node = parent.lstat()
        if not stat.S_ISDIR(node.st_mode) or node.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(_invalid)
    # GENERIC_READ | GENERIC_WRITE, share mode 0, OPEN_ALWAYS, FILE_FLAG_OPEN_REPARSE_POINT.
    handle = _kernel.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        raise ValueError(_invalid)
    try:
        info = _FileInfo()
        if (
            _kernel.GetFileType(handle) != 1
            or not _kernel.GetFileInformationByHandle(handle, ctypes.byref(info))
            or info.attributes & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT)
            or info.links != 1
            or info.size_high
            or info.size_low
            or not _empty_stream(handle)
        ):
            raise ValueError(_invalid)
        return handle
    except BaseException:
        _winapi.CloseHandle(handle)
        raise


@contextmanager
def hold(path):
    """Keep a lease until the context and every inherited writer have finished."""
    with _guard:
        try:
            handle = _open(path)
        except OSError:
            raise ValueError(_invalid) from None
        _handles.add(handle)
    try:
        yield
    finally:
        with _guard:
            _handles.remove(handle)
            _winapi.CloseHandle(handle)


def _start(cmd, cwd, env, require_lock):
    # Only the temporary duplicates are inheritable. The kernel keeps the exclusive
    # open alive after an abrupt launcher exit, until the writer itself exits.
    with _guard, ExitStack() as stack:
        if require_lock and not _handles:
            raise ValueError(_invalid)
        owner = _winapi.GetCurrentProcess()
        copies = []
        for handle in _handles:
            dup = _winapi.DuplicateHandle(owner, handle, owner, 0, True, _winapi.DUPLICATE_SAME_ACCESS)
            stack.callback(_winapi.CloseHandle, dup)
            copies.append(dup)
        startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": copies})
        return subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            startupinfo=startup,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )


def _notice():
    # A closed console must not turn a warning into an early return or a rollback.
    try:
        print("候选程序正在写入，等待安全退出。请勿强制关闭。", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def run_writer(cmd, *, cwd, env, warn_after=90, require_lock=True):
    """Run an isolated child without interrupting file updates."""
    pending = False

    def interrupted(*_):
        nonlocal pending
        pending = True

    with ExitStack() as stack:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGBREAK):
                previous = signal.signal(sig, interrupted)
                stack.callback(signal.signal, sig, previous)
        process = _start(cmd, cwd, env, require_lock)
        deadline = time.monotonic() + warn_after
        while True:
            try:
                code = process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                if pending or time.monotonic() >= deadline:
                    _notice()
                    pending = False
                    deadline = time.monotonic() + 90
            except KeyboardInterrupt:
                _notice()
            else:
                if pending:
                    _notice()
                return code
