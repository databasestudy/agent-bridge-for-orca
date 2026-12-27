"""Windows, observe-only. Publish immutable gate code and one atomic session default."""

import base64
import time
import uuid
from pathlib import Path

import authorization
import candidate
import engine as e
import health
import inventory as inv
import lifecycle as life
import slot_loader as slots
import vault

RUNTIME = e.TARGETS["runtime"]
AREA = "runtime/online-v1"
PENDING = "routing"
UNKNOWN = "在线版本记录与磁盘不符，保留现场。"


def payload():
    """A future routing-only release supplies its own independently pinned code."""
    return life.ROUTE_VERSION, candidate.route_bytes()


def _pointer(runtime):
    return runtime / AREA / "active.dpapi"


def _read(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    return inv.read_plain(path)


def _pin(raw):
    return None if raw is None else vault.sha(raw)


def state(home, doc, *, verify=True):
    runtime = home / RUNTIME
    path = _pointer(runtime)
    before = _read(path)
    e.require(_pin(before) == doc.get("routing_pin"), UNKNOWN)
    current = slots.slot_state(runtime)
    e.require(current["anchor"] == candidate.BOOT_SHA and _read(path) == before, UNKNOWN)
    if verify:
        slots.slot_bytes(runtime, current["active"])
    return current


def supported(home, doc):
    return (
        doc.get("release") == slots.slot_base()["version"]
        and "image" in doc
        and e.signature(home / RUNTIME, "profile_gate.py") == candidate.BOOT_SHA
    )


def plan(work, home, doc, action):
    """No writes or probes of running processes. An online-only command never goes cold."""
    if doc["phase"] == PENDING:
        e.require(action == "rollback", "在线切换中断，请先执行 online-rollback。")
        return "online", "接管上次中断的在线切换。"
    if doc["phase"] != "handoff" or action not in ("update", "rollback"):
        return "restart", "首次安装、修复、卸载或恢复基础组件需要独立窗口并退出应用。"
    if not supported(home, doc):
        return "restart", "基础入口尚未支持本包，或固定组件有变化。需要退出应用核查。"
    current = state(home, doc, verify=action != "rollback")
    if action == "rollback":
        if current["history"]:
            return "online", "只撤回一版在线路由。已开始的任务不变。"
        return "restart", "没有可在线撤回的版本。撤回基础版本须退出应用。"
    if health.snapshot() != doc["tools"]:
        return "restart", "依赖程序或路径有变化，需要退出应用并重新核验绑定。"
    if life.RELEASE != doc["release"]:
        if life.version(life.RELEASE) < life.version(doc["release"]):
            return "older", "本包基础版本过旧，未执行降级。"
        return "restart", "本包更新基础组件，须退出应用。"
    release, data = payload()
    version = life.version(release)
    active = current["active"]
    previous = life.version(active["version"])
    if version < previous:
        return "older", "本包低于当前路由版本，未执行降级。"
    if version == previous:
        e.require(vault.sha(data) == (active["sha256"] or candidate.GATE_SHA), "同版本载荷不一致。")
        return "current", "路由已是本包版本，无需退出或切换。"
    if vault.sha(data) == candidate.GATE_SHA:
        return "restart", "本包更新基础组件，须退出应用。"
    return "online", "可在线切换路由，仅新会话使用新版。"


def _fixed(work, home, doc, *, forward):
    """Skip volatile files, never skip immutable binaries, hooks, policy or settings."""
    e.require(supported(home, doc), "基础组件不支持在线切换。")
    life._protected(work, home, doc)
    saved = life._image(work, doc)
    for key in life.KEYS:
        if key != RUNTIME:
            e.require(e.signature(home, key) == doc["trees"][key], "基础文件变化，暂停在线操作。")
    runtime = home / RUNTIME
    for name, pin in inv.tree(saved / RUNTIME).items():
        if pin is not None:
            e.require(e.signature(runtime, name) == pin, "运行文件或观察策略已变化。")
    e.require(e.personal.strict(inv.read_plain(runtime / "policy.json")) == {"mode": "observe"})
    if forward:
        e.require(health.inspect(home, doc["tools"], doc["entry"])["status"] == "ok", "需复核依赖和入口。")
        e.check_binding(home)


def _mkdir(parent, name):
    identity = inv.ident(parent)
    path = parent / name
    path.mkdir(exist_ok=True)
    inv.ident(path)
    e.require(inv.ident(parent) == identity)
    return path


def _stage(runtime, item, data):
    e.require(0 < len(data) <= 2 * 1024 * 1024 and vault.sha(data) == item["sha256"])
    compile(data, "profile_gate.py", "exec")
    area = _mkdir(runtime / "runtime", "online-v1")
    versions = _mkdir(area, "versions")
    final = versions / item["sha256"]
    if not e.exists(final):
        # Never write into or remove an existing version, even after rollback.
        temp = versions / (uuid.uuid4().hex + ".pending")
        temp.mkdir()
        e.put(temp / "profile_gate.py", data)
        e.require(inv.tree(temp) == {"profile_gate.py": item["sha256"]})
        temp.rename(final)
    e.require(inv.tree(final) == {"profile_gate.py": item["sha256"]})
    e.require(slots.slot_bytes(runtime, item) == data)


def _publish(path, before, after):
    """Readers see either complete version. Only the exact prior bytes may be replaced."""
    identity = inv.ident(path.parent)
    temp = path.with_name(uuid.uuid4().hex + ".pending")
    if after is not None:
        e.put(temp, after)
    for attempt in range(30):
        e.require(inv.ident(path.parent) == identity and _read(path) == before, UNKNOWN)
        if after is not None:
            e.require(inv.read_plain(temp) == after)
        try:
            if after is None:
                path.rename(temp)
            elif before is None:
                temp.rename(path)
            else:
                temp.replace(path)
            break
        except PermissionError:
            if attempt == 29:
                raise
            time.sleep(0.01)
    e.require(_read(path) == after, UNKNOWN)


def _undo(work, home, doc):
    change = doc["online_pending"]
    old = base64.b64decode(change["prior"], validate=True) if change["prior"] else None
    e.require(_pin(old) == doc.get("routing_pin") and doc["phase"] == PENDING)
    path = _pointer(home / RUNTIME)
    live = _read(path)
    if live != old:
        e.require(_pin(live) == change["after"], UNKNOWN)
        _publish(path, live, old)
    e.require(_read(path) == old, UNKNOWN)
    del doc["online_pending"]
    e.record(work, doc, "handoff")


def perform(work, action, *, expected=None, checkpoint=None):
    """Only a synthetic profile accepts fault injection. No process or launcher writes."""
    e.require(action in ("update", "rollback"))
    with e.exclusive(work):
        doc = e.load(work)
        if doc["plan"] is None:
            home = work / "profile"
        else:
            home = Path.home()
            authorization.online_account(home)
            e.require(checkpoint is None and expected == doc, "维护记录已变化，请重新检查。")
            e.require(work == home / "OrcaBridgeMaintenance" / doc["plan"]["window_id"])
            e.require(doc["plan"]["scope"] == "observe")
        runtime = home / RUNTIME
        decision, reason = plan(work, home, doc, action)
        e.require(decision in ("online", "current"), reason)
        forward = action == "update"
        if doc["phase"] == PENDING:
            # Recovery only restores the exact journaled pointer. Dependency drift
            # or a missing entry must not strand an already interrupted operation.
            life._protected(work, home, doc)
            _undo(work, home, doc)
            return "recovered"
        _fixed(work, home, doc, forward=forward)
        if decision == "current":
            return "current"
        current = state(home, doc, verify=forward)
        prior = _read(_pointer(runtime))
        e.require(_pin(prior) == doc.get("routing_pin"), UNKNOWN)
        history = current["history"][:]
        if forward:
            release, data = payload()
            target = {"version": release, "sha256": vault.sha(data)}
            history.append(current["active"])
        else:
            target = history.pop()
        new = slots.slot_validate(runtime, dict(current, active=target, history=history))
        wire = slots.slot_pack(new)
        if forward:
            _stage(runtime, target, data)
        slots.slot_bytes(runtime, target)
        step = checkpoint or (lambda _: None)
        step("staged")
        e.require(e.load(work) == doc and state(home, doc, verify=forward) == current)
        doc["online_pending"] = {
            "prior": base64.b64encode(prior).decode("ascii") if prior else None,
            "after": vault.sha(wire),
        }
        try:
            e.record(work, doc, PENDING)
            step("prepared")
            _fixed(work, home, doc, forward=forward)
            slots.slot_bytes(runtime, target)
            e.require(e.load(work) == doc)
            _publish(_pointer(runtime), prior, wire)
            step("published")
            committed = dict(doc, routing_pin=vault.sha(wire))
            del committed["online_pending"]
            e.require(state(home, committed) == new)
            step("verified")
            _fixed(work, home, doc, forward=forward)
            e.require(e.load(work) == doc and state(home, committed) == new)
            e.record(work, committed, "handoff")
        except (Exception, KeyboardInterrupt) as failure:
            pending = e.load(work)
            if pending["phase"] != PENDING or pending != doc:
                raise
            _undo(work, home, pending)
            raise e.Returned("在线切换异常，已核对并恢复先前版本。") from failure
        return "updated" if forward else "rolled-back"
