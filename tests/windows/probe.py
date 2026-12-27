"""Read-only service check. No thread or turn creation."""

import json
import queue
import subprocess as sp
import threading
import time
import tomllib
from pathlib import Path

from fixtures import STAGE

PROFILE = tomllib.loads((STAGE / "local-worker.config.toml").read_text("utf-8-sig"))
KEYS = [
    "model",
    "model_reasoning_effort",
    "service_tier",
    "approval_policy",
    "sandbox_mode",
    "hooks",
    "permissions",
    "shell_environment_policy",
    "approvals_reviewer",
]


def check(label, exe, directory, env, transport=(), *, verify_skills=None):
    """An optional verifier must return None for the complete skills/list result to pass."""
    tick = time.monotonic()
    p = sp.Popen(
        [str(exe), "app-server", *transport],
        cwd=directory,
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        env=env,
        creationflags=sp.CREATE_NO_WINDOW,
    )
    items = queue.Queue()

    def consume():
        try:
            for raw in p.stdout:
                try:
                    items.put(json.loads(raw))
                except ValueError:
                    items.put({"error": "Invalid JSON output"})
        finally:
            items.put(None)

    reader = threading.Thread(target=consume, daemon=True)
    reader.start()

    def call(i, method, payload):
        assert method in ("initialize", "initialized", "config/read", "skills/list")
        obj = {"method": method, "params": payload}
        if i is not None:
            obj.update(id=i)
        p.stdin.write((json.dumps(obj) + "\n").encode())
        p.stdin.flush()
        if i is None:
            return
        while True:
            packet = items.get(timeout=12)
            assert packet is not None and "error" not in packet, "unexpected app-server response"
            if packet.get("id") == i:
                return packet["result"]

    try:
        call(
            1,
            "initialize",
            {
                "clientInfo": {
                    "name": "local_gate_verifier",
                    "title": "Tool preset verification",
                    "version": "1",
                }
            },
        )
        call(None, "initialized", {})
        init = round((time.monotonic() - tick) * 1000)
        response = call(
            2, "config/read", {"includeLayers": False, "excludeOrigins": True, "cwd": str(directory)}
        )
        cfg = response.get("config") if isinstance(response, dict) else None
        # A default reviewer can be null. An absent field cannot establish parity.
        if not isinstance(cfg, dict) or "approvals_reviewer" not in cfg:
            raise ValueError("Missing config/read field: approvals_reviewer")
        result = call(3, "skills/list", {"cwds": [str(directory)], "forceReload": verify_skills is not None})
    finally:
        try:
            p.stdin.close()
            p.wait(8)
        except Exception:
            p.terminate()
            p.wait(4)
        reader.join(timeout=3)
        assert not reader.is_alive(), "output stream did not close"
        p.stdout.close()
    assert p.returncode == 0, "unexpected exit " + str(p.returncode)
    if verify_skills is not None and verify_skills(result) is not None:
        raise ValueError("Skill source check failed")
    skills = result["data"][0]
    summary = {
        "kind": label,
        "init_ms": init,
        "apps": cfg.get("features", {}).get("apps"),
        "skills": sum(1 for s in skills["skills"] if s["enabled"]),
        "errors": len(skills["errors"]),
        "exit": p.returncode,
    }
    for k in ["mcp_servers", "plugins"]:
        summary[k] = sum(cfg.get(k, {}).get(name, {}).get("enabled") is False for name in PROFILE[k])
    summary["search"] = cfg.get("web_search")
    summary["localTextFeaturesDisabled"] = [
        k
        for k in ("image_generation", "view_image", "in_app_browser", "browser_use")
        if cfg.get("features", {}).get(k) is False
    ]
    assert Path(skills["cwd"]).resolve() == directory.resolve()
    return summary, {key: cfg.get(key) for key in KEYS}
