"""Process-local authorization for the separately approved maintenance window."""

import ctypes
import os
import re
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import ancestry
import candidate
import occupancy
from inventory import ident, read_plain
from personal import strict

_DATES = ("starts_at", "stop_changes_at", "ends_at")
_GATES = ("permissions_reviewed", "queue_reviewed", "recovery_rehearsed")
_TEXT = {"operator", "window_id", "candidate", "rules", "rules_sha256", "baseline_sha256", "scope", *_DATES}
SEGMENT_SECONDS = 15 * 60
# Leave time to recheck the approved files and finish the manual settings handoff.
CHECK_MARGIN_SECONDS = 120
_STAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)
_INVALID = "维护计划缺失、格式错误或尚未确认全部前提，已停止。"
_UNSAFE = "维护路径或文件身份不符，已停止。"


@dataclass(frozen=True)
class _Pin:
    signature: tuple
    home: tuple
    stop_tick: float
    inline: bool = False


_pin: ContextVar[_Pin | None] = ContextVar("bridge_confirmed_window", default=None)


def _validate(plan):
    if (
        type(plan) is not dict
        or set(plan) != _TEXT.union(_GATES)
        or any(type(plan[k]) is not str for k in _TEXT)
        or any(plan[k] is not True for k in _GATES)
        or not plan["operator"].isprintable()
        or not plan["operator"].strip()
        or plan["operator"] != plan["operator"].strip()
        or not re.fullmatch("[a-f0-9]{32}", plan["window_id"])
        or not re.fullmatch("[a-f0-9]{64}", plan["rules_sha256"])
        or not re.fullmatch("[a-f0-9]{64}", plan["baseline_sha256"])
        or plan["candidate"] not in (*candidate.RECOVERY_LABELS, candidate.MENU_LABEL, candidate.LABEL)
        or plan["scope"] != "observe"
        or plan["rules"] not in ("keep-reviewed", "align-reviewed")
        or not all(_STAMP.fullmatch(plan[k]) for k in _DATES)
    ):
        raise ValueError(_INVALID)
    try:
        start, stop, end = (datetime.fromisoformat(plan[k]).astimezone(UTC) for k in _DATES)
    except (ValueError, OverflowError):
        raise ValueError(_INVALID) from None
    if (stop - start).total_seconds() != SEGMENT_SECONDS or (end - stop).total_seconds() != SEGMENT_SECONDS:
        raise ValueError(_INVALID)
    return start, stop


def remaining(plan):
    start, stop = _validate(plan)
    now = time.time()
    left = stop.timestamp() - now
    pin = _pin.get()
    if pin is not None:
        left = min(left, pin.stop_tick - time.monotonic())
    if now < start.timestamp() or left <= CHECK_MARGIN_SECONDS:
        raise ValueError("未开窗或剩余核验时间不足。停止正向变更，保留恢复时间。")
    return int(left)


def _read():
    pin = _pin.get()
    if pin is not None and pin.inline:
        if pin.home != ident(Path.home()) or pin.signature[0] != os.getpid():
            raise ValueError(_UNSAFE)
        return dict(pin.signature[1]), pin.signature
    path = Path(__file__).with_name("window.json")
    try:
        folder = ident(path.parent)
        st = path.lstat()
        if not 0 < st.st_size <= 16384:
            raise ValueError(_UNSAFE)
        raw = read_plain(path)
        after = path.lstat()
        if (
            not os.path.samestat(st, after)
            or after.st_nlink != 1
            or st.st_mtime_ns != after.st_mtime_ns
            or st.st_size != len(raw)
            or ident(path.parent) != folder
        ):
            raise ValueError(_UNSAFE)
        data = strict(raw)
    except (OSError, ValueError, TypeError, RecursionError):
        raise ValueError(_INVALID) from None
    _validate(data)
    if data["candidate"] != candidate.MENU_LABEL:
        raise ValueError(_INVALID)
    signature = (folder, st.st_dev, st.st_ino, st.st_mtime_ns, raw)
    pin = _pin.get()
    if pin is not None and (signature != pin.signature or ident(Path.home()) != pin.home):
        raise ValueError("确认后的计划或账户目录已变化，已停止。")
    return data, signature


def window() -> dict:
    """Read and validate the adjacent plan, without granting any authority."""
    return _read()[0]


@dataclass
class _Grant:
    plan: dict
    restoring: bool
    work: Path
    home: Path
    pid: int = field(default_factory=os.getpid)
    identities: dict = field(default_factory=dict)
    revoked: bool = False


_active: ContextVar[_Grant | None] = ContextVar("bridge_maintenance", default=None)


def online_account(home: Path):
    # CSIDL_PROFILE | CSIDL_FLAG_DONT_VERIFY obtains the OS identity without
    # creating a folder. Never trust a redirected USERPROFILE alone.
    profile = ctypes.create_unicode_buffer(260)
    if (
        not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode)
        or ctypes.windll.shell32.SHGetFolderPathW(None, 0x4028, None, 0, profile) != 0
        or not profile.value
        or home != Path(profile.value)
        or home != Path.home()
        or home.anchor.startswith("\\\\")
        or Path(os.environ.get("CODEX_HOME", home / ".codex")) != home / ".codex"
    ):
        raise ValueError("请用当前账户的独立维护窗口，保留原生环境。")


def _native(home: Path):
    online_account(home)
    if any(name.startswith(("ORCA_", "CODEX_")) and name != "CODEX_HOME" for name in os.environ):
        raise ValueError("请用当前账户的独立维护窗口，保留原生环境。")
    ancestry.ensure_independent()


def preflight():
    """Check the desktop and current file users without an authorization or a write."""
    home = Path.home()
    _native(home)
    occupancy.ensure_idle(home)


@contextmanager
def confirmed_plan(plan):
    """CLI only. Freeze the confirmed scalar fields in this process, never in an npm cache."""
    if _pin.get() is not None or _active.get() is not None:
        raise ValueError("已有维护操作。")
    home = Path.home()
    _native(home)
    _, stop = _validate(plan)
    if plan["candidate"] != candidate.LABEL:
        raise ValueError(_INVALID)
    tick = time.monotonic()
    signature = (os.getpid(), tuple(sorted(plan.items())))
    pin = _Pin(signature, ident(home), tick + (stop.timestamp() - time.time()), True)
    token = _pin.set(pin)
    try:
        check_pending(plan)
        yield
    finally:
        _pin.reset(token)


@contextmanager
def pinned_window():
    """Bind a foreground confirmation across input, polling, both grants and handoff."""
    if _pin.get() is not None or _active.get() is not None:
        raise ValueError("已有维护操作。")
    home = Path.home()
    _native(home)
    plan, signature = _read()
    _, stop = _validate(plan)
    tick = time.monotonic()
    pin = _Pin(signature, ident(home), tick + (stop.timestamp() - time.time()))
    token = _pin.set(pin)
    try:
        remaining(plan)
        yield plan
    finally:
        _pin.reset(token)


def check_pending(plan):
    """No grant, no workspace creation. Revalidate on either side of each busy probe."""
    _native(Path.home())
    if _pin.get() is None or window() != plan:
        raise ValueError("未能复核原计划，已停止。")
    return remaining(plan)


def _bound(grant, work, home):
    _native(home)
    key = grant.plan["window_id"]
    if work != home / "OrcaBridgeMaintenance" / key or work.name != key:
        raise ValueError(_UNSAFE)
    for path in (home, work.parent, work):
        try:
            identity = ident(path)
        except FileNotFoundError:
            if path != home and path not in grant.identities and not grant.restoring:
                continue
            raise ValueError(_UNSAFE) from None
        if grant.identities.setdefault(path, identity) != identity:
            raise ValueError(_UNSAFE)
    if not grant.restoring:
        current, signature = _read()
        if grant.plan != current or grant.identities.setdefault("plan", signature) != signature:
            raise ValueError("维护计划已变化，停止新变更。")
        remaining(current)


def check_live(work: Path, home: Path) -> None:
    """Require the original caller's grant and recheck the host every time."""
    grant = _active.get()
    if not grant or grant.revoked or grant.pid != os.getpid():
        raise ValueError("维护操作未授权。")
    try:
        _bound(grant, work, home)
        occupancy.ensure_idle(home)
        _bound(grant, work, home)
    except OSError:
        raise ValueError(_UNSAFE) from None


def require_forward() -> None:
    """Do not allow a recovery-only session to authorize a new installation."""
    grant = _active.get()
    if not grant or grant.restoring:
        raise ValueError("未获正向变更许可。")
    check_live(grant.work, grant.home)


@contextmanager
def real_session(work: Path, home: Path, plan: dict, *, restoring: bool):
    """Caller must confirm the action and use the decrypted transaction plan for recovery."""
    if type(restoring) is not bool or _active.get() is not None:
        raise ValueError("维护模式错误或已有正在执行的操作。")
    _validate(plan)
    if not restoring and plan["candidate"] in candidate.RECOVERY_LABELS:
        raise ValueError(_INVALID)
    grant = _Grant(plan.copy(), restoring, work, home)
    token = _active.set(grant)
    try:
        check_live(work, home)
        yield
    finally:
        grant.revoked = True
        _active.reset(token)
