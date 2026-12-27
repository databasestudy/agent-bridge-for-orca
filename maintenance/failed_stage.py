"""Preserve a provable failure before the pinned installer wrote its first receipt."""

import hashlib
import json
import re
from pathlib import Path

import candidate
import inventory

_STATIC = {
    "plugin/" + name: name
    for name in (
        ".antigravity-plugin/plugin.json",
        "assets/logo.svg",
        "hooks.json",
        "hooks/dispatch_guard.py",
        "hooks/pre_tool_use.py",
        "skills/orca-codex-orchestrator/SKILL.md",
        "skills/orca-codex-orchestrator/references/dispatch.md",
        "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py",
        "skills/orca-codex-orchestrator/scripts/bridge_rules.py",
    )
}
_STATIC.update(
    {"worker/SKILL.md": "skills/orca-worker/SKILL.md", "review/SKILL.md": "skills/orca-review/SKILL.md"}
)
_TARGETS = (
    ".codex/skills/orca-worker",
    ".codex/skills/orca-review",
    ".codex/orca-agent-bridge",
    ".gemini/config/plugins/orca-agent-bridge",
)


def _require(test):
    if not test:
        raise ValueError("无法确认失败暂存的归属或内容，请保留现场。")


def _exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _snapshot(root, work):
    identity = list(inventory.ident(root))
    actual = inventory.tree(root)
    if actual:
        # Only the known static copy immediately prior to runtime compilation is attributable.
        # Never accept a partial payload, a generated binary or an empty, token-named folder.
        matches = [k for k in actual if re.fullmatch("archive/failed-[0-9a-f]{32}/", k)]
        _require(len(matches) == 1)
        prefix = matches[0]
        expected = {}
        for relative, source in _STATIC.items():
            dest = prefix + relative
            expected[dest] = hashlib.sha256(inventory.read_plain(work / "source" / source)).hexdigest()
            for parent in Path(dest).parents:
                if parent != Path("."):
                    expected[parent.as_posix() + "/"] = None
        _require(actual == expected or actual == {**expected, prefix + "runtime/": None})
    _require(identity == list(inventory.ident(root)))
    return [identity, hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest()]


def retain(work, home, doc, persist, guard):
    """Caller holds the account lock, verified the backup and confirmed no installed targets."""
    state = home / ".orca-agent-bridge"
    held = work / "failed-stage"

    def check():
        guard()
        candidate._scope(work, home)
        _require(doc["source"] in candidate.SOURCES and "bid" not in doc and "bundle" not in doc)
        _require(doc["work"] == list(inventory.ident(work)) and doc["home"] == list(inventory.ident(home)))
        _require(doc["phase"] in ("installing", "reverting") and not _exists(work / "settled"))
        _require(not any(_exists(home / k) for k in _TARGETS))
        _require(not (_exists(state) and _exists(held)))

    check()
    if not _exists(state) and not _exists(held):
        _require("failed_stage" not in doc)
        return
    _require(candidate.verify(work) == doc["source"])
    if "failed_stage" not in doc:
        _require(doc["phase"] == "installing" and _exists(state))
        doc["failed_stage"] = _snapshot(state, work)
        persist()
    check()
    if _exists(state):
        _require(_snapshot(state, work) == doc["failed_stage"])
        state.rename(held)
    _require(not _exists(state) and _exists(held) and _snapshot(held, work) == doc["failed_stage"])
