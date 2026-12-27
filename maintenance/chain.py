"""Read-only local process evidence for the optional health check."""

import ctypes
import re
from functools import cache

import ancestry
import candidate
import health

ERRORS = (*health.ERRORS, ctypes.ArgumentError)
DAEMON = re.compile(
    r"[0-9a-f]{16}/[0-9]+\.[0-9]+\.[0-9]+/build-[0-9a-f]{12}/Orca\.exe", re.ASCII | re.IGNORECASE
)

LINES = {
    "unknown": "没有可核实的活动启动链，入口调用未验证。无需为检查新建任务。",
    "observed": "已观察到 Orca 经固定入口和 Bridge 启动 Codex 的活动进程链。未验证派单、权限或其他会话。",
    "bypass": "发现 Orca 直接启动 Codex 或 Bridge，疑似绕过固定入口。请暂停派单，核对启动命令与实际加载情况。",
}


def _named_chains(rows, path):
    for leaf in rows:
        current = leaf
        ids = []
        for expected in path:  # Leaf first, with no gaps for unrelated shells.
            if current not in rows or current in ids or rows[current][1] != expected.name.casefold():
                break
            ids.append(current)
            current = rows[current][0]
        else:
            yield ids


def _match(rows, ids, path, profiles, image, digest):
    host = path[-1]
    if any(image(pid)[0] != expected for pid, expected in zip(ids[:-1], path[:-1], strict=True)):
        return None
    source = image(ids[-1])[0]
    if source != host:
        # Allow exactly one daemon copy, itself a direct child of the installed Orca.
        if not source.is_relative_to(profiles) or not DAEMON.fullmatch(
            source.relative_to(profiles).as_posix()
        ):
            return None
        parent = rows[ids[-1]][0]
        if parent in ids or parent not in rows or rows[parent][1] != host.name.casefold():
            return None
        if image(parent)[0] != host:
            return None
        ids.append(parent)
    records = tuple((pid, *image(pid)) for pid in ids)
    births = [born for _, _, born in records]
    if births[-1] <= 0 or any(child <= parent for child, parent in zip(births, births[1:])):
        return None
    signature = None
    if source != host:
        signature = digest(source)
        if signature != digest(host):
            return None
    return records, signature


def _sample(home, shapes):
    """Only query image and time for names matching the expected direct parent relationships."""
    rows = ancestry._parents()
    evidence = set()
    profiles = home / "AppData/Local/Orca/daemon-host-profiles"
    image = cache(ancestry._image)

    @cache
    def digest(path):
        # Share large file reads across Workers, never across the two snapshots.
        return health._fingerprint("orca", [candidate._plain(path, False)])["sha256"]

    for path, outcome in shapes.items():
        for ids in _named_chains(rows, path):
            try:
                match = _match(rows, ids, path, profiles, image, digest)
            except ERRORS:
                # An unreadable candidate must not hide a verified bypass in another chain.
                continue
            if match:
                evidence.add((outcome, match))
    return evidence


def observe(home):
    """Two stable, live samples. Never read arguments or infer an Orca launch from a filename."""
    status = "unknown"
    try:
        host = health._files("orca")[0].parents[2] / "Orca.exe"
        codex = health._files("codex")[0]
        fixed = home / ".codex/worker-launcher/launcher-v2.exe"
        bridge = home / ".codex/orca-agent-bridge/launcher-v2.exe"
        shapes = {
            (codex, bridge, fixed, host): "observed",
            (codex, host): "bypass",
            (bridge, host): "bypass",
        }
        first = _sample(home, shapes)
        if first and first == _sample(home, shapes):
            status = "bypass" if any(kind == "bypass" for kind, _ in first) else "observed"
    except ERRORS:
        pass
    return {"status": status, "line": LINES[status]}
