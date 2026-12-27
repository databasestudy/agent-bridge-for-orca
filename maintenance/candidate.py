"""Offline Windows builds of the pinned base, routing fix and slot bootstrap."""

import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

# Only the short compatibility identifier belongs in the distribution.
COMMIT = "9f3a6b5"
# Exact pre-publication trees are accepted for existing recovery records only.
# The inert documentation changed. No installed payload or original pin changed.
RECOVERY_SOURCES = (
    "926bbdda71965955e01bc04c416b77536e3f3db642107bc97c2943e51d90849e",
    "d8b64d85acb6e998868adbf81d19f036332b82213eb250d540d2bd4b27a58c5d",
    "c96f4ae31a606cb566e521a91e5fc5560c8437d82f6db58dfc1f4e733613b3d5",
)
SOURCE = "f02e7b3dc3b2fa5889bb65d51c1f7794e712b1536b48c08a6ad10f7441ef0ee0"
ZIP = "422cbab4b90ccc937b2fa745853db116abacdeecfe7f46890f73e33eca8c0361"
ARCHIVE = "orca-agent-bridge-source.zip"
GATE = "runtime/profile_gate.py"
GATE_SHA = "796d39169595800e5800f6cd58d92c459ee79215556f8cb506ff5f70cc8cb2a3"
ROUTE_SHA = GATE_SHA
PATCHED = "6f5bb7f62381ab1e39281b384c067193d6fc6a16ec00679670145eaad3e9b7ca"
BOOT_SHA = "0acb73e22f8cbc8dd6979712423d4f12474d19f6e4778be5267c81da54ec8c20"
BOOT = "383f34eea3934131230dbbcfda8f000daac5c56b28f6f071ec32c4259c87ce4d"
PUBLIC_SOURCES = (SOURCE, PATCHED, BOOT)
SOURCES = (*RECOVERY_SOURCES, *PUBLIC_SOURCES)
OLD_LABEL = COMMIT + "+" + RECOVERY_SOURCES[1][:12]
RECOVERY_LABELS = (COMMIT, OLD_LABEL, COMMIT + "+" + RECOVERY_SOURCES[2][:12])
MENU_LABEL = COMMIT + "+" + SOURCE[:12]
LABEL = COMMIT + "+" + BOOT[:12]
LEGACY = {
    "all": {"legacy", "personal_hook", "shared", "coordinator"},
    "skills": {"shared", "coordinator"},
    "plugin": {"personal_hook", "shared"},
    "runtime": {"legacy"},
}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _plain(path, directory=True):
    _require(
        path.is_absolute()
        and ".." not in path.parts
        and re.fullmatch("[a-zA-Z]:", path.drive)
        and ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 3,
        "需要本地固定磁盘上的绝对路径",
    )
    for item in (*reversed(path.parents), path):
        node = item.lstat()
        _require(not node.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, "拒绝目录联接或链接")
        if directory or item != path:
            _require(stat.S_ISDIR(node.st_mode), "目录类型异常")
        else:
            _require(stat.S_ISREG(node.st_mode) and node.st_nlink == 1, "拒绝硬链接或非常规文件")
    return path


def _check_work(work):
    _plain(work)
    account = Path.home().resolve()
    _require(
        work != account
        and not account.is_relative_to(work / "profile")
        and not any(work.is_relative_to(account / key) for key in (".codex", ".gemini", ".agents", ".orca")),
        "拒绝日常目录",
    )


def _digest(files):
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode("utf8") + b"\0" + hashlib.sha256(data).digest())
    pin = digest.hexdigest()
    _require(len(files) == 97 and pin in SOURCES, "候选源码摘要不匹配")
    return pin


def archive_bytes():
    """Portable packages carry the ZIP. A source checkout reconstructs it from inert text."""
    base = Path(__file__).resolve().parent
    path = base / ARCHIVE
    if os.path.lexists(path):
        raw = _plain(path, False).read_bytes()
    else:
        root = base.parent / "compat/legacy-1.0.0/source"
        manifest = _plain(root / "scripts/source-files.txt.txt", False).read_bytes()
        _require(
            hashlib.sha256(manifest).hexdigest()
            == "51e91212e26e9d51f7d6d7b32e9bb00b16fbf5c19c59d920764e1f6c22e36485",
            "历史源码清单不一致",
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for name in manifest.decode("utf8").splitlines():
                item = zipfile.ZipInfo("orca-agent-bridge/" + name)
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                archive.writestr(item, _plain(root / (name + ".txt"), False).read_bytes())
        raw = buf.getvalue()
    _require(hashlib.sha256(raw).hexdigest() == ZIP, "候选 ZIP 摘要不匹配")
    return raw


def _read_archive():
    raw = archive_bytes()
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        _require(len(archive.infolist()) == 97, "候选 ZIP 条目数不匹配")
        for item in archive.infolist():
            root, _, name = item.filename.partition("/")
            _require(
                root == "orca-agent-bridge"
                and name
                and stat.S_ISREG(item.external_attr >> 16)
                and all(
                    re.fullmatch(r"[\w.-]+", part) and not part.endswith(".") for part in name.split("/")
                ),
                "候选 ZIP 布局异常",
            )
            files[name] = archive.read(item)
    _require(_digest(files) == SOURCE, "候选源码与公开兼容归档不符")
    return files


def gate_bytes():
    """The immutable 1.0.1 gate, independent of any active online release."""
    base = Path(__file__).resolve().parent
    path = base / "profile_gate.py" if os.path.lexists(base / ARCHIVE) else base.parent / GATE
    gate = _plain(path, False).read_bytes()
    _require(hashlib.sha256(gate).hexdigest() == GATE_SHA, "路由补丁摘要不匹配")
    return gate


def route_bytes():
    """Only a separately pinned package payload may differ from the 1.0.1 fallback."""
    if ROUTE_SHA == GATE_SHA:
        return gate_bytes()
    payload = Path(__file__).resolve().with_name("online_gate.py")
    data = _plain(payload, False).read_bytes()
    _require(hashlib.sha256(data).hexdigest() == ROUTE_SHA, "在线路由摘要不匹配")
    return data


def assemble_boot(gate, loader):
    """Keep the fallback implementation, replacing only its final entry point."""
    footer = b'if __name__ == "__main__":\n    run()\n'
    _require(hashlib.sha256(gate).hexdigest() == GATE_SHA and gate.endswith(footer), "路由底本不匹配")
    result = gate.removesuffix(footer) + loader
    _require(hashlib.sha256(result).hexdigest() == BOOT_SHA, "启动路由摘要不匹配")
    return result


def boot_bytes():
    loader = Path(__file__).resolve().with_name("slot_loader.py")
    return assemble_boot(gate_bytes(), _plain(loader, False).read_bytes())


def _stage_source(work, target):
    _check_work(work)
    _require(target in PUBLIC_SOURCES, "旧版原始源码只允许核对已有记录")
    files = _read_archive()
    if target == BOOT:
        files[GATE] = boot_bytes()
    elif target == PATCHED:
        files[GATE] = gate_bytes()
    _extract(work, files, target)


def stage(work):
    """Stage the pinned bootstrap for fresh installations and offline upgrades."""
    _stage_source(work, BOOT)


def _extract(work, files, expected):
    _check_work(work)
    _require(expected in PUBLIC_SOURCES and _digest(files) == expected, "候选源码与目标版本不符")
    root = work / "source"
    root.mkdir()
    for name, data in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        _plain(dest.parent)
        with dest.open("xb") as out:
            out.write(data)
    _require(verify(work) == expected, "解压后版本变化")


def verify(work):
    """Check the complete source tree against the pinned release."""
    _check_work(work)
    root = _plain(work / "source")
    files = {}

    def visit(folder):
        children = list(folder.iterdir())
        _require(children, "候选源码中出现空目录")
        for path in children:
            node = path.lstat()
            _require(not node.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, "候选源码含链接")
            if stat.S_ISDIR(node.st_mode):
                visit(path)
            else:
                _require(stat.S_ISREG(node.st_mode) and node.st_nlink == 1, "候选源码文件类型异常")
                files[path.relative_to(root).as_posix()] = path.read_bytes()

    visit(root)
    return _digest(files)


def _scope(work, home, *, build_id=None):
    _check_work(work)
    if build_id is not None:
        from inventory import ident

        # Only the new, transaction-local upgrade profile gets the compact name.
        # It must never designate the operator's profile or a replacement directory.
        _require(
            work.name == "b"
            and home == work / "p"
            and not Path.home().resolve().is_relative_to(work)
            and ident(home) == build_id,
            "升级暂存用户目录不匹配",
        )
    elif home != work / "profile":
        _require(home == Path.home() == Path.home().resolve(), "拒绝未授权的目标目录")
        from authorization import check_live

        check_live(work, home)
    _plain(home)
    # build.py opens this config directly. Never let a link point it to another profile.
    for name in (".codex", ".orca-agent-bridge"):
        if os.path.lexists(home / name):
            _plain(home / name)
    cfg = home / ".codex/config.toml"
    if os.path.lexists(cfg):
        _plain(cfg, False)


def _environment(work, home):
    keep = {
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATHEXT",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
    }
    env = {key: val for key, val in os.environ.items() if key.upper() in keep}
    tools = [Path(os.environ["SystemRoot"]) / "System32"]
    agy = shutil.which("agy.exe")
    if agy and Path(agy).is_absolute():
        tools.append(Path(agy).parent)
    # Only provide a known CLI file for build-time binding. Never inherit host commands or launch the CLI.
    cli = Path.home() / "AppData/Local/Programs/orca/resources/bin/orca.exe"
    if cli.is_file():
        env["ORCA_CLI_COMMAND"] = str(_plain(cli, False))
    env.update(
        PATH=os.pathsep.join(map(str, tools)),
        USERPROFILE=str(home),
        HOME=str(home),
        HOMEDRIVE=home.drive,
        HOMEPATH=str(home)[len(home.drive) :],
        CODEX_HOME=str(home / ".codex"),
        APPDATA=str(home / "AppData/Roaming"),
        LOCALAPPDATA=str(home / "AppData/Local"),
        TMP=str(work),
        TEMP=str(work),
    )
    return env


@contextmanager
def _matching_source(work, home, script, *, build_id=None):
    _scope(work, home, build_id=build_id)
    source = verify(work)
    if script == "benchmarks/check_candidate.py":
        # An update switches the installed bundle, never the initial transaction's source.
        # The validator compares every payload byte to its own tree, so it must match the
        # installed version. Keep the original authorization, environment and work lease.
        gate = _plain(home / ".codex/orca-agent-bridge/profile_gate.py", False).read_bytes()
        pin = hashlib.sha256(gate).hexdigest()
        target = {BOOT_SHA: BOOT, GATE_SHA: PATCHED}.get(pin)
        if target is None:
            _require(gate == _read_archive()[GATE], "安装路由不属于已知版本")
            target = SOURCE
        # An old transaction keeps its exact tree. Only the matching route can reuse it.
        if source not in (target, RECOVERY_SOURCES[PUBLIC_SOURCES.index(target)]):
            with tempfile.TemporaryDirectory(dir=work, prefix="verify-") as tmp:
                root = Path(tmp)
                _stage_source(root, target)
                _scope(work, home, build_id=build_id)
                yield root / "source"
                return
    yield work / "source"


def _run(work, home, script, *args, expected=0, build_id=None):
    with _matching_source(work, home, script, build_id=build_id) as src:
        cmd = [sys.executable, "-I", "-S", "-B", "-X", "utf8", src / script, *args, "--home", home]
        if "--apply" in args:
            from lease import run_writer

            code = run_writer(
                cmd, cwd=src, env=_environment(work, home), require_lock=home != work / "profile"
            )
            _require(code == expected, f"候选 {args[0]} 退出码异常（{code}）")
            return b""
        try:
            result = subprocess.run(
                cmd,
                cwd=src,
                env=_environment(work, home),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=90,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("候选程序超时，请保留现场核查安装状态") from None
        _require(result.returncode == expected, f"候选 {args[0]} 退出码异常（{result.returncode}）")
        return result.stdout


def doctors(work, home, legacy):
    """Check the four supported diagnostic views."""
    _require(type(legacy) is bool, "诊断模式无效")
    for name, blockers in LEGACY.items():
        opts = [] if name == "all" else ["--component", name]
        raw = _run(work, home, "bridge.py", "doctor", "--json", *opts, expected=int(legacy))
        doc = json.loads(raw)
        checks = doc["checks"]
        actual = {item["id"] for item in checks if item["status"] == "BLOCKED"}
        _require(
            doc["schema"] == 1
            and doc["component"] == name
            and doc["blocked"] is legacy
            and actual == (blockers if legacy else set())
            and (legacy or doc["installation"] in ("fresh", "managed")),
            f"候选 {name} 诊断结果与预期不符",
        )
        if name == "all":
            passed = {item["id"] for item in checks if item["status"] == "OK"}
            _require(
                {"python", "antigravity", "codex", "compiler", "node", "orca"} <= passed, "构建依赖未就绪"
            )


def _receipt(home):
    state = _plain(home / ".orca-agent-bridge")
    _require({p.name for p in state.iterdir()} == {"backup", "archive", "installed.json"}, "安装状态未结清")
    _require(not any(_plain(state / "archive").iterdir()), "首次安装归档异常")
    backups = list(_plain(state / "backup").iterdir())
    _require(len(backups) == 1 and re.fullmatch("[a-f0-9]{32}", backups[0].name), "备份编号不唯一")
    raw = _plain(state / "installed.json", False).read_bytes()
    _require(_plain(backups[0] / "installed.json", False).read_bytes() == raw, "备份清单不一致")
    doc = json.loads(raw)
    _require(
        doc.get("layer") == "bundle"
        and doc.get("runtime") is True
        and "previous" not in doc
        and set(doc["files"]) == {"plugin", "worker", "review", "runtime"},
        "只允许首次完整安装",
    )
    runtime = _plain(home / ".codex/orca-agent-bridge")
    _require(
        json.loads(_plain(runtime / "policy.json", False).read_bytes()) == {"mode": "observe"}
        and not any(os.path.lexists(runtime / name) for name in ("DEGRADED.txt", "observe.flag")),
        "候选策略异常",
    )
    return backups[0].name, hashlib.sha256(raw).hexdigest()


def manage(work, home, action, apply, *, build_id=None):
    """Run a preview or a transaction, checking the scoped target on each entry."""
    _scope(work, home, build_id=build_id)
    _require(action in ("install", "rollback") and type(apply) is bool, "维护动作无效")
    _require(build_id is None or action == "install", "升级暂存目录仅允许安装")
    opts = []
    if action == "install":
        if build_id is None and home != work / "profile":
            from authorization import require_forward

            require_forward()
        _require(not os.path.lexists(home / ".orca-agent-bridge"), "已有安装状态")
        opts.append("--with-runtime")
    else:
        _receipt(home)
    if apply:
        opts.append("--apply")
    _run(work, home, "bridge.py", action, *opts, build_id=build_id)


def validate(work, home, *, build_id=None):
    """Check the initial installation and return its backup ID."""
    _scope(work, home, build_id=build_id)
    backup, digest = _receipt(home)
    raw = _run(
        work,
        home,
        "benchmarks/check_candidate.py",
        "--backup-id",
        backup,
        "--manifest-sha256",
        digest,
        build_id=build_id,
    )
    _require(
        json.loads(raw)
        == {"schema": 1, "files": "verified", "dispatch_allowed": False, "activation": "unverified"}
        and _receipt(home) == (backup, digest),
        "首次安装与备份校验失败",
    )
    return backup
