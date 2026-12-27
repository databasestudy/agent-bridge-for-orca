"""Shared dispatch contract. Configuration never supplies shell options or permissions."""

import os
import re
import tomllib
from pathlib import Path

EFFORT = {"L0": "low", "L1": "medium", "L2": "high", "L3": "xhigh"}
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]*")
BOUNDARIES = ("禁止递归编排", "禁止激活 captain-crew", "禁止激活captain-crew")
TASK_TYPES = {"READONLY", "IMPLEMENTATION", "ARCHITECTURE", "INDEPENDENT_REVIEW", "RE_REVIEW"}


def read_config():
    path = Path.home() / ".orca-agent-bridge/config.toml"
    try:
        with path.open("rb") as stream:
            data = stream.read(65537)
    except FileNotFoundError:
        return {}
    if len(data) > 65536:
        raise ValueError("config size")
    cfg = tomllib.loads(data.decode("utf-8-sig"))
    version = cfg.get("schema_version")
    if (
        type(version) is not int
        or version != 1
        or cfg.keys() - {"schema_version", "models", "effort", "routing"}
    ):
        raise ValueError("schema")
    models = cfg.get("models", {})
    if not isinstance(models, dict) or models.keys() - {"default", "light"}:
        raise ValueError("models")
    for value in models.values():
        if not isinstance(value, str) or (value and not MODEL.fullmatch(value)):
            raise ValueError("model")
    efforts = cfg.get("effort", {})
    if not isinstance(efforts, dict) or any(k not in EFFORT or v != EFFORT[k] for k, v in efforts.items()):
        raise ValueError("tier conflict")
    routing = cfg.get("routing", {})
    if not isinstance(routing, dict) or routing.keys() - {"local_skills"}:
        raise ValueError("routing")
    names = routing.get("local_skills", [])
    if (
        not isinstance(names, list)
        or not all(
            isinstance(s, str)
            and re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", s)
            and s not in {"captain-crew", "orchestration", "orca-codex-orchestrator"}
            for s in names
        )
        or len(names) != len(set(names))
    ):
        raise ValueError("local_skills")
    return cfg


def select_model(tier, explicit):
    models = read_config().get("models", {})
    if explicit is not None:
        model = explicit
    else:
        light = os.getenv("ORCA_BRIDGE_LIGHT_MODEL") if tier == "L0" else None
        fallback = models.get("light") if tier == "L0" else None
        model = light or os.getenv("ORCA_BRIDGE_MODEL") or fallback or models.get("default", "")
    if not MODEL.fullmatch(model):
        raise ValueError("model required")
    return model
