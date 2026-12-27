"""Versioned, offline Windows bundle swaps. No in-place edits and no untrusted payload execution."""

import re
import shutil
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

import authorization
import candidate
import engine as e
import fixed_entry
import health
import inventory as inv
import vault

# RELEASE is the base image stored in existing recovery records, never the CLI version.
RELEASE = "1.1.0"
CLI_VERSION = "1.1.1"
ROUTE_VERSION = "1.1.0"
# Withdraw the public entry first. It is always the last thing published.
KEYS = (e.LAUNCH, *e.TARGETS.values(), e.STATE)
FIELDS = ("release", "image", "trees", "tools", "bid", "backup_tree", "entry", "receipt", "bundle")
TRANSIENT = ("logs/", "runtime/", "compat-cache/")


def version(text):
    e.require(re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", text), "发布版本不明确。")
    return tuple(map(int, text.split(".")))


def _pins(root):
    return {key: e.signature(root, key) for key in KEYS}


def _folder(work, value):
    e.require(re.fullmatch("[0-9a-f]{32}", value))
    inv.ident(work)
    return work / value


def _parents(root):
    root.mkdir()
    for key in KEYS:
        (root / key).parent.mkdir(parents=True, exist_ok=True)


def _copy(source, dest, pins):
    e.require(set(pins) == set(KEYS) and all(pins.values()) and _pins(source) == pins)
    _parents(dest)
    for key in KEYS:
        (dest / key).mkdir()
        for name, pin in inv.tree(source / key).items():
            path = dest / key / name
            if pin is None:
                path.mkdir()
            else:
                e.put(path, inv.read_plain(source / key / name))
    e.require(_pins(dest) == pins == _pins(source))


def _image(work, data):
    root = _folder(work, data["image"])
    e.require(_pins(root) == data["trees"], "版本副本校验失败，保留现场。")
    return root


def _seal(work, home, doc, release):
    version(release)
    e.require(e.bundle(home) == doc["bundle"] and e.signature(home, e.LAUNCH) == e.entry_tree(doc))
    doc.update(release=release, image=uuid.uuid4().hex, trees=_pins(home))
    _copy(home, _folder(work, doc["image"]), doc["trees"])
    e.require(e.bundle(home) == doc["bundle"] and e.signature(home, e.LAUNCH) == e.entry_tree(doc))
    return doc


def seal_install(work, home, doc):
    doc["history"] = []
    _seal(work, home, doc, RELEASE)


def _current(data):
    return {k: data[k] for k in FIELDS}


@contextmanager
def _build_root(work):
    """The transaction lease serializes builds. Never adopt a leftover directory."""
    # The pinned installer adds its own long stage name. Framework csc also needs
    # room for temporary files alongside /out, even below the Windows path limit.
    parent = inv.ident(work)
    root = work / "b"
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        raise e.Blocked("升级暂存目录已存在，请保留现场并运行 status。") from None
    identity = inv.ident(root)
    # Framework csc can create CSC<32 hex digits>.TMP beside the executable.
    # At a 144-unit transaction root, b/profile would put that file at 260.
    profile = root / "p"
    profile.mkdir(mode=0o700)
    build_id = inv.ident(profile)

    def check_identity():
        e.require(
            inv.ident(work) == parent and inv.ident(root) == identity and inv.ident(profile) == build_id,
            "升级暂存目录已变动，停止清理并保留现场。",
        )

    try:
        yield root, profile, build_id
    finally:
        check_identity()
        # Refuse links and extra streams, even when the root identity is unchanged.
        inv.tree(root)
        check_identity()
        shutil.rmtree(root)


def _build(work, home, tools):
    """A fresh build of the package's pinned release, never a download or an in-place upgrade."""
    with _build_root(work) as (root, profile, build_id):
        (profile / ".codex").mkdir()
        candidate.stage(root)
        config = ".codex/config.toml"
        e.put(profile / config, inv.read_plain(home / config))
        candidate.manage(root, profile, "install", False, build_id=build_id)
        try:
            candidate.manage(root, profile, "install", True, build_id=build_id)
        except ValueError as exc:
            raise e.Blocked(
                "升级暂存安装失败，尚未切换。请运行 status 并核对事务路径、编译器和依赖。"
            ) from exc
        bid = candidate.validate(root, profile, build_id=build_id)
        e.check_binding(profile)
        target = profile / e.TARGETS["runtime"] / fixed_entry.NAME
        entry = fixed_entry.build(profile / e.LAUNCH, target)
        fixed_entry.verify(profile / e.LAUNCH, target, entry)
        health._payload(profile)
        e.require(health.snapshot() == tools)
        saved = profile / e.STATE / "backup" / bid
        new = dict(
            bid=bid,
            entry=entry,
            tools=tools,
            backup_tree=e.digest(inv.tree(saved)),
            receipt=e.signature(profile, e.STATE + "/installed.json"),
            bundle=e.bundle(profile),
        )
        return _seal(work, profile, new, RELEASE)


def _protected(work, home, doc):
    e.require(doc["version"] == 2 and "entry" in doc)
    e.require(doc["home"] == list(inv.ident(home)))
    if doc["plan"] is not None:
        e.require(vault.is_private(work) and vault.is_private(work.parent))
    e.require(
        e.protected(home, rotating=doc.get("rotating")) == doc["stable"],
        "其他配置已变动，不会覆盖。请核对修改。",
    )
    e.check_settings(work, home, doc)
    for key in e.OLD:
        e.require(e.signature(work / "parked", key) == doc["old"][key])
        if key not in e.NEW and key != e.LAUNCH:
            e.require(not e.exists(home / key))
    e.require(candidate.verify(work) == doc["source"])
    original = vault.open_backup(work / "vault", doc["pin"])
    e.require(vault.fingerprint(original) == doc["base"] and original["home"] == str(home))
    inv.verify_copy(work / "verify-copy", original)


def _inspect(work, home, doc):
    """Permit replacement only of known managed names. Retain logs/cache in the private archive."""
    saved = _image(work, doc)
    damaged = dirty = False
    for key in KEYS:
        expected = inv.tree(saved / key)
        present = e.exists(home / key)
        actual = inv.tree(home / key) if present else {}
        if key == e.TARGETS["runtime"]:
            for name in tuple(actual):
                if name.startswith(TRANSIENT) and name not in expected:
                    dirty = True
                    del actual[name]
            if "policy.json" in actual:
                e.require(actual["policy.json"] == expected["policy.json"], "观察策略发生变化，已停止。")
        e.require(actual.keys() <= expected.keys(), "包含未纳管的文件，已保留现场。")
        damaged |= not present or actual != expected
    return damaged, dirty


def _undo(work, home, doc):
    """Reverse a switch even when the last successful rename preceded a process crash."""
    change = doc["pending"]
    tx = _folder(work, change["id"])
    old, new = tx / "previous", tx / "ready"
    for key in KEYS:
        e.guard(work, home)
        if not e.exists(new / key):
            e.move(home, new, key, change["after"][key], transaction=(work, home))
    for key in reversed(KEYS):
        e.guard(work, home)
        if e.exists(old / key):
            e.move(old, home, key, change["before"][key], transaction=(work, home))
    e.require(_pins(home) == change["before"] and _pins(new) == change["after"])
    e.require(not any(_pins(old).values()))
    del doc["pending"]
    e.record(work, doc, "handoff")


def _switch(work, home, doc, target, history, checkpoint, current, *, reverse):
    ident = uuid.uuid4().hex
    tx = _folder(work, ident)
    tx.mkdir()
    old, new = tx / "previous", tx / "ready"
    _parents(old)
    _copy(_image(work, target), new, target["trees"])
    e.guard(work, home)
    e.require(_pins(home) == current)
    _protected(work, home, doc)
    if not reverse:
        e.require(health.snapshot() == target["tools"], "依赖发生变化，需先核验版本。")
    doc["pending"] = dict(id=ident, before=current, after=target["trees"])
    e.record(work, doc, "switching")
    for i, key in enumerate(KEYS, 1):
        e.guard(work, home)
        if current[key]:
            e.move(home, old, key, current[key], transaction=(work, home))
        if checkpoint:
            checkpoint(f"parked-{i}")
    for i, key in enumerate(reversed(KEYS), 1):
        e.guard(work, home)
        e.move(new, home, key, target["trees"][key], transaction=(work, home))
        if checkpoint:
            checkpoint(f"published-{i}")
    e.require(_pins(home) == target["trees"] and _pins(old) == current)
    fixed_entry.verify(home / e.LAUNCH, home / e.TARGETS["runtime"] / fixed_entry.NAME, target["entry"])
    if reverse:
        # Restore precisely the sealed bytes. Never certify an older binding
        # as compatible with newer external tools or invoke the bound runtime.
        health._declarations(home)
    else:
        e.check_binding(home)
        e.require(health.inspect(home, target["tools"], target["entry"])["status"] == "ok")
    e.require(e.bundle(home) == target["bundle"])
    _protected(work, home, doc)
    e.guard(work, home)
    del doc["pending"]
    doc.update(target, history=history)
    # A cold swap archives the entire previous runtime including its slots.
    doc.pop("routing_pin", None)
    e.record(work, doc, "handoff")


def _session(work, home, plan, restoring):
    if plan is None:
        e.require(home == work / "profile")
        return nullcontext()
    return authorization.real_session(work, home, plan, restoring=restoring)


def perform(work, action, *, plan=None, checkpoint=None, expected_tools=None):
    """Maintenance of one verified initial transaction. Only a synthetic profile accepts fault injection."""
    e.require(action in {"repair", "update", "rollback", "uninstall"})
    if action == "update":
        e.require(candidate.ROUTE_SHA == candidate.GATE_SHA, "路由补丁包不能替换基础安装。")
    with e.exclusive(work):
        doc = e.load(work)
        original = doc["plan"]
        home = Path.home() if original is not None else work / "profile"
        reverse = action in {"rollback", "uninstall"}
        if original is not None:
            e.require(checkpoint is None and plan is not None and original["window_id"] == work.name)
            e.require(plan["window_id"] == work.name and original["scope"] == "observe")
        else:
            e.require(plan is None)
        if doc["phase"] == "switching":
            e.require(action == "rollback", "上次版本切换中断，请先运行 rollback。")
            with _session(work, home, original, True):
                _protected(work, home, doc)
                _undo(work, home, doc)
            return "recovered"
        if doc["phase"] != "handoff":
            e.require(reverse and doc["phase"] in {"prepared", "installing", "reverting"})
            e._restore(work, None)
            return "restored"
        remove = action == "uninstall" or (action == "rollback" and not doc.get("history"))
        try:
            with _session(work, home, plan, reverse):
                _protected(work, home, doc)
                if "routing_pin" in doc:
                    import online

                    # A missing facade must not prevent verified offline repair.
                    pointer = home / online.RUNTIME / online.AREA / "active.dpapi"
                    e.require(vault.sha(inv.read_plain(pointer)) == doc["routing_pin"], online.UNKNOWN)
                if "image" not in doc:
                    e.require(e.check_installation(work, home)["status"] == "ok", "旧记录需先通过原版核验。")
                    _seal(work, home, doc, "0.0.0")
                    doc["history"] = []
                    e.record(work, doc, "handoff")
                current, history = _current(doc), doc["history"]
                observed = _pins(home)
                damaged, dirty = _inspect(work, home, doc)
                e.require(_pins(home) == observed)
                if "routing_pin" in doc and action != "uninstall" and not (action == "repair" and damaged):
                    state = online.state(home, doc)
                    if action == "repair":
                        online._fixed(work, home, doc, forward=True)
                        return "healthy"
                    e.require(not state["history"], "请先在线回退路由，再切换基础组件。")
                tools = health.snapshot()
                rebind = action == "update" and tools != doc["tools"]
                e.require(not damaged or action == "repair" or rebind, "组件已变化，请先运行 repair。")
                if not reverse:
                    e.require(health.complete(tools) and (expected_tools is None or tools == expected_tools))
                if action == "update":
                    e.require(version(RELEASE) >= version(doc["release"]), "拒绝降级。请使用 rollback。")
                    if doc["release"] == RELEASE and tools == doc["tools"]:
                        return "current"
                    if original is not None:
                        authorization.require_forward()
                    target = _build(work, home, tools)
                    history = [*history, current]
                elif action == "repair" or remove:
                    if not damaged and not dirty and not remove:
                        e.require(
                            e.check_installation(work, home)["status"] == "ok",
                            "依赖变化需先审核并运行 update。",
                        )
                        return "healthy"
                    target = current
                else:
                    target, history = history[-1], history[:-1]
                if not remove or dirty:
                    _switch(work, home, doc, target, history, checkpoint, observed, reverse=reverse)
        except (Exception, KeyboardInterrupt) as failure:
            pending = e.load(work)
            if pending["phase"] != "switching":
                raise
            with _session(work, home, original, True):
                _undo(work, home, pending)
            raise e.Returned("版本操作异常，已核对并恢复操作前文件。") from failure
        if remove:
            e._restore(work, None)
            return "restored"
        if action == "rollback" and health.snapshot() != target["tools"]:
            return "incompatible"
        return action
