"""Passive diagnostics. Never start installed programs or load user code."""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

from build import COMPILER, SOURCE, load_module, orca_locations


def safe(path):
    """Inspect each ancestor before looking below it, including the supplied home."""
    if not path.is_absolute() or ".." in path.parts or path.anchor.startswith(("//", "\\\\")):
        raise ValueError()
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise ValueError()
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError()
        if entry != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError()
    return path


def present(path):
    try:
        return safe(path).is_file()
    except (OSError, ValueError):
        return False


def codex_present():
    compat = load_module(SOURCE, "compat")
    for root in compat.npm_roots(Path.home() / "codex.exe"):
        try:
            if (
                present(root / "bin/codex.js")
                and metadata(safe(root / "package.json")).get("name") == "@openai/codex"
            ):
                for _, candidate in compat.native_candidates(root):
                    if safe(candidate).is_file():
                        return True
        except (ValueError, OSError, AttributeError, RecursionError):
            # Do not resolve a linked installation or claim a different installation is safe.
            return False
    return False


def host(component, add):
    supported = sys.version_info[:2] >= (3, 11)
    add(
        "python",
        "OK" if supported else "BLOCKED",
        "Python " + ".".join(map(str, sys.version_info[:3])),
        "需要 Python 3.11 或以上",
    )
    if component == "skills":
        return
    if component != "runtime":
        agy = "agy.exe" if os.name == "nt" else "agy"
        found = any(p and present(Path(p.strip('"')) / agy) for p in os.get_exec_path())
        add(
            "antigravity",
            "OK" if found else "UNKNOWN",
            "Antigravity CLI " + ("已发现" if found else "未在 PATH 发现"),
            "在宿主中确认插件加载",
        )
    if component == "plugin":
        return
    if sys.platform != "win32":
        add(
            "runtime",
            "BLOCKED" if component else "NOT_APPLICABLE",
            "当前启动器仅支持 Windows",
            "可单独使用技能",
        )
        return
    pf = Path(os.getenv("ProgramFiles", ""))
    dependencies = {
        "orca": ("Orca CLI", any(p.name.lower() == "orca.exe" and present(p) for p in orca_locations(pf))),
        "node": ("Node.js", present(pf / "nodejs/node.exe")),
        "compiler": ("C# 编译器", present(Path(os.getenv("WINDIR", "")) / COMPILER)),
        "codex": ("Codex npm 和原生程序", supported and codex_present()),
    }
    for name, (label, found) in dependencies.items():
        add(
            name,
            "OK" if found else ("BLOCKED" if component else "WARN"),
            label + ("已发现" if found else "未确认"),
            "仅检查文件" if found else "核对 Windows 构建依赖及安装路径",
        )
    add("compatibility", "UNKNOWN", "未运行兼容性探测", "在隔离目录执行 Windows 验证")


RUNTIME_FILES = {
    "profile_gate.py",
    "compat.py",
    "binding.json",
    "launcher-v2.exe",
    "notify.exe",
    "local-worker.config.toml",
}
MUTABLE = {"logs", "compat-cache", "runtime", "policy.json", "DEGRADED.txt", "observe.flag"}


def metadata(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError()
        return result

    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError()
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def manifest(path, payload):
    doc = metadata(path)
    if (
        not isinstance(doc, dict)
        or doc.get("project") != "orca-agent-bridge"
        or type(doc.get("format")) is not int
        or doc["format"] != 1
        or not isinstance(doc.get("runtime"), bool)
        or not isinstance(doc.get("version"), str)
        or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", doc["version"])
    ):
        raise ValueError()
    if "previous" in doc:
        link = doc["previous"]
        if (
            not isinstance(link, dict)
            or set(link) != {"archive", "digest"}
            or not isinstance(link["archive"], str)
            or not re.fullmatch(r"[0-9a-f]{32}", link["archive"])
            or not isinstance(link["digest"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", link["digest"])
        ):
            raise ValueError("Invalid rollback reference.")
    layers = {
        "bundle": ("plugin", "worker", "review"),
        "skills": ("coordinator", "worker", "review"),
        "plugin": ("plugin",),
    }
    layer = doc.get("layer", "bundle")
    if not isinstance(layer, str) or layer not in layers or (doc["runtime"] and layer != "bundle"):
        raise ValueError("Invalid installation layer.")
    expected = {name: set(payload[name]) for name in layers[layer]}
    if doc["runtime"]:
        expected["runtime"] = RUNTIME_FILES
    groups = doc.get("files")
    if not isinstance(groups, dict) or groups.keys() != expected.keys():
        raise ValueError()
    # v0.1.0 receipts predate the shared rules module. Match that exact layout only.
    rules = "skills/orca-codex-orchestrator/scripts/bridge_rules.py"
    if (
        "layer" not in doc
        and doc["version"] == "0.1.0"
        and isinstance(groups["plugin"], dict)
        and rules not in groups["plugin"]
    ):
        expected["plugin"].discard(rules)
    elif doc["runtime"]:
        expected["runtime"] = RUNTIME_FILES | {"bridge_rules.py"}
    for name, files in groups.items():
        if not isinstance(files, dict) or files.keys() != expected[name]:
            raise ValueError()
        if not all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in files.values()):
            raise ValueError()
    return doc


def differences(folder, files, runtime):
    """Only open expected files. Unlisted subtrees need no inspection."""
    issues = set()
    for name, digest in files.items():
        path = safe(folder / name)
        if not path.is_file():
            issues.add("missing")
        else:
            with path.open("rb") as stream:
                # Keep reporting a Python version error even before 3.11's file_digest.
                actual = hashlib.sha256()
                for block in iter(lambda: stream.read(131072), b""):
                    actual.update(block)
                if actual.hexdigest() != digest:
                    issues.add("modified")
    parents = {p for name in files for p in Path(name).parents}
    for parent in parents:
        if (folder / parent).is_dir():
            for entry in (folder / parent).iterdir():
                safe(entry)
                rel = entry.relative_to(folder)
                if runtime and rel.as_posix() in MUTABLE:
                    continue
                if rel not in parents and rel.as_posix() not in files:
                    issues.add("extra")
    return issues


def policy(folder):
    path = safe(folder / "policy.json")
    try:
        mode = metadata(path).get("mode")
        if mode in ("off", "observe", "enabled", "pilot"):
            return mode
    except (AttributeError, ValueError, OSError):
        pass
    return "未知"


def stages(folder, own_stage=None):
    if folder.is_dir():
        for path in folder.iterdir():
            if path.match("stage-*") and path != own_stage:
                yield path


def installation_state(home, component, paths, state, payload, add, own_stage=None):
    groups = {"skills": {"coordinator", "worker", "review"}, "plugin": {"plugin"}, "runtime": {"runtime"}}
    selected = groups.get(component, set(paths))
    for name in ("archive", "backup"):
        folder = safe(home / state / name)
        if folder.exists() and not folder.is_dir():
            add(name, "BLOCKED", name + " 位置被文件占用", "保留原文件并核对管理目录")
    custom = os.environ.get("CODEX_HOME")
    if custom and component != "plugin" and Path(custom) != home / ".codex":
        add("codex_home", "BLOCKED", "CODEX_HOME 与目标目录不同", "核对所选用户目录，未访问自定义位置")
    locked = safe(home / state / "operation.lock").exists()
    pending = safe(home / state / "operation.json").exists()
    if pending:
        add("pending", "BLOCKED", "操作记录尚未结清", "确认无活动进程后执行 recover --home 预览")
    if locked and own_stage is None:
        add("lock", "BLOCKED", "存在操作锁", "核实是否仍有安装进程，不要直接删除锁")
    staged = any(stages(home / state, own_stage))
    if staged:
        add("staging", "BLOCKED", "发现暂存残留", "保留暂存内容并核对操作进度")
    legacy = home / ".codex/worker-launcher"
    old = "runtime" in selected and safe(legacy).exists()
    if old:
        label = "发现旧启动器" if safe(legacy / "launcher-v2.exe").is_file() else "旧启动器目录残缺"
        add("legacy", "BLOCKED", f"{label}，策略 {policy(legacy)}", "保留原命令，先隔离演练迁移")
    if "runtime" in selected and any(
        safe(folder).is_dir() and safe(folder / "DEGRADED.txt").exists()
        for folder in (legacy, home / paths["runtime"])
    ):
        add("degraded", "WARN", "存在降级标志", "在本机核对降级原因与版本")
    if "plugin" in selected and safe(home / ".gemini/config/plugins/personal-guardrails/hooks.json").exists():
        add("personal_hook", "BLOCKED", "已有个人 Hook 声明", "核对 PreToolUse 是否重复，保留个人规则")
    receipt = safe(home / state / "installed.json")
    if component != "runtime" and not receipt.exists() and safe(home / paths["coordinator"]).exists():
        add("shared", "BLOCKED", "发现共享同名主控技能", "检查技能加载位置，避免重复安装")
    for name in ("worker", "review"):
        if name in selected and safe(home / ".agents/skills" / paths[name].name).exists():
            add(
                "shared." + name,
                "BLOCKED",
                "共享技能已存在 " + paths[name].name,
                "核对 Codex 技能来源，避免重复加载",
            )

    # A skills-only install supplies its own coordinator. A managed bundle
    # deliberately gets that skill from the plugin instead.
    def check_plugin_coordinator():
        if (
            component == "skills"
            and safe(home / paths["plugin"] / "skills" / paths["coordinator"].name).exists()
        ):
            add("plugin.coordinator", "BLOCKED", "主控插件内已有同名技能", "核对主控加载来源，避免重复安装")

    if receipt.exists():
        try:
            doc = manifest(receipt, payload)
        except (OSError, ValueError, RecursionError):
            add("manifest", "BLOCKED", "清单损坏或布局不受支持", "保留原文件，核对版本与备份")
            return "damaged"
        add("manifest", "OK", "受管清单 v" + doc["version"], "更新前核对受管组件")
        damaged = False
        if "coordinator" in doc["files"]:
            check_plugin_coordinator()
        else:
            selected.discard("coordinator")
            if component != "runtime" and safe(home / paths["coordinator"]).exists():
                add("shared", "BLOCKED", "发现额外共享主控技能", "请核对安装组合")
        for name in sorted(selected):
            folder = safe(home / paths[name])
            if name not in doc["files"]:
                if folder.exists():
                    damaged = True
                    add(name, "BLOCKED", "有未登记组件 " + name, "保留原目录并核对来源")
                else:
                    add(name, "NOT_APPLICABLE", name + " 未安装", "按需选择可选组件")
                continue
            issues = differences(folder, doc["files"][name], name == "runtime")
            if issues:
                damaged = True
                labels = {"missing": "受管文件缺失", "modified": "受管文件已修改", "extra": "存在额外内容"}
                for issue in sorted(issues):
                    add(name + "." + issue, "BLOCKED", name + " " + labels[issue], "先保留并核对差异")
            else:
                add(name, "OK", name + " 摘要一致", "仅与本地清单对照")
            if name == "runtime":
                mode = policy(folder)
                add(
                    "policy",
                    "WARN" if mode == "未知" else "OK",
                    "运行策略 " + mode,
                    "核对 policy.json 与宿主设置",
                )
        if damaged:
            return "damaged"
        return "mixed" if old else "managed"
    check_plugin_coordinator()
    unmanaged = False
    for name, path in paths.items():
        if name in selected and safe(home / path).exists():
            unmanaged = True
            add(name, "BLOCKED", f"{name} 目标已占用，缺少清单", "保留原文件并核对来源")
    if staged or locked or pending:
        return "incomplete"
    if unmanaged:
        return "unmanaged"
    return "legacy" if old else "fresh"


def diagnose(home, component, paths, state, payload, *, own_stage=None):
    checks = []
    installation = "unknown"

    def add(key, status, message, advice):
        checks.append(dict(id=key, status=status, message=message, advice=advice))

    try:
        home = safe(home.absolute())
        if not home.is_dir():
            raise ValueError()
        host(component, add)
        installation = installation_state(home, component, paths, state, payload, add, own_stage)
        add(
            "installation",
            "OK" if installation in ("fresh", "managed") else "WARN",
            "安装状态 " + installation,
            "请按所选组件核对下列宿主设置",
        )
        add("home", "OK", "目标目录存在", "仅检查文件状态")
        if component != "skills":
            add(
                "activation",
                "UNKNOWN",
                "未验证宿主启用情况",
                "核对 Antigravity 插件与 Hook 列表、Orca 的 Codex 启动命令",
            )
    except (ValueError, OSError, RuntimeError):
        add("path", "BLOCKED", "路径缺失、不可读、包含联接或类型冲突", "核对本地目录及链接，未继续读取")
    return dict(
        schema=1,
        component=component or "all",
        installation=installation,
        blocked=any(c["status"] == "BLOCKED" for c in checks),
        checks=checks,
    )
