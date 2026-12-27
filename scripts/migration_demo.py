"""Synthetic migration only. No live profile argument."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

COMMAND = "orca-command.txt"
OLD = ".codex/worker-launcher"
HOOK = ".gemini/config/plugins/personal-guardrails/hooks.json"
SHARED = ".agents/skills/orca-codex-orchestrator"
PRESERVE = (".codex/AGENTS.md", ".codex/config.toml")
CONFLICTS = {"legacy": OLD, "personal_hook": HOOK, "shared": SHARED}
ITEMS = (*CONFLICTS.values(), *PRESERVE, COMMAND)


def seed(home):
    files = {
        COMMAND: str(home / OLD / "launcher-v2.exe"),
        HOOK: json.dumps(
            {
                "legacy": {
                    "PreToolUse": [
                        {"matcher": "run_command", "hooks": [{"type": "command", "command": "legacy-guard"}]}
                    ]
                }
            }
        ),
        SHARED + "/SKILL.md": "legacy coordinator",
        PRESERVE[0]: "Keep personal rules",
        OLD + "/policy.json": '{"mode":"enabled"}',
    }
    for name, value in files.items():
        file = home / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(value, "utf8")


def preview(home):
    return {
        "command": (home / COMMAND).read_text("utf8"),
        "conflicts": {k: p for k, p in CONFLICTS.items() if (home / p).exists()},
        "preserve": PRESERVE,
        "steps": [
            "verify independent backup",
            "park legacy components",
            "install observe and check one guard",
            "restore on failure",
        ],
    }


def hashes(home):
    result = {}
    for name in ITEMS:
        item = home / name
        for file in sorted(item.rglob("*")) if item.is_dir() else [item]:
            if not file.is_dir():
                result[file.relative_to(home).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    return result


def verify(home, destination):
    expected = json.loads((destination / "sha256.json").read_bytes())
    if hashes(destination) != expected or hashes(home) != expected:
        raise ValueError("Migration digest mismatch")


def backup(home, destination):
    destination.mkdir()
    expected = hashes(home)
    for name in expected:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(home / name, target)
    (destination / "sha256.json").write_text(json.dumps(expected), "utf8")
    verify(home, destination)


def switch(home, destination, manage, activate=lambda: None):
    verify(home, destination)
    parked = destination.parent / "parked"
    parked.mkdir()
    (parked / "pending").write_bytes((destination / "sha256.json").read_bytes())
    try:
        for name in CONFLICTS.values():
            target = parked / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (home / name).rename(target)
        manage("install")
        runtime = home / ".codex/orca-agent-bridge"
        if json.loads((runtime / "policy.json").read_bytes()) != {"mode": "observe"}:
            raise ValueError("Unsafe candidate policy")
        (home / COMMAND).write_text(str(runtime / "launcher-v2.exe"), "utf8")
        activate()
    except Exception:
        restore(home, destination, manage)
        raise


def recovery_preview(home, destination):
    parked = destination.parent / "parked"
    expected = json.loads((parked / "pending").read_bytes())
    if hashes(destination) != expected or json.loads((destination / "sha256.json").read_bytes()) != expected:
        raise ValueError("Backup changed")
    state = home / ".orca-agent-bridge"
    if any((state / name).exists() for name in ("operation.lock", "operation.json")):
        raise ValueError("Inspect interrupted installer with bridge.py recover first")
    restore_items = []
    for name in CONFLICTS.values():
        if (parked / name).exists():
            if (home / name).exists():
                raise ValueError("Legacy destination occupied")
            restore_items.append(name)
    for name in PRESERVE:
        if (home / name).read_bytes() != (destination / name).read_bytes():
            raise ValueError("Personal configuration changed")
    command = (home / COMMAND).read_bytes()
    candidate = str(home / ".codex/orca-agent-bridge/launcher-v2.exe").encode()
    if command not in ((destination / COMMAND).read_bytes(), candidate):
        raise ValueError("Command changed")
    rollback = (state / "installed.json").is_file()
    if not rollback and any(
        (home / name).exists()
        for name in (
            ".codex/orca-agent-bridge",
            ".gemini/config/plugins/orca-agent-bridge",
            ".codex/skills/orca-worker",
            ".codex/skills/orca-review",
        )
    ):
        raise ValueError("Candidate without receipt")
    return {"rollback": rollback, "restore": restore_items}


def restore(home, destination, manage):
    plan = recovery_preview(home, destination)
    if plan["rollback"]:
        manage("rollback")
    for name in plan["restore"]:
        source = destination / name
        if source.is_dir():
            shutil.copytree(source, home / name)
        else:
            with (home / name).open("xb") as target:
                target.write(source.read_bytes())
    shutil.copyfile(destination / COMMAND, home / COMMAND)
    verify(home, destination)
    (destination.parent / "parked/pending").rename(destination.parent / "parked/restored")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-backup", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bridge-demo-") as folder:
        home = Path(folder) / "synthetic"
        seed(home)
        (home / OLD / "launcher-v2.exe").write_bytes(b"placeholder")
        (home / PRESERVE[1]).write_text('model = "demo-model"', "utf8")
        print(json.dumps(preview(home), indent=2))
        if args.verify_backup:
            backup(home, home.parent / "backup")
            print("Synthetic backup verified")
