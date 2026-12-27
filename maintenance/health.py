"""Read-only inspection of daily Bridge files. No host, CLI or plugin execution."""

import ctypes
import hashlib
import os
import re
import stat
import sys
from pathlib import Path

import candidate
import inventory
import personal

TOOLS = {
    "orca": "Orca",
    "codex": "Codex CLI",
    "agy": "Antigravity CLI",
    "python": "Python",
    "node": "Node.js",
}
VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}(?:-[A-Za-z0-9.-]{1,30})?")
SHA = re.compile(r"[0-9a-f]{64}")
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError)


def _artifact(path):
    # Read-only external dependency. Conda may hard-link python.exe to its package
    # cache. Never allow reparse points; managed Bridge files remain single-link.
    candidate._plain(path.parent)
    node = path.lstat()
    if not stat.S_ISREG(node.st_mode) or node.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError
    return path


def _path_file(name):
    # Never accept a tool in the current directory, a UNC share or a PATH alias.
    for item in os.get_exec_path():
        path = Path(item.strip('"')) / name
        if path.is_absolute() and re.fullmatch("[A-Za-z]:", path.drive):
            try:
                return _artifact(path)
            except FileNotFoundError:
                continue
    raise FileNotFoundError


def _files(tool):
    if tool == "orca":
        cli = Path.home() / "AppData/Local/Programs/orca/resources/bin/orca.exe"
        if not os.path.lexists(cli):
            cli = Path(os.environ["ProgramFiles"]) / "Orca/resources/bin/orca.exe"
        _artifact(cli)
        app = cli.parent.parent / "app.asar"
        return [cli, app] if os.path.lexists(app) else [cli]
    if tool == "agy":
        return [_path_file("agy.exe")]
    if tool == "python":
        exe = Path(sys.executable)
        dll = exe.with_name(f"python{sys.version_info.major}{sys.version_info.minor}.dll")
        return list(dict.fromkeys([exe, dll, _path_file("python.exe")]))
    if tool == "node":
        return [Path(os.environ["ProgramFiles"]) / "nodejs/node.exe"]
    # Match the three npm layouts supported by the pinned Windows x64 candidate.
    pkg = _path_file("codex.cmd").parent / "node_modules/@openai/codex"
    for root in (pkg / "node_modules/@openai/codex-win32-x64", pkg.parent / "codex-win32-x64", pkg):
        for name in ("vendor/x86_64-pc-windows-msvc/bin", "vendor/x86_64-pc-windows-msvc/codex", "bin"):
            try:
                native = candidate._plain(root / name / "codex.exe", False)
                return [native, pkg / "bin/codex.js", pkg / "package.json"]
            except FileNotFoundError:
                continue
    raise FileNotFoundError


def _version(exe):
    """Read a numeric PE file version as data. Some CLIs (e.g. agy) ship without one."""
    api = ctypes.WinDLL("version", winmode=0x800)
    size = api.GetFileVersionInfoSizeW(str(exe), None)
    if not size:
        return ""
    if not 0 < size <= 1024 * 1024:
        raise ValueError
    raw = ctypes.create_string_buffer(size)
    ptr, length = ctypes.POINTER(ctypes.c_uint32)(), ctypes.c_uint()
    if (
        not api.GetFileVersionInfoW(str(exe), 0, size, raw)
        or not api.VerQueryValueW(raw, "\\", ctypes.byref(ptr), ctypes.byref(length))
        or length.value < 16
        or ptr[0] != 0xFEEF04BD
    ):
        raise ValueError
    return f"{ptr[2] >> 16}.{ptr[2] & 65535}.{ptr[3] >> 16}.{ptr[3] & 65535}"


def _fingerprint(tool, files):
    material, locations = hashlib.sha256(), hashlib.sha256()
    version = ""
    for index, filename in enumerate(files):
        path = _artifact(filename)
        before = path.stat()
        if not before.st_size:
            raise ValueError
        if not index:
            version = _version(path)
        if tool == "codex" and path.name == "package.json":
            if before.st_size > 65536:
                raise ValueError
            doc = personal.strict(inventory.read_plain(path))
            version = doc["version"]
            if doc["name"] != "@openai/codex" or not VERSION.fullmatch(version):
                raise ValueError
        with path.open("rb") as handle:
            if not os.path.samestat(before, os.fstat(handle.fileno())):
                raise ValueError
            material.update(hashlib.file_digest(handle, "sha256").digest())
        after = _artifact(path).stat()
        if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size,
            after.st_mtime_ns,
        ):
            raise ValueError
        locations.update(str(path).casefold().encode("utf8") + b"\0")
    if not files:
        raise ValueError
    return {"version": version, "sha256": material.hexdigest(), "location": locations.hexdigest()}


def snapshot(paths=None):
    """No paths, command lines, untrusted version text or account data in the record."""
    result = {}
    for key in TOOLS:
        try:
            result[key] = _fingerprint(key, _files(key) if paths is None else paths[key])
        except ERRORS:
            result[key] = None
    return result


def complete(baseline):
    try:
        return (
            isinstance(baseline, dict)
            and baseline.keys() == TOOLS.keys()
            and all(
                isinstance(row, dict)
                and set(row) == {"version", "sha256", "location"}
                and (row["version"] == "" or VERSION.fullmatch(row["version"]))
                and SHA.fullmatch(row["sha256"])
                and SHA.fullmatch(row["location"])
                for row in baseline.values()
            )
        )
    except ERRORS:
        return False


def _require(ok):
    if not ok:
        raise ValueError("health check failed")


def _sha(path):
    return hashlib.sha256(inventory.read_plain(path)).hexdigest()


def _receipt(home):
    import engine

    bid, _ = candidate._receipt(home)
    state = home / engine.STATE
    doc = personal.strict(inventory.read_plain(state / "installed.json"))
    _require(
        set(doc) == {"project", "format", "layer", "version", "runtime", "files"}
        and doc["project"] == "orca-agent-bridge"
        and type(doc["format"]) is int
        and doc["format"] == 1
        and doc["version"] == "0.1.0"
        and set(doc["files"]) == set(engine.TARGETS)
    )
    return state / "backup" / bid, doc["files"]


def _payload(home):
    """Only open known names, even if a receipt and its backup have both been replaced."""
    import engine

    backup, groups = _receipt(home)
    source = candidate._read_archive()
    coordinator = "skills/orca-codex-orchestrator/"
    plugin = {
        ".antigravity-plugin/plugin.json",
        "assets/logo.svg",
        "hooks.json",
        "hooks/pre_tool_use.py",
        "hooks/dispatch_guard.py",
    }
    plugin.update(name for name in source if name.startswith(coordinator))
    names = {
        "plugin": {key: key for key in plugin},
        "worker": {"SKILL.md": "skills/orca-worker/SKILL.md"},
        "review": {"SKILL.md": "skills/orca-review/SKILL.md"},
        "runtime": {
            "profile_gate.py": "runtime/profile_gate.py",
            "compat.py": "runtime/compat.py",
            "local-worker.config.toml": "runtime/local-worker.config.toml",
            "bridge_rules.py": coordinator + "scripts/bridge_rules.py",
            "binding.json": None,
            "launcher-v2.exe": None,
            "notify.exe": None,
        },
    }
    for group, expected in names.items():
        active = home / engine.TARGETS[group]
        saved = backup / group
        _require(groups[group].keys() == expected.keys())
        for name, src in expected.items():
            pin = groups[group][name]
            _require(_sha(active / name) == pin == _sha(saved / name))
            if src == candidate.GATE and pin in (candidate.GATE_SHA, candidate.BOOT_SHA):
                continue
            if src:
                _require(hashlib.sha256(source[src]).hexdigest() == pin)
        if group != "runtime":
            _require({n for n, sha in inventory.tree(active).items() if sha is not None} == expected.keys())
            continue
        # The fixed entry binds the exact policy bytes, including whitespace.
        _require(_sha(active / "policy.json") == _sha(saved / "policy.json"))
        for path in active.iterdir():
            if path.name not in expected and path.name != "policy.json":
                _require(path.name in {"logs", "runtime", "compat-cache"})
                inventory.ident(path)


def _entry(home, entry_sha):
    import engine

    _require(SHA.fullmatch(entry_sha))
    _require(inventory.tree(home / engine.LAUNCH) == {"launcher-v2.exe": entry_sha})


def _declarations(home):
    import engine

    engine.audit(home)
    flags = personal.strict(inventory.read_plain(home / personal.CONFIG))["plugins"]
    _require(flags["personal-workflow"]["enabled"] is True)
    if "orca-agent-bridge" in flags:
        _require(flags["orca-agent-bridge"]["enabled"] is True)
    engine.neighbors(home, flags)
    status = personal.strict(inventory.read_plain(home / personal.USER))["orca-status"]
    _require(
        isinstance(status, dict)
        and set(status) == {"PreInvocation", "PostInvocation", "Stop", "PreToolUse", "PostToolUse"}
    )
    _require(not any(key in str(status).casefold() for key in ("worker-start", "dispatch", "run_command")))
    for key in (engine.LINK, engine.SHARED, personal.OLD, ".gemini/antigravity-cli/hooks.json"):
        _require(not os.path.lexists(home / key))
    for key in (".agents/skills", ".codex/skills", inventory.LINKS):
        inventory.ident(home / key)
        for skill in ("orca-worker", "orca-review", "orca-codex-orchestrator"):
            if key != ".codex/skills" or skill == "orca-codex-orchestrator":
                _require(not os.path.lexists(home / key / skill))


def inspect(home, baseline, entry_sha, *, paths=None):
    """Compare a sealed baseline without refreshing it or invoking any installed code."""
    lines = []
    status = "ok"
    if not complete(baseline):
        lines.append("缺少完整的已验证版本基线。")
        status = "blocked"
    else:
        current = snapshot(paths)
        for key, label in TOOLS.items():
            if not current[key]:
                lines.append(f"{label} 文件缺失或无法可靠核对。")
                status = "blocked"
            elif current[key] != baseline[key]:
                lines.append(f"{label} 版本、程序文件或安装位置已变化。")
                if status == "ok":
                    status = "warning"
            else:
                lines.append(f"{label} 与记录一致。")
    checks = (
        ("固定入口", lambda: _entry(home, entry_sha)),
        ("安装清单、主控插件、Worker 与 Review 技能、observe 策略及降级标志", lambda: _payload(home)),
        ("派单 Hook 唯一性、个人保护与技能位置", lambda: _declarations(home)),
    )
    for label, check in checks:
        try:
            candidate._plain(home)
            check()
            lines.append(f"{label}核对通过。")
        except ERRORS:
            status = "blocked"
            lines.append(f"{label}核对失败。")
    if status != "ok":
        lines.append("暂停新派单，保留完整工具并复核兼容性。无法确认时保持停用，按维护记录核查恢复。")
    lines.append("Orca 设置、实际调用入口、技能与 Hook 加载、权限和真实派单均未验证。")
    return {"status": status, "lines": lines}
