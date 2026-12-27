"""Appended to the fixed Windows gate. Keep this module stdlib-only and namespaced."""

import contextlib as _slot_ctx
import ctypes as _slot_c
import hashlib as _slot_hash
import io as _slot_io
import json as _slot_json
import msvcrt as _slot_msvcrt
import os as _slot_os
import re as _slot_re
import stat as _slot_stat
import sys as _slot_sys
import uuid as _slot_uuid
from ctypes import wintypes as _slot_w
from pathlib import Path as _SlotPath


def _slot_require(ok):
    if not ok:
        raise ValueError("版本指针、会话绑定或运行文件核对失败。")


def _slot_digest(raw):
    return _slot_hash.sha256(raw).hexdigest()


def _slot_pin(pin):
    return isinstance(pin, str) and _slot_re.fullmatch("[0-9a-f]{64}", pin)


def _slot_dir(folder):
    _slot_require(
        folder.is_absolute()
        and ".." not in folder.parts
        and _slot_re.fullmatch("[a-zA-Z]:", folder.drive)
        and _slot_c.windll.kernel32.GetDriveTypeW(folder.anchor) == 3
    )
    for path in (*reversed(folder.parents), folder):
        node = path.lstat()
        _slot_require(_slot_stat.S_ISDIR(node.st_mode) and not node.st_file_attributes & 0x400)
    return node.st_dev, node.st_ino


def _slot_file(path, limit):
    node = path.lstat()
    _slot_require(
        _slot_stat.S_ISREG(node.st_mode)
        and not node.st_file_attributes & 0x400
        and node.st_nlink == 1
        and 0 < node.st_size <= limit
    )
    return node


def _slot_read(path, limit=2 * 1024 * 1024):
    identity = _slot_dir(path.parent)
    before = _slot_file(path, limit)
    with path.open("rb") as file:
        opened = _slot_os.fstat(file.fileno())
        if not _slot_os.path.samestat(before, opened):
            # A pointer may have been atomically replaced just before open().
            # Recheck while the file is held without FILE_SHARE_DELETE.
            before = _slot_file(path, limit)
            _slot_require(_slot_os.path.samestat(before, opened))
        # FileStreamInfo is checked against the same handle as the actual read.
        query = _slot_c.WinDLL("kernel32").GetFileInformationByHandleEx
        query.argtypes = [_slot_w.HANDLE, _slot_c.c_int, _slot_w.LPVOID, _slot_w.DWORD]
        info = _slot_c.create_string_buffer(512)
        stream = "::$DATA".encode("utf-16-le")
        _slot_require(
            query(_slot_msvcrt.get_osfhandle(file.fileno()), 7, info, len(info))
            and _slot_w.DWORD.from_buffer(info).value == 0
            and _slot_w.DWORD.from_buffer(info, 4).value == len(stream)
            and info[24 : 24 + len(stream)] == stream
        )
        data = file.read(limit + 1)
        after = _slot_os.fstat(file.fileno())
        _slot_require(
            before.st_size == len(data) == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
            and after.st_nlink == 1
        )
    _slot_require(_slot_dir(path.parent) == identity)
    return data


class _SlotBlob(_slot_c.Structure):
    _fields_ = [("size", _slot_w.DWORD), ("buf", _slot_c.c_void_p)]


def _slot_dpapi(data, protect):
    api = _slot_c.WinDLL("crypt32", use_last_error=True)
    free = _slot_c.WinDLL("kernel32").LocalFree
    free.argtypes = [_slot_c.c_void_p]
    free.restype = _slot_c.c_void_p
    call = api.CryptProtectData if protect else api.CryptUnprotectData
    ptr = _slot_c.c_void_p
    blob = _slot_c.POINTER(_SlotBlob)
    call.argtypes = [blob, ptr, ptr, ptr, ptr, _slot_w.DWORD, blob]
    call.restype = _slot_w.BOOL
    buf = _slot_c.create_string_buffer(data)
    src = _SlotBlob(len(data), _slot_c.addressof(buf))
    result = _SlotBlob()
    _slot_require(call(_slot_c.byref(src), None, None, None, None, 1, _slot_c.byref(result)))
    try:
        return _slot_c.string_at(result.buf, result.size)
    finally:
        _slot_c.memset(result.buf, 0, result.size)
        free(result.buf)


def _slot_parse(data):
    def strict(pairs):
        record = dict(pairs)
        _slot_require(len(record) == len(pairs))
        return record

    return _slot_json.loads(data.decode("utf-8"), object_pairs_hook=strict)


def slot_base():
    return {"version": "1.1.0", "sha256": ""}


def _slot_version(release):
    _slot_require(isinstance(release, dict) and release.keys() == {"version", "sha256"})
    version = release["version"]
    _slot_require(
        isinstance(version, str)
        and _slot_re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version)
    )
    number = tuple(map(int, version.split(".")))
    _slot_require(release == slot_base() or (number > (1, 1, 0) and _slot_pin(release["sha256"])))
    return number


def _slot_check(state):
    _slot_require(
        isinstance(state, dict)
        and state.keys() == {"schema", "anchor", "active", "history"}
        and type(state["schema"]) is int
        and state["schema"] == 1
        and _slot_pin(state["anchor"])
        and isinstance(state["history"], list)
    )
    chain = [*state["history"], state["active"]]
    _slot_require(chain[0] == slot_base())
    versions = [_slot_version(item) for item in chain]
    _slot_require(all(a < b for a, b in zip(versions, versions[1:])))


def slot_validate(runtime, state):
    _slot_check(state)
    _slot_require(state["anchor"] == _slot_digest(_slot_read(runtime / "profile_gate.py")))
    return state


def slot_pack(state):
    _slot_check(state)
    wire = _slot_dpapi(_slot_json.dumps(state, separators=(",", ":")).encode(), True)
    _slot_require(len(wire) <= 262144)
    return wire


def slot_state(runtime):
    anchor = _slot_digest(_slot_read(runtime / "profile_gate.py"))
    online = runtime / "runtime/online-v1"
    try:
        _slot_dir(online)
        wire = _slot_read(online / "active.dpapi", 262144)
    except FileNotFoundError:
        return {"schema": 1, "anchor": anchor, "active": slot_base(), "history": []}
    state = _slot_parse(_slot_dpapi(wire, False))
    _slot_check(state)
    _slot_require(state["anchor"] == anchor)
    return state


def slot_bytes(runtime, release):
    _slot_version(release)
    if release == slot_base():
        return None
    data = _slot_read(runtime / "runtime/online-v1/versions" / release["sha256"] / "profile_gate.py")
    _slot_require(_slot_digest(data) == release["sha256"])
    return data


@_slot_ctx.contextmanager
def _slot_lock(name):
    api = _slot_c.WinDLL("kernel32", use_last_error=True)
    api.CreateMutexW.argtypes = [_slot_w.LPVOID, _slot_w.BOOL, _slot_w.LPCWSTR]
    api.CreateMutexW.restype = _slot_w.HANDLE
    api.WaitForSingleObject.argtypes = [_slot_w.HANDLE, _slot_w.DWORD]
    api.WaitForSingleObject.restype = _slot_w.DWORD
    api.ReleaseMutex.argtypes = api.CloseHandle.argtypes = [_slot_w.HANDLE]
    handle = api.CreateMutexW(None, False, "Global\\OrcaBridgeSlot-" + name)
    _slot_require(handle)
    try:
        # WAIT_ABANDONED is safe: the first writer publishes by atomic rename.
        _slot_require(api.WaitForSingleObject(handle, 350) in (0, 0x80))
        try:
            yield
        finally:
            api.ReleaseMutex(handle)
    finally:
        api.CloseHandle(handle)


def _slot_session(runtime, session):
    _slot_require(isinstance(session, str) and 0 < len(session) <= 4096)
    key = _slot_digest(session.encode())
    volume, index = _slot_dir(runtime / "runtime")
    with _slot_lock(f"{volume:x}-{index:x}-{key}"):
        state = slot_state(runtime)
        folder = runtime / "runtime/online-v1/sessions"
        for path in (folder.parent, folder):
            path.mkdir(exist_ok=True)
            _slot_dir(path)
        target = folder / (key + ".dpapi")
        try:
            wire = _slot_read(target, 4096)
        except FileNotFoundError:
            raw = slot_bytes(runtime, state["active"])
            binding = {"session": key, "anchor": state["anchor"], "release": state["active"]}
            wire = _slot_dpapi(_slot_json.dumps(binding).encode(), True)
            _slot_require(len(wire) <= 4096)
            temp = folder / (_slot_uuid.uuid4().hex + ".pending")
            created = temp.open("xb")
            try:
                with created:
                    created.write(wire)
                    created.flush()
                    _slot_os.fsync(created.fileno())
                temp.rename(target)
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
            return state["active"], raw
        saved = _slot_parse(_slot_dpapi(wire, False))
        _slot_require(
            isinstance(saved, dict)
            and saved.keys() == {"session", "anchor", "release"}
            and saved["session"] == key
            and saved["anchor"] == state["anchor"]
        )
        return saved["release"], slot_bytes(runtime, saved["release"])


def slot_select(runtime, session):
    return slot_state(runtime)["active"] if session is None else _slot_session(runtime, session)[0]


def slot_entry():
    args = _slot_sys.argv[1:]
    if args == ["resolve"]:
        globals()["run"]()
        return
    hook = args == ["hook"]
    try:
        root = _SlotPath(__file__).absolute().parent
        env = _slot_os.environ
        _slot_require(_slot_parse(_slot_read(root / "policy.json", 4096)) == {"mode": "observe"})
        _slot_require(env.get("ORCA_STRUCTURED_SESSION") == "1" and env.get("ORCA_AGENT_SESSION_ID"))
        if not hook:
            _slot_require(
                len(args) == 2
                and args[0] == "decide"
                and _slot_re.fullmatch(r"structworker_[0-9a-fA-F-]{36}", env.get("ORCA_TERMINAL_HANDLE", ""))
            )
            _, raw = _slot_session(root, env["ORCA_AGENT_SESSION_ID"])
        else:
            raw = slot_bytes(root, slot_select(root, None))
        # The fixed facade owns the reply even if a future module prints "local".
        with _slot_ctx.redirect_stdout(_slot_io.StringIO()), _slot_ctx.redirect_stderr(_slot_io.StringIO()):
            if raw is None:
                globals()["run"]()
            else:
                exec(compile(raw, __file__, "exec"), {"__name__": "__main__", "__file__": __file__})
    except (Exception, SystemExit):
        pass
    print("{}" if hook else "full")


if __name__ == "__main__":
    slot_entry()
