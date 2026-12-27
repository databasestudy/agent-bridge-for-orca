"""Derive inert personal-only plugin files in memory, never edit the original."""

import json
import re


def strict(raw, *, exact_numbers=False):
    def unique(pairs):
        d = dict(pairs)
        if len(pairs) != len(d):
            raise ValueError("duplicate key")
        return d

    def reject_constant(_):
        raise ValueError("invalid number")

    # Tuples cannot occur in decoded JSON. Keep each numeric token distinct
    # from booleans, strings, arrays and floats that round to the same value.
    numbers = (
        dict(parse_float=tuple, parse_int=tuple, parse_constant=reject_constant) if exact_numbers else {}
    )
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, **numbers)
    if not isinstance(obj, dict):
        raise TypeError("not an object")
    return obj


def item(matcher, cmd, timeout=5):
    return {
        "PreToolUse": [
            {"matcher": matcher, "hooks": [{"type": "command", "command": cmd, "timeout": timeout}]}
        ]
    }


KEEP = {
    "captain-crew-guard": item("edit_file|write_file", "python hooks/captain_crew_guard.py"),
    "orca-subagent-route-guard": item("invoke_subagent", "python hooks/orca_subagent_route_guard.py"),
}
LEGACY = {"orca-dispatch-guard": item("run_command", "python hooks/orca_dispatch_guard.py")}


def split_hooks(h, plugin, user):
    p, u = strict(plugin), strict(user)
    if p != {**KEEP, **LEGACY} or set(u) != {"orca-status", "orca-worker-profile"}:
        raise ValueError("review changed hook inventory")
    profile = u["orca-worker-profile"]
    try:
        cmd = profile["PreToolUse"][0]["hooks"][0]["command"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("profile schema") from exc
    pattern = (
        r'[A-Za-z]:\\[^\s"<>|&]+\\python\.exe -I -S -B -X utf8 '
        + re.escape(str(h / ".codex/worker-launcher/profile_gate.py"))
        + " hook"
    )
    if not isinstance(cmd, str) or not re.fullmatch(pattern, cmd) or profile != item("run_command", cmd, 4):
        raise ValueError("review legacy profile hook")
    status = u["orca-status"]
    if (
        not isinstance(status, dict)
        or not status
        or set(status) - {"PreInvocation", "PostInvocation", "Stop", "PreToolUse", "PostToolUse"}
        or any(
            x in json.dumps(status).lower()
            for x in ("worker-launcher", "profile_gate", "dispatch", "worker-start", "run_command")
        )
    ):
        raise ValueError("unexpected host hook")
    return {k: p[k] for k in KEEP}, {"orca-status": status}


OLD = ".gemini/config/plugins/personal-guardrails/"
USER = ".gemini/config/hooks.json"
CONFIG = ".gemini/config/config.json"
NEW = ".gemini/config/plugins/personal-workflow/"
SAME = ("hooks/captain_crew_guard.py", "hooks/orca_subagent_route_guard.py", "rules/AGENTS.md")


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf8")


def migrated_config(raw):
    """Derive the original post-install JSON, including its initial key order."""
    config = strict(raw)
    enabled = config.get("plugins")
    if (
        not isinstance(enabled, dict)
        or "personal-workflow" in enabled
        or enabled.get("personal-guardrails") != {"enabled": True}
        or enabled["personal-guardrails"]["enabled"] is not True
    ):
        raise ValueError("review plugin settings")
    enabled["personal-workflow"] = enabled.pop("personal-guardrails")
    return config


def registered(config, raw):
    """The host may add one explicit enable flag and reserialize the JSON."""
    name = "orca-agent-bridge"
    if name in config["plugins"]:
        return False
    expected = dict(config, plugins={**config["plugins"], name: {"enabled": True}})
    return strict(raw, exact_numbers=True) == strict(encode(expected), exact_numbers=True)


def derive(h, files):
    allowed = {*SAME, "plugin.json", "hooks.json", "hooks/orca_dispatch_guard.py"}
    keys = {k[len(OLD) :] for k in files if k.startswith(OLD)}
    if (
        not allowed <= keys
        or any(k.startswith(NEW) for k in files)
        or any(
            not re.fullmatch(
                r"hooks/__pycache__/(?:captain_crew_guard|orca_subagent_route_guard|orca_dispatch_guard)\.cpython-\d+\.pyc",
                k,
            )
            for k in keys - allowed
        )
    ):
        raise ValueError("unexpected personal plugin inventory")
    p, u = split_hooks(h, files[OLD + "hooks.json"], files[USER])
    config = migrated_config(files[CONFIG])
    meta = strict(files[OLD + "plugin.json"])
    if (
        set(meta) != {"name", "displayName", "description", "version"}
        or meta["name"] != "personal-guardrails"
        or meta["version"] != "1.0.0"
    ):
        raise ValueError("unexpected plugin metadata")
    meta.update(
        name="personal-workflow",
        displayName="Personal Workflow",
        description="本机个人编辑与子任务路由保护，保留个人规则。",
    )
    out = {
        USER: encode(u),
        CONFIG: encode(config),
        NEW + "hooks.json": encode(p),
        NEW + "plugin.json": encode(meta),
    }
    out.update({NEW + n: files[OLD + n] for n in SAME})
    return out


MANAGED = ".gemini/config/plugins/orca-agent-bridge/"
MANAGED_GROUP = {"orca-agent-bridge": item("run_command", "python -I -S -B -X utf8 hooks/pre_tool_use.py")}


def audit(files):
    expected = {USER, NEW + "hooks.json", MANAGED + "hooks.json"}
    if {k for k in files if k.startswith(".gemini/config/") and k.endswith("/hooks.json")} != expected:
        raise ValueError("review extra or missing declarations")
    if strict(files[MANAGED + "hooks.json"]) != MANAGED_GROUP or strict(files[NEW + "hooks.json"]) != KEEP:
        raise ValueError("wrong active hook command or matcher")
    status = strict(files[USER])
    if set(status) != {"orca-status"}:
        raise ValueError("unexpected host hook")
    for key in [CONFIG, *expected, *[NEW + k for k in SAME if k.endswith(".py")]]:
        content = files[key].decode("utf-8-sig").casefold()
        if any(
            k in content
            for k in (
                "personal-guardrails",
                "worker-launcher",
                "orca-worker-profile",
                "profile_gate.py",
                "orca_dispatch_guard.py",
                "orca-dispatch-guard",
            )
        ):
            raise ValueError("active legacy reference")
    text = files[NEW + "rules/AGENTS.md"].decode("utf-8-sig")
    return {
        "dispatch": len(MANAGED_GROUP),
        "stale_text": text.count("hooks/orca_dispatch_guard.py"),
        "legacy_option": "--approved" in text,
    }


def align_reviewed(files):
    """Only derive the reviewed text in memory. Refuse an ambiguous match."""
    audit(files)
    key = NEW + "rules/AGENTS.md"
    raw = files[key]
    changes = (
        (
            "未获当轮明确批准前严禁传 `--approved`。",
            "高消耗模式须先获用户当轮明确批准，核对宿主支持及额度，在任务中记录范围。"
            "候选参数脚本仅支持 L0 至 L3，显式指定本轮获准的 `--model`。"
            "不得传旧批准开关，未支持的模式停止派单。",
        ),
        ("全局插件已通过 `PreToolUse`", "个人插件与 Bridge 插件分别通过 `PreToolUse`"),
        (
            "`hooks/orca_dispatch_guard.py`",
            "由 Bridge 插件的 `hooks/pre_tool_use.py` 调用 `hooks/dispatch_guard.py`",
        ),
    )
    lines = raw.splitlines()
    for index, (before, after) in zip((23, 27, 27), changes, strict=True):
        if len(lines) != 69 or before.encode() not in lines[index] or raw.count(before.encode()) != 1:
            raise ValueError("expected one exact reference")
        raw = raw.replace(before.encode(), after.encode())
    out = {**files, key: raw}
    if audit(out) != {"dispatch": 1, "stale_text": 0, "legacy_option": False}:
        raise ValueError("stale personal guidance")
    return out
