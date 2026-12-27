"""Read two named local settings files and classify billing hints. Never contact a service."""

import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from doctor import safe  # noqa: E402


def settings_file(argument, name):
    path = safe(Path(argument))
    if path.name != name or not path.is_file():
        raise ValueError("Expected local settings file")
    with path.open("rb") as stream:
        raw = stream.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("Settings too large")
    return raw.decode("utf-8-sig")


def route(config):
    if "openai_base_url" in config or "chatgpt_base_url" in config:
        return "override"
    if "profile" in config:
        return "profile"
    if config.get("model_provider", "openai") != "openai":
        return "custom_provider"
    return "no_override_seen"


def mapping(value):
    return value if isinstance(value, dict) else {}


def quota_groups(response):
    reply = mapping(response)
    command = mapping(reply.get("command"))
    groups = mapping(command.get("data")).get("groups")
    counters = mapping(reply.get("usage"))
    counts = [reply.get("num_turns")]
    counts.extend(
        counters.get(k)
        for k in ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens", "total_tokens")
    )
    if (
        reply.get("status") != "SUCCESS"
        or command.get("name") != "usage"
        or any(type(n) is not int or n != 0 for n in counts)
        or not isinstance(groups, list)
        or not groups
    ):
        return "unknown"
    exhausted = False
    for group in groups:
        buckets = mapping(group).get("buckets")
        if not isinstance(buckets, list) or not buckets:
            return "unknown"
        for bucket in buckets:
            fraction = mapping(bucket).get("remaining_fraction")
            if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
                return "unknown"
            exhausted |= fraction == 0
    return "exhausted" if exhausted else "positive"


def credits_state(limits):
    credits = mapping(mapping(limits.get("rateLimits")).get("credits"))
    has, unlimited, balance = (credits.get(k) for k in ("hasCredits", "unlimited", "balance"))
    if has is True or unlimited is True:
        return "available"
    if not isinstance(balance, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", balance):
        return "unknown"
    if any(c not in "0." for c in balance):
        return "available"
    if has is False and unlimited is False:
        return "reported_empty"
    return "unknown"


def flag(value, yes, no):
    return yes if value is True else no if value is False else "unknown"


def inspect(settings_path, config_path, snapshots, decode):
    if (
        not isinstance(snapshots, dict)
        or snapshots.keys() != {"agy_usage", "codex_limits"}
        or any(value is not None and not isinstance(value, dict) for value in snapshots.values())
    ):
        raise ValueError("Invalid snapshots")
    settings = decode(settings_file(settings_path, "settings.json"))
    config = tomllib.loads(settings_file(config_path, "config.toml"))
    if not isinstance(settings, dict):
        raise ValueError("Expected settings object")
    limits = mapping(snapshots["codex_limits"])
    return {
        "antigravity": {
            "quota_groups": quota_groups(snapshots["agy_usage"]),
            "credit_overages": flag(settings.get("useG1Credits"), "on", "off"),
        },
        "codex": {
            "route": route(config),
            "included_permission": flag(limits.get("ordinaryUsageAllowed"), "yes", "no"),
            "snapshot_credits": credits_state(limits),
        },
    }
