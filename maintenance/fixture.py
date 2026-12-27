"""Offline, non-executable legacy fixtures. No settings are taken from a user profile."""

import _winapi
import json
from pathlib import Path

COORD = "orca-codex-orchestrator"
LAUNCH = ".codex/worker-launcher"
PLUGINS = ".gemini/config/plugins/"
OLD = PLUGINS + "personal-guardrails/"
NEW = PLUGINS + "personal-workflow/"
RUNTIME = ".codex/orca-agent-bridge"
SHARED = ".agents/skills/" + COORD
LINK = ".gemini/config/skills/" + COORD


def seed(work):
    home = work / "profile"
    if home.resolve() != home or home == Path.home():
        raise ValueError("演练目录无效")
    home.mkdir()
    for key in (".agents/.skill-lock.json", ".codex/hooks.json", ".gemini/antigravity-cli/settings.json"):
        put(home / key, {})
    for d in (".codex/skills", ".codex/rules", ".agents/.orca-skill-digests", ".gemini/config/skills"):
        (home / d).mkdir(parents=True)
    for skill in (COORD, "keep-sibling"):
        path = home / ".agents/skills" / skill
        put(path / "SKILL.md", b"synthetic legacy skill")
        _winapi.CreateJunction(str(path), str(home / ".gemini/config/skills" / skill))
    put(home / ".codex/config.toml", b'approval_policy = "on-request"\nsandbox_mode = "read-only"\n')
    put(home / ".codex/AGENTS.md", b"preserve rules")
    put(home / ".codex/local-worker.config.toml", b"# keep")
    put(home / LAUNCH / "policy.json", {"mode": "enabled"})
    put(home / LAUNCH / "launcher-v2.exe", b"old non-executable placeholder")
    put(home / LAUNCH / "profile_gate.py", b"# not executable")
    put(
        home / OLD / "plugin.json",
        {"name": "personal-guardrails", "version": "1.0.0", "displayName": "old", "description": "test"},
    )
    put(home / OLD / "rules/AGENTS.md", b"Do not change these bytes.\r\n")
    put(
        home / ".gemini/config/config.json",
        {"plugins": {"personal-guardrails": {"enabled": True}}, "leaveAlone": 42},
    )

    def rule(matcher, command, timeout=5):
        return [{"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": timeout}]}]

    guards = {}
    for label, matcher in (
        ("captain-crew-guard", "edit_file|write_file"),
        ("orca-subagent-route-guard", "invoke_subagent"),
        ("orca-dispatch-guard", "run_command"),
    ):
        rel = "hooks/" + label.replace("-", "_") + ".py"
        put(home / OLD / rel, b"# inert " + label.encode())
        guards[label] = {"PreToolUse": rule(matcher, "python " + rel)}
    put(home / OLD / "hooks.json", guards)
    events = ("PreInvocation", "PostInvocation", "Stop", "PreToolUse", "PostToolUse")
    put(
        home / ".gemini/config/hooks.json",
        {
            "orca-status": {e: rule("*", "status-placeholder") for e in events},
            "orca-worker-profile": {
                "PreToolUse": rule(
                    "run_command",
                    r"C:\Fixture\python.exe -I -S -B -X utf8 "
                    + str(home / LAUNCH / "profile_gate.py")
                    + " hook",
                    4,
                )
            },
        },
    )
    ui = {
        "command": str(home / LAUNCH / "launcher-v2.exe"),
        "arguments": ["sample"],
        "permission": "unchanged",
        "environment": "empty",
    }
    put(work / "host.json", ui)
    return ui


def put(p, data):
    p.parent.mkdir(exist_ok=True, parents=True)
    with p.open("xb") as out:
        out.write(data if isinstance(data, bytes) else json.dumps(data).encode())
