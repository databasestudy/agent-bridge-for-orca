"""Comparison-only view of the rotating local Codex desktop pipe.

Keep backups and all writes byte-exact. Only this specific, parsed environment
value may rotate. Never reserialize TOML or mask a whole section of the file.
"""

import re
import tomllib

CONFIG = ".codex/config.toml"
_KEY = "SKY_CUA_NATIVE_PIPE_DIRECTORY"
_PREFIX = rb"\\.\pipe\codex-computer-use-"
_LINE = re.compile(
    rb"^"
    + re.escape(_KEY.encode() + b" = '" + _PREFIX)
    + rb"(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})'\r?$",
    re.MULTILINE,
)
# A valid member of the same class, never a special string an invalid input
# could match. This representative is used only for comparisons.
_CANONICAL = b"00000000-0000-4000-8000-000000000000"


def _single_value(raw, identifier):
    obj = tomllib.loads(raw.decode("utf-8"))
    value = obj["mcp_servers"]["node_repl"]["env"][_KEY]
    if value != (_PREFIX + identifier).decode("ascii"):
        return False
    # TOML keys may be escaped, and Windows environment names ignore case.
    pending = [obj]
    found = 0
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            found += sum(key.upper() == _KEY for key in item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return found == 1


def normalize(raw: bytes) -> bytes:
    if raw.count(_KEY.encode()) != 1:
        return raw
    line = _LINE.search(raw)
    if line is None:
        return raw
    start, end = line.span("id")
    result = raw[:start] + _CANONICAL + raw[end:]
    try:
        # Check both sides so a matching line in a TOML multiline string
        # cannot conceal a change, even alongside an escaped real key.
        if _single_value(raw, line["id"]) and _single_value(result, _CANONICAL):
            return result
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        pass
    return raw


def snapshot(data: dict) -> dict:
    """Return a shallow comparison copy. Never persist it as an inventory."""
    files = data["files"].copy()
    if CONFIG in files:
        files[CONFIG] = normalize(files[CONFIG])
    return dict(data, files=files)
