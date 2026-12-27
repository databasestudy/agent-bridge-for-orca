"""Antigravity PreToolUse. Validate first. An optional local hint never grants permission."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch_guard as guard


def managed_runtime(root):
    """A skills-only installation must leave other launchers alone."""
    try:
        receipt = json.loads((Path.home() / ".orca-agent-bridge/installed.json").read_bytes())
        if (
            receipt["format"] != 1
            or receipt["project"] != "orca-agent-bridge"
            or receipt["runtime"] is not True
        ):
            return False
        files = receipt["files"]["runtime"]
        for name in (
            "profile_gate.py",
            "bridge_rules.py",
            "compat.py",
            "binding.json",
            "launcher-v2.exe",
            "local-worker.config.toml",
            "notify.exe",
        ):
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != files[name]:
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False


def response(raw):
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("hookEventName") != "PreToolUse":
        return {}
    call = payload.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "run_command":
        return {}
    cmd = guard._normalize_cmd(guard._extract_command_line(payload))
    if not guard.DISPATCH_CMD_RE.search(cmd) or not guard.CODEX_TARGET_RE.search(cmd):
        return {}
    try:
        verdict, reason = guard.evaluate(payload)
    except (OSError, ValueError, TypeError):
        return {"decision": "deny", "reason": "无法核对本次 Codex 派单，请检查命令和任务文件。"}
    if verdict == "deny":
        return {"decision": "deny", "reason": reason}
    if not guard.WORKER_START_RE.search(cmd) or not payload.get("conversationId"):
        return {}

    # No shell, no forwarding of a child's stdout to the host, no model request.
    root = Path.home() / ".codex/orca-agent-bridge"
    gate = root / "profile_gate.py"
    try:
        if managed_runtime(root):
            subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", gate, "hook"],
                cwd=root,
                input=raw,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except (OSError, subprocess.TimeoutExpired):
        pass  # No provable intent means the launcher keeps the complete profile.
    return {}


if __name__ == "__main__":
    try:
        reply = response(sys.stdin.buffer.read(1048577))
    except (ValueError, TypeError):
        reply = {"decision": "deny", "reason": "无法解析工具调用，请检查 Hook 输入格式。"}
    print(json.dumps(reply, ensure_ascii=True))
