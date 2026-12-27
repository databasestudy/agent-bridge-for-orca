"""Windows only. Persistent first-install transaction, never writes Orca settings."""

import json
import os
import re
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

import candidate
import dynamic_config
import fixed_entry
import health
import inventory as inv
import personal
import vault

SHARED = ".agents/skills/orca-codex-orchestrator"
LINK = inv.LINKS + "/orca-codex-orchestrator"
LAUNCH = ".codex/worker-launcher"
STATE = ".orca-agent-bridge"
OLD = (LINK, SHARED, personal.OLD.rstrip("/"), personal.USER, personal.CONFIG, LAUNCH)
NEW = (personal.NEW.rstrip("/"), personal.USER, personal.CONFIG)
TARGETS = {
    "plugin": personal.MANAGED.rstrip("/"),
    "runtime": ".codex/orca-agent-bridge",
    "worker": ".codex/skills/orca-worker",
    "review": ".codex/skills/orca-review",
}
JOURNAL = "transaction.dpapi"


class Blocked(ValueError):
    """Only fixed, non-personal messages are shown by the console."""


class Returned(Exception):
    """A forward operation failed and the original state was verified."""


def require(ok, why="文件身份、摘要或位置已变化，保留现场。"):
    if not ok:
        raise Blocked(why)


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def digest(value):
    return vault.sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def put(path, contents):
    inv.ident(path.parent)
    with path.open("xb") as f:
        f.write(contents)
        f.flush()
        os.fsync(f.fileno())


def record(work, data, phase):
    data["phase"] = phase
    temp = work / (uuid.uuid4().hex + ".pending")
    put(temp, vault.dpapi(json.dumps(data).encode(), True))
    dest = work / JOURNAL
    if phase == "prepared":
        temp.rename(dest)
    else:
        require(load(work)["pin"] == data["pin"])
        temp.replace(dest)
    require(load(work) == data)


def load(work):
    raw = vault.dpapi(inv.read_plain(work / JOURNAL), False)
    d = personal.strict(raw)
    require(d["version"] in (1, 2) and d["work"] == list(inv.ident(work)))
    require(d["source"] in candidate.SOURCES)
    if d["version"] == 2:
        require(health.complete(d["tools"]) and "exposed" not in d)
        require(d["phase"] != "handoff" or "entry" in d)
    else:
        require("entry" not in d)
    return d


@contextmanager
def exclusive(work):
    """The kernel releases the exclusive lease after the last writer exits."""
    candidate._check_work(work)
    from lease import hold

    # All live window IDs share a single account lock. Sandboxes never touch it.
    real_root = Path.home() / "OrcaBridgeMaintenance"
    lock = (real_root if work.parent == real_root else work) / "maintenance.lock"
    from contextlib import ExitStack

    with ExitStack() as locks:
        try:
            locks.enter_context(hold(lock))
        except (ValueError, OSError):
            raise Blocked("另一进程占用维护锁或锁文件异常。") from None
        yield


def guard(work, home):
    if home != work / "profile":
        from authorization import check_live

        check_live(work, home)
    inv.ident(work)
    inv.ident(home)


def signature(root, key):
    path = root / key
    inv.ident(path.parent)
    if not exists(path):
        return None
    if key == LINK:
        require(path.is_junction() and not path.is_symlink())
        return digest(["junction", os.readlink(path)])
    if path.is_dir():
        return digest(inv.tree(path))
    return vault.sha(inv.read_plain(path))


def _rename_directory(work, home, source, target, verify):
    """Retry only the Windows rename, never a partially executed transaction."""

    def identities():
        return inv.ident(source), inv.ident(source.parent), inv.ident(target.parent)

    original = identities()
    delays = (0.05, 0.1, 0.2)
    for attempt in range(len(delays) + 1):
        if attempt:
            time.sleep(delays[attempt - 1])
            guard(work, home)
            require(identities() == original and not exists(target))
            verify()
        try:
            source.rename(target)  # Windows never replaces an existing destination.
            return
        except PermissionError as exc:
            # An open descendant can yield access denied instead of a sharing violation.
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == len(delays):
                raise


def move(src, dst, key, expected, *, transaction=None):
    def verify():
        require(expected and signature(src, key) == expected and signature(dst, key) is None)

    verify()
    if transaction is None:
        (src / key).rename(dst / key)
    else:
        _rename_directory(*transaction, src / key, dst / key, verify)
    require(signature(dst, key) == expected and signature(src, key) is None)


def neighbors(home, settings=None):
    """Keep unrelated plugins in place. Their exact trees are part of the reviewed baseline."""
    plugins = home / ".gemini/config/plugins"
    inv.ident(plugins)
    result = {}
    for folder in plugins.iterdir():
        if folder.name in ("personal-guardrails", "personal-workflow", "orca-agent-bridge"):
            continue
        inv.ident(folder)
        files = inv.tree(folder)
        meta = personal.strict(inv.read_plain(folder / "plugin.json"))
        require(
            meta.get("name") == folder.name
            and set(meta)
            <= {
                "name",
                "displayName",
                "description",
                "version",
                "author",
                "category",
                "homepage",
                "keywords",
                "license",
                "logo",
                "repository",
                "suggestedPrompts",
            },
            "附加插件的声明不明确，需重新审阅。",
        )
        for rel in files:
            low = rel.lower()
            require(
                not any(
                    x in low
                    for x in (
                        "orca-worker",
                        "orca-review",
                        "orca-codex-orchestrator",
                        "dispatch_guard",
                        "profile_gate",
                        "worker-launcher",
                        "orca-agent-bridge",
                    )
                ),
                "附加插件可能存在同名技能或重复门禁。",
            )
            if low.split("/")[-1] == "hooks.json":
                raw = inv.read_plain(folder / rel)
                require(
                    rel in ("hooks.json", "hooks/hooks.json")
                    and not any(
                        key in raw.lower()
                        for key in (
                            b"pretooluse",
                            b"run_command",
                            b"dispatch",
                            b"worker-start",
                            b"orca",
                            b"codex",
                        )
                    ),
                    "附加插件可能存在派单门禁。",
                )
                declarations = personal.strict(raw)
                require(
                    len(declarations) == 1
                    and all(
                        isinstance(row, dict) and set(row) == {"SessionStart"}
                        for row in declarations.values()
                    ),
                    "附加 Hook 类型未经核对。",
                )
                if settings is not None:
                    require(settings.get(folder.name, {}).get("enabled") is False, "附加 Hook 未确认停用。")
        result[folder.name] = digest(files)
    return result


def baseline(data, others):
    """Exclude user-entered host metadata, which is recorded separately at handoff."""
    return digest([vault.fingerprint(dict(data, ui={}, home="")), others])


def protected(home, *, rotating=False):
    """Fingerprint the non-migrating part of the explicit backup scope."""
    snapshot = {}
    for folder in inv.DIRS:
        if folder in OLD:
            continue
        inv.ident(home / folder)
        for child in (home / folder).iterdir():
            key = child.relative_to(home).as_posix()
            if key not in OLD and key not in TARGETS.values():
                snapshot[key] = signature(home, key)
    for key in inv.FILES:
        if key not in OLD:
            if rotating and key == dynamic_config.CONFIG:
                snapshot[key] = vault.sha(dynamic_config.normalize(inv.read_plain(home / key)))
            else:
                snapshot[key] = signature(home, key)
    inv.ident(home / inv.LINKS)
    for link in (home / inv.LINKS).iterdir():
        key = link.relative_to(home).as_posix()
        if key != LINK:
            require(link.is_junction() and link.resolve(strict=True) == home / ".agents/skills" / link.name)
            snapshot[key] = os.readlink(link)
    for key in inv.ABSENT:
        if key not in (*NEW, *TARGETS.values(), STATE, STATE + "/installed.json"):
            require(not exists(home / key))
    other = neighbors(home)
    if other:
        snapshot["other_plugins"] = other
    return digest(snapshot)


def prepare(work, home, ui, plan, expected_tools):
    require(candidate.ROUTE_SHA == candidate.GATE_SHA, "路由补丁包不能用于基础安装。")
    guard(work, home)
    if plan is not None:
        from authorization import require_forward

        require_forward()
        require(vault.is_private(work) and vault.is_private(work.parent))
        # The account lock is held. A previous unresolved transaction may not
        # be superseded simply by choosing a different maintenance identifier.
        for previous in work.parent.iterdir():
            if previous != work and re.fullmatch("[0-9a-f]{32}", previous.name):
                inv.ident(previous)
                if exists(previous / JOURNAL):
                    require(load(previous)["phase"] == "restored", "请先核对上一次未完成的维护记录。")
    require(not exists(work / JOURNAL) and not exists(work / "parked"), "维护编号已使用，请保留原记录。")
    tools = health.snapshot()
    require(health.complete(tools), "无法确认依赖程序版本或文件，请先复核。")
    require(expected_tools is None or tools == expected_tools, "依赖程序版本变化，停止迁移。")
    # A legacy menu plan only authorizes the unmodified release. The patched
    # release is identified separately by the confirmed CLI plan.
    if plan is not None and plan["candidate"] == candidate.MENU_LABEL:
        candidate._extract(work, candidate._read_archive(), candidate.SOURCE)
    else:
        require(plan is None or plan["candidate"] == candidate.LABEL)
        candidate.stage(work)
    candidate.doctors(work, home, True)
    data = inv.capture(home, ui)
    rotating = ui.get("capture") == "fixed"
    require(ui["command"] == str(home / LAUNCH / "launcher-v2.exe"))
    require(data["links"].get(LINK) == SHARED)
    require(personal.strict(data["files"][LAUNCH + "/policy.json"]) == {"mode": "enabled"})
    other = neighbors(home, personal.strict(data["files"][personal.CONFIG])["plugins"])
    if plan is None:
        require(not other, "演练入口拒绝未审阅的额外插件。")
    if plan is not None:
        require(
            vault.sha(data["files"][personal.OLD + "rules/AGENTS.md"]) == plan["rules_sha256"],
            "个人规则和审阅时的文件摘要不符。",
        )
        compared = dynamic_config.snapshot(data) if rotating else data
        require(
            baseline(compared, other) == plan["baseline_sha256"], "原件或其他插件与审阅基线不同，请先核对。"
        )
    files = personal.derive(home, data["files"])
    hook = personal.MANAGED + "hooks.json"
    files[hook] = inv.read_plain(work / "source/hooks.json")
    if plan and plan["rules"] == "align-reviewed":
        files = personal.align_reviewed(files)
    require(
        personal.audit(files) == {"dispatch": 1, "stale_text": 0, "legacy_option": False},
        "个人规则仍有旧引用，需要先完成 W3c 审阅。",
    )
    require(
        set(personal.strict(files[personal.USER])["orca-status"])
        == {"PreInvocation", "PostInvocation", "Stop", "PreToolUse", "PostToolUse"}
    )
    del files[hook]
    pin = vault.save(work / "vault", data)
    # Reconstruct independently from the encrypted bytes, including missing items and junctions.
    restored = vault.open_backup(work / "vault", pin)
    require(inv.restore_copy(work / "verify-copy", restored) == data)
    ready = work / "ready"
    parked = work / "parked"
    for root, keys in ((ready, NEW), (parked, OLD)):
        root.mkdir()
        for key in keys:
            (root / key).parent.mkdir(parents=True, exist_ok=True)
    for key, raw in files.items():
        inv.safe_key(key)
        (ready / key).parent.mkdir(parents=True, exist_ok=True)
        put(ready / key, raw)
    require(all(inv.read_plain(ready / k) == v for k, v in files.items()))
    doc = dict(
        version=2,
        tools=tools,
        work=list(inv.ident(work)),
        home=list(inv.ident(home)),
        plan=plan,
        pin=pin,
        source=candidate.verify(work),
        base=vault.fingerprint(data),
        rotating=rotating,
        stable=protected(home, rotating=rotating),
        old={k: signature(home, k) for k in OLD},
        new={k: signature(ready, k) for k in NEW},
    )
    require(all(doc["old"].values()) and all(doc["new"].values()))
    guard(work, home)
    require(inv.capture(home, ui) == data and neighbors(home) == other)
    record(work, doc, "prepared")
    return doc


def settings_pin(work, home, d):
    """Only an authenticated original can establish the post-install baseline."""
    key = personal.CONFIG
    raw = inv.read_plain(home / key)
    actual = vault.sha(raw)
    if actual != d["new"][key]:
        reason = "个人设置有变化，已保留。"
        require(
            d["version"] == 2 and d.get("rotating") and d["phase"] in ("handoff", "switching", "routing"),
            reason,
        )
        original = inv.read_plain(work / "parked" / key)
        require(vault.sha(original) == d["old"][key], reason)
        expected = personal.migrated_config(original)
        require(vault.sha(personal.encode(expected)) == d["new"][key], reason)
        require(personal.registered(expected, raw), reason)
    return actual


def check_settings(work, home, d):
    for key in NEW:
        if key == personal.CONFIG:
            settings_pin(work, home, d)
        else:
            require(signature(home, key) == d["new"][key], "个人设置有变化，已保留。")


def recovery_pins(d):
    # Never move a file under a semantic comparison. After the first recovery
    # checkpoint, even a whitespace change to the registered file must stop us.
    pins = d["new"].copy()
    if "reverting_config" in d:
        pins[personal.CONFIG] = d["reverting_config"]
    return pins


def positions(work, home, d):
    """Accept only a reachable prefix of the moves, with a special early return of the old launcher."""
    old, new = d["old"], recovery_pins(d)
    require(set(old) == set(OLD) and set(new) == set(NEW))
    require(d["home"] == list(inv.ident(home)) and protected(home, rotating=d.get("rotating")) == d["stable"])
    parked, ready = work / "parked", work / "ready"
    taken = {k for k in OLD if exists(parked / k)}
    added = {k for k in NEW if not exists(ready / k)}
    require(taken == set(OLD[: len(taken)]) and added == set(NEW[: len(added)]))
    require(not added or taken.issuperset(OLD[:-1]))
    for key in OLD:
        require(signature(parked, key) == (old[key] if key in taken else None))
    for key in NEW:
        require(signature(ready, key) == (None if key in added else new[key]))
    # The journal is flushed before publication. Either side of this rename is
    # recoverable, even if the process never recorded a successful handoff.
    published = "entry" in d and not exists(ready / LAUNCH)
    if "entry" in d:
        if published:
            require(taken == set(OLD) and added == set(NEW))
        else:
            require(signature(ready, LAUNCH) == entry_tree(d))
    for key in set(OLD + NEW):
        wanted = new[key] if key in added else None if key in taken else old.get(key)
        if published and key == LAUNCH:
            wanted = entry_tree(d)
        require(signature(home, key) == wanted)
    return taken, added


def bundle(home):
    """Include even mutable runtime paths. An unexpected write blocks removal."""
    return digest({key: signature(home, key) for key in (*TARGETS.values(), STATE)})


def audit(home):
    active = {}
    for path in [
        home / personal.USER,
        home / personal.CONFIG,
        home / personal.MANAGED / "hooks.json",
        home / personal.NEW / "hooks.json",
        *(home / personal.NEW / k for k in personal.SAME),
    ]:
        active[path.relative_to(home).as_posix()] = inv.read_plain(path)
    require(personal.audit(active) == {"dispatch": 1, "stale_text": 0, "legacy_option": False})


def entry_tree(doc):
    require(re.fullmatch("[0-9a-f]{64}", doc["entry"]))
    return digest({fixed_entry.NAME: doc["entry"]})


def check_binding(home):
    # The npm installation on PATH may differ from the one the compiler selected.
    binding = personal.strict(inv.read_plain(home / TARGETS["runtime"] / "binding.json"))
    require(
        all(Path(binding[k]) == health._files(k)[0] for k in ("orca", "codex", "python")),
        "依赖程序与启动器实际绑定不符，停止迁移。",
    )


def check_installation(work, home):
    """Read a committed baseline only. Never learn from the possibly changed installation."""
    d = load(work)
    require(d["version"] == 2 and d["phase"] == "handoff" and d["home"] == list(inv.ident(home)))
    require(signature(home, STATE + "/installed.json") == d["receipt"])
    require(signature(home, LAUNCH) == entry_tree(d))
    check_settings(work, home, d)
    result = health.inspect(home, d["tools"], d["entry"])
    if result["status"] == "ok":
        check_binding(home)
    if bundle(home) != d["bundle"] or protected(home, rotating=d.get("rotating")) != d["stable"]:
        result["lines"].append("检测到初装后变化，不能自动撤回。保留日志与现场，先核对恢复条件。")
        if result["status"] == "ok":
            result["status"] = "drift"
    require(load(work) == d and signature(home, STATE + "/installed.json") == d["receipt"])
    return result


def publish_entry(work, home, doc, step):
    """Keep the immutable candidate unchanged. This extra file belongs to maintenance only."""
    ready = work / "ready"
    target = home / TARGETS["runtime"] / fixed_entry.NAME
    guard(work, home)
    check_binding(home)
    (ready / LAUNCH).parent.mkdir(exist_ok=True)
    doc["entry"] = fixed_entry.build(ready / LAUNCH, target)
    doc["receipt"] = signature(home, STATE + "/installed.json")
    require(signature(ready, LAUNCH) == entry_tree(doc) and bundle(home) == doc["bundle"])
    record(work, doc, "installing")
    step("entry-ready")
    guard(work, home)
    move(ready, home, LAUNCH, entry_tree(doc))
    step("entry-published")
    fixed_entry.verify(home / LAUNCH, target, doc["entry"])
    result = health.inspect(home, doc["tools"], doc["entry"])
    require(result["status"] == "ok", "版本或入口核验未通过，停止迁移。")


def install(work, ui, *, plan=None, checkpoint=None, expected_tools=None):
    home = Path.home() if plan is not None else work / "profile"
    require(plan is None or checkpoint is None)
    with exclusive(work):
        session = nullcontext()
        if plan is not None:
            from authorization import real_session

            session = real_session(work, home, plan, restoring=False)
        doc = None

        def step(name):
            if checkpoint is not None:
                checkpoint(name)

        try:
            with session:
                doc = prepare(work, home, ui, plan, expected_tools)
                step("prepared")
                require(positions(work, home, doc) == (set(), set()))
                require(vault.fingerprint(vault.open_backup(work / "vault", doc["pin"])) == doc["base"])
                for idx, key in enumerate(OLD):
                    guard(work, home)
                    move(home, work / "parked", key, doc["old"][key])
                    step(f"park-{idx + 1}")
                for idx, key in enumerate(NEW):
                    guard(work, home)
                    move(work / "ready", home, key, doc["new"][key])
                    step(f"place-{idx + 1}")
                require(positions(work, home, doc) == (set(OLD), set(NEW)))
                candidate.doctors(work, home, False)
                candidate.manage(work, home, "install", False)
                step("preview")
                require(positions(work, home, doc) == (set(OLD), set(NEW)))
                require(vault.fingerprint(vault.open_backup(work / "vault", doc["pin"])) == doc["base"])
                record(work, doc, "installing")
                candidate.manage(work, home, "install", True)
                step("installed")
                doc["bid"] = candidate.validate(work, home)
                doc["bundle"] = bundle(home)
                doc["backup_tree"] = digest(inv.tree(home / STATE / "backup" / doc["bid"]))
                candidate.doctors(work, home, False)
                audit(home)
                require(positions(work, home, doc) == (set(OLD), set(NEW)))
                require(bundle(home) == doc["bundle"])
                publish_entry(work, home, doc, step)
                step("verified")
                guard(work, home)
                require(positions(work, home, doc) == (set(OLD), set(NEW)))
                require(not exists(work / "ready" / LAUNCH) and bundle(home) == doc["bundle"])
                require(health.snapshot() == doc["tools"], "依赖程序版本已变化，不交付验收。")
                if doc["rotating"]:
                    import lifecycle

                    lifecycle.seal_install(work, home, doc)
                guard(work, home)
                record(work, doc, "handoff")
        except (Exception, KeyboardInterrupt) as error:
            if doc is None:
                raise
            _restore(work, None)
            raise Returned("已验证恢复原状。") from error


def restore(work, *, confirm=None):
    with exclusive(work):
        _restore(work, confirm)


def _restore(work, confirm):
    doc = load(work)
    plan = doc["plan"]
    home = Path.home() if plan is not None else work / "profile"
    session = nullcontext()
    if plan is not None:
        from authorization import real_session

        session = real_session(work, home, plan, restoring=True)
    with session:
        recover(work, home, doc, confirm)


def _verified_archive(root, d):
    inv.ident(root)
    require({p.name for p in root.iterdir()} == {"backup", "archive"})
    for part in ("backup", "archive"):
        inv.ident(root / part)
        children = list((root / part).iterdir())
        require(len(children) == 1 and re.fullmatch("[0-9a-f]{32}", children[0].name))
    archived = next((root / "archive").iterdir())
    require(digest(inv.tree(root / "backup" / d["bid"])) == d["backup_tree"] == digest(inv.tree(archived)))
    return archived.name


def recover(work, home, d, confirm):
    guard(work, home)
    require(candidate.verify(work) == d["source"])
    data = vault.open_backup(work / "vault", d["pin"])
    require(vault.fingerprint(data) == d["base"] and data["home"] == str(home))
    if d["plan"] is not None:
        require(vault.is_private(work.parent) and vault.is_private(work))
    inv.verify_copy(work / "verify-copy", data)
    if d["phase"] == "handoff" and d["version"] == 2:
        pin = settings_pin(work, home, d)
        if pin != d["new"][personal.CONFIG]:
            # Saved by the reverting checkpoint before the first rename.
            d["reverting_config"] = pin
    taken, added = positions(work, home, d)
    state = home / STATE
    phase = d["phase"]
    compare = dynamic_config.snapshot if d.get("rotating") else lambda data: data
    if phase == "restored":
        require(compare(inv.capture(home, data["ui"])) == compare(data))
        return
    require(phase in ("prepared", "installing", "handoff", "reverting"))
    installed = exists(state / "installed.json")
    targets = [exists(home / k) for k in TARGETS.values()]
    require(all(v == installed for v in targets), "候选组件和安装清单不一致。")
    if installed:
        require(phase != "prepared" and len(added) == len(NEW))
        if "bundle" not in d:
            require(phase == "installing" and LAUNCH in taken)
            d["bid"] = candidate.validate(work, home)
            d["bundle"] = bundle(home)
            d["backup_tree"] = digest(inv.tree(state / "backup" / d["bid"]))
            record(work, d, phase)
        require(bundle(home) == d["bundle"])
        if phase == "handoff" and d["version"] == 2:
            # The next rename makes a handoff incomplete. Persist the recovery
            # intent before either the fixed entry or the old launcher moves.
            guard(work, home)
            record(work, d, "reverting")
        # The original validator expects a vacant legacy path. Only withdraw
        # this transaction's exact pinned image, and only after checking drift.
        if "entry" in d and not exists(work / "ready" / LAUNCH):
            guard(work, home)
            move(home, work / "ready", LAUNCH, entry_tree(d))
        if LAUNCH in taken:
            require(candidate.validate(work, home) == d["bid"])
        candidate.manage(work, home, "rollback", False)
    else:
        require(phase != "handoff")
        if "bid" not in d and phase in ("installing", "reverting"):
            from failed_stage import retain

            retain(work, home, d, lambda: record(work, d, phase), lambda: guard(work, home))
        require(phase == "reverting" or not exists(state))
        require("bid" not in d or phase == "reverting")
    if LAUNCH in taken:
        guard(work, home)
        move(work / "parked", home, LAUNCH, d["old"][LAUNCH])
    if installed and d.get("exposed"):
        require(
            confirm and confirm(data["ui"]) is True,
            "旧启动器已就位。先在 Orca 设置中恢复并核对旧入口、参数与权限，再继续。",
        )
    guard(work, home)
    positions(work, home, d)
    record(work, d, "reverting")
    if installed:
        require(bundle(home) == d["bundle"])
        candidate.manage(work, home, "rollback", True)
    if "bid" in d:
        require(exists(state) != exists(work / "settled"))
        root = state if exists(state) else work / "settled"
        archived = _verified_archive(root, d)
        if root == state:
            guard(work, home)
            _rename_directory(
                work, home, state, work / "settled", lambda: require(_verified_archive(state, d) == archived)
            )
    else:
        require(not exists(state) and not exists(work / "settled"))
    taken, added = positions(work, home, d)
    for key in reversed(NEW):
        if key in added:
            guard(work, home)
            move(home, work / "ready", key, recovery_pins(d)[key])
    for key in reversed(OLD):
        if key in taken:
            guard(work, home)
            move(work / "parked", home, key, d["old"][key])
    candidate.doctors(work, home, True)
    require(compare(inv.capture(home, data["ui"])) == compare(data))
    record(work, d, "restored")
