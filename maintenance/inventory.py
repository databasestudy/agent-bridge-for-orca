"""Local Windows LIVE-P inventory. No writes or code execution in the source."""

import _winapi
import copy
import ctypes as c
import hashlib
import os
import stat
from ctypes import wintypes as w
from pathlib import Path, PureWindowsPath


def ident(path):
    if not path.is_absolute() or ".." in path.parts or path.resolve() != path:
        raise ValueError("invalid root")
    for p in (*reversed(path.parents), path):
        st = p.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_file_attributes & 0x400:
            raise ValueError("unsafe directory")
    return st.st_dev, st.st_ino


class Stream(c.Structure):
    _fields_ = [("size", c.c_longlong), ("name", w.WCHAR * 296)]


kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.FindFirstStreamW.argtypes = [w.LPCWSTR, c.c_int, c.POINTER(Stream), w.DWORD]
kernel.FindFirstStreamW.restype = w.HANDLE
kernel.FindNextStreamW.argtypes = [w.HANDLE, c.POINTER(Stream)]
kernel.FindNextStreamW.restype = w.BOOL
kernel.FindClose.argtypes = [w.HANDLE]


def check_storage(p, is_directory):
    buf = Stream()
    handle = kernel.FindFirstStreamW(str(p), 0, c.byref(buf), 0)
    if handle == c.c_void_p(-1).value:
        err = c.get_last_error()
        if is_directory and err == 38:
            return
        raise OSError("cannot enumerate streams", err)
    try:
        if buf.name != "::$DATA" or kernel.FindNextStreamW(handle, c.byref(buf)):
            raise ValueError("additional stream")
        if c.get_last_error() != 38:
            raise OSError("cannot complete stream enumeration")
    finally:
        kernel.FindClose(handle)


def tree(folder):
    identity = ident(folder)
    check_storage(folder, True)
    result = {}

    def walk(base):
        for p in sorted(base.iterdir()):
            s = p.lstat()
            if s.st_file_attributes & 0x400 or stat.S_ISLNK(s.st_mode):
                raise ValueError("link")
            key = p.relative_to(folder).as_posix()
            is_dir = stat.S_ISDIR(s.st_mode)
            check_storage(p, is_dir)
            if is_dir:
                result[key + "/"] = None
                walk(p)
            elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                with p.open("rb") as f:
                    result[key] = hashlib.file_digest(f, "sha256").hexdigest()
            else:
                raise ValueError("unexpected type or hard link")

    walk(folder)
    if ident(folder) != identity:
        raise ValueError("directory changed")
    return result


DIRS = (
    ".agents/skills",
    ".agents/.orca-skill-digests",
    ".codex/rules",
    ".codex/skills",
    ".codex/worker-launcher",
    ".gemini/config/plugins/personal-guardrails",
)
LINKS = ".gemini/config/skills"
FILES = (
    ".agents/.skill-lock.json",
    ".codex/config.toml",
    ".codex/AGENTS.md",
    ".codex/hooks.json",
    ".codex/local-worker.config.toml",
    ".gemini/antigravity-cli/settings.json",
    ".gemini/config/config.json",
    ".gemini/config/hooks.json",
)
REQUIRED = (
    ".codex/worker-launcher/launcher-v2.exe",
    ".codex/worker-launcher/policy.json",
    ".agents/skills/orca-codex-orchestrator/SKILL.md",
)
ABSENT = [
    ".codex/orca-agent-bridge",
    ".gemini/config/plugins/orca-agent-bridge",
    ".gemini/config/plugins/personal-workflow",
    ".orca-agent-bridge",
    ".orca-agent-bridge/installed.json",
    ".codex/skills/orca-review",
    ".codex/skills/orca-worker",
    ".codex/skills/orca-codex-orchestrator",
    ".agents/skills/orca-worker",
    ".agents/skills/orca-review",
    "AGENTS.md",
    ".gemini/GEMINI.md",
    ".gemini/antigravity-cli/hooks.json",
    ".gemini/config/rules",
    ".codex/worker-launcher/DEGRADED.txt",
]


def read_plain(p):
    ident(p.parent)
    s = p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_file_attributes & 0x400 or s.st_nlink != 1:
        raise ValueError("expected ordinary single-link file")
    check_storage(p, False)
    with p.open("rb") as f:
        if not os.path.samestat(s, os.fstat(f.fileno())):
            raise ValueError("file changed")
        b = f.read()
    after = p.lstat()
    if not os.path.samestat(s, after) or (s.st_mtime_ns, s.st_size) != (after.st_mtime_ns, len(b)):
        raise ValueError("unstable read")
    return b


def capture(h, ui, source=None):
    base = ident(h)
    original = source or h
    for k in ABSENT:
        if os.path.lexists(h / k):
            raise ValueError("originally absent target occupied")
    files = {k: read_plain(h / k) for k in FILES}
    dirs = [*DIRS, LINKS]
    for d in DIRS:
        for name, digest in tree(h / d).items():
            key = d + "/" + name.rstrip("/")
            if digest is None:
                dirs.append(key)
            else:
                files[key] = read_plain(h / key)
                if hashlib.sha256(files[key]).hexdigest() != digest:
                    raise ValueError("changed file")
    if not set(REQUIRED) <= set(files):
        raise ValueError("missing legacy files")
    links = {}
    folder = h / LINKS
    ident(folder)
    check_storage(folder, True)
    for link in sorted(folder.iterdir()):
        target = ".agents/skills/" + link.name
        if (
            not link.is_junction()
            or link.is_symlink()
            or target not in dirs
            or link.resolve(strict=True) != h / target
            or not link.samefile(h / target)
        ):
            raise ValueError("unrecognized skills junction")
        ident(h / target)
        links[LINKS + "/" + link.name] = target
    if ident(h) != base:
        raise ValueError("unstable source")
    return {
        "schema": 1,
        "home": str(original),
        "ui": copy.deepcopy(ui),
        "files": files,
        "dirs": sorted(dirs),
        "links": links,
        "absent": ABSENT.copy(),
    }


def safe_key(k):
    if not isinstance(k, str) or not k or any(c in k for c in '<>:"\\|?*') or any(ord(c) < 32 for c in k):
        raise ValueError("unsafe name")
    for part in k.split("/"):
        if not part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved():
            raise ValueError("invalid path part")


def plan(data):
    if (
        set(data) != {"schema", "home", "ui", "files", "links", "absent", "dirs"}
        or data["schema"] != 1
        or data["absent"] != ABSENT
    ):
        raise ValueError("incorrect inventory")
    names = [*data["files"], *data["dirs"], *data["links"]]
    for key in names:
        safe_key(key)
    if (
        len({k.casefold() for k in names}) != len(names)
        or not {*FILES, *REQUIRED} <= set(data["files"])
        or not {*DIRS, LINKS} <= set(data["dirs"])
    ):
        raise ValueError("incomplete or duplicate inventory")
    folders = set(data["dirs"])
    for key, val in data["links"].items():
        if (
            key.rpartition("/")[0] != LINKS
            or val != ".agents/skills/" + key.rsplit("/", 1)[1]
            or val not in folders
        ):
            raise ValueError("invalid junction")
    for key in (*data["dirs"], *data["files"]):
        if key in FILES and key in data["files"]:
            continue
        if key in (*DIRS, LINKS) and key in folders:
            continue
        if key.rpartition("/")[0] not in folders or not any(key.startswith(d + "/") for d in DIRS):
            raise ValueError("outside inventory")
    for key in names:
        if any(
            key.casefold() == p.casefold() or key.casefold().startswith(p.casefold() + "/") for p in ABSENT
        ):
            raise ValueError("expected absent")
        while "/" in key:
            key = key.rsplit("/", 1)[0]
            folders.add(key)
    return folders


def verify_copy(dest, data):
    folders = plan(data)
    ident(dest)
    from vault import is_private

    if not is_private(dest):
        raise ValueError("scratch ACL")
    expected = folders | set(data["files"]) | set(data["links"])
    found = set()
    for folder in ["", *sorted(folders)]:
        ident(dest / folder)
        for p in (dest / folder).iterdir():
            found.add(p.relative_to(dest).as_posix())
    if found != expected:
        raise ValueError("unexpected or missing path")
    recovered = capture(dest, data["ui"], Path(data["home"]))
    if recovered != data:
        raise ValueError("changed after restore")
    return recovered


def restore_copy(dest, data):
    folders = plan(data)
    from vault import private_dir

    if dest.name != "verify-copy" or os.path.lexists(dest):
        raise ValueError("invalid restore location")
    identity = private_dir(dest)
    for folder in sorted(folders):
        d = dest / folder
        ident(d.parent)
        d.mkdir()
    for key, buf in data["files"].items():
        out = dest / key
        ident(out.parent)
        with out.open("xb") as f:
            f.write(buf)
    for key, target in data["links"].items():
        ident((dest / key).parent)
        ident(dest / target)
        _winapi.CreateJunction(str(dest / target), str(dest / key))
    if ident(dest) != identity:
        raise ValueError("destination changed")
    return verify_copy(dest, data)
