"""Local CLI. Explicit online commands cannot authorize any offline changes."""

import os
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization
import candidate
import chain
import dynamic_config
import engine
import fixture
import health
import inventory
import lease
import lifecycle
import occupancy
import online
import personal
import vault
import wait_exit
import wizard

MUTATING = {
    "install": "安装并迁移旧版",
    "update": "更新到本包版本并核验依赖绑定",
    "repair": "从本机已验证副本修复受管组件",
    "rollback": "撤回上一轮切换，首次安装则恢复原件",
    "uninstall": "卸载并恢复最初的旧版配置",
}
RESULTS = {
    "install": "安装和入口自检通过",
    "current": "已经是本包版本，无需更新",
    "repair": "已修复受管组件并核对",
    "healthy": "组件核对通过，无需修复",
    "update": "版本切换和入口自检通过",
    "rollback": "已返回上一版本",
    "recovered": "已恢复到中断前的文件状态。请运行 status 核对",
    "incompatible": "已回退到上一版文件。外部工具与当时不同，暂停使用并检查依赖",
    "restored": "已卸载并恢复安装前的原件、联接和缺项",
}
ONLINE = {"online-update": "update", "online-rollback": "rollback"}
ROUTE_RESULTS = {
    "current": "已是当前路由版本。",
    "updated": "在线切换成功。新会话使用新版，已绑定会话保持原版。",
    "rolled-back": "已回退在线路由。新会话使用上一版，已绑定会话不变。",
    "recovered": "已恢复到在线切换前的状态。请使用 status 核对。",
}


def metadata(home):
    return {"command": str(home / engine.LAUNCH / "launcher-v2.exe"), "capture": "fixed"}


def review(home):
    """Preflight the exact proposed edits before prompting. Preserve UI settings by construction."""
    data = inventory.capture(home, metadata(home))
    other = engine.neighbors(home, personal.strict(data["files"][personal.CONFIG])["plugins"])
    engine.require(personal.strict(data["files"][engine.LAUNCH + "/policy.json"]) == {"mode": "enabled"})
    derived = personal.derive(home, data["files"])
    derived[personal.MANAGED + "hooks.json"] = candidate._read_archive()["hooks.json"]
    result = personal.audit(derived)
    rules = "keep-reviewed"
    if result["stale_text"] or result["legacy_option"]:
        personal.align_reviewed(derived)
        rules = "align-reviewed"
    return dict(
        baseline_sha256=engine.baseline(dynamic_config.snapshot(data), other),
        rules_sha256=vault.sha(data["files"][personal.OLD + "rules/AGENTS.md"]),
        rules=rules,
    )


def new_plan(base, ident=None):
    now = datetime.now().astimezone().replace(microsecond=0)
    return dict(
        **base,
        operator="local-interactive",
        window_id=ident or uuid.uuid4().hex,
        starts_at=now.isoformat(),
        stop_changes_at=(now + timedelta(minutes=15)).isoformat(),
        ends_at=(now + timedelta(minutes=30)).isoformat(),
        candidate=candidate.LABEL,
        scope="observe",
        permissions_reviewed=True,
        queue_reviewed=True,
        recovery_rehearsed=True,
    )


def active(home):
    root = home / "OrcaBridgeMaintenance"
    if not engine.exists(root):
        return None
    inventory.ident(root)
    engine.require(vault.is_private(root), "维护目录权限异常。")
    choices = []
    for path in root.iterdir():
        if not re.fullmatch("[0-9a-f]{32}", path.name):
            continue
        inventory.ident(path)
        engine.require(vault.is_private(path))
        if engine.exists(path / engine.JOURNAL):
            doc = engine.load(path)
            engine.require(doc["plan"] and doc["plan"]["window_id"] == path.name)
            engine.require(doc["home"] == list(inventory.ident(home)))
            if doc["phase"] != "restored":
                choices.append(path)
    engine.require(len(choices) <= 1, "有多个未结清记录，已停止，请先核对。")
    if not choices:
        return None
    return choices[0]


def tools_status():
    tools = health.snapshot()
    for key, label in health.TOOLS.items():
        item = tools.get(key)
        print(f"  {label}  " + ((item["version"] or "文件已识别") if item else "未能核对"))
    return tools


def status(home):
    work = active(home)
    tools = tools_status()
    if work is None:
        if any(engine.exists(home / key) for key in (*engine.TARGETS.values(), engine.STATE)):
            print("检测到其他安装或不完整状态，没有对应维护记录。请勿直接覆盖。")
            return 4
        old = home / engine.LAUNCH / "launcher-v2.exe"
        print("未安装新版。检测到旧启动器。" if engine.exists(old) else "未检测到受管安装或旧启动器。")
        return 0 if health.complete(tools) else 4
    doc = engine.load(work)
    if doc["phase"] == online.PENDING:
        print("在线切换未完成，请用同一包执行 online-rollback。无需停止应用。")
        return 4
    if doc["phase"] != "handoff":
        print("上次操作未完成，请保持相关应用退出，执行 rollback。")
        return 4
    print("已安装基础版本", doc.get("release", "旧版"), "可回退版本数", len(doc.get("history", [])))
    report = engine.check_installation(work, home)
    if report["status"] == "drift" and "image" in doc:
        damaged, dirty = lifecycle._inspect(work, home, doc)
        if dirty and not damaged and engine.protected(home, rotating=doc.get("rotating")) == doc["stable"]:
            report["status"] = "ok"
            report["lines"][-1] = "检测到运行日志或缓存。维护时将保存在本机专用目录。"
    for line in report["lines"]:
        print(line)
    observed = chain.observe(home)
    print(observed["line"])
    if "image" in doc:
        lifecycle._image(work, doc)
    if report["status"] != "ok" or observed["status"] == "bypass":
        print("当前检查未通过，暂停在线更新。请核对差异，基础组件维护须在独立窗口退出应用后执行。")
        return 4
    if online.supported(home, doc):
        current = online.state(home, doc)
        print("当前路由版本", current["active"]["version"], "可在线回退版本数", len(current["history"]))
    _, reason = online.plan(work, home, doc, "update")
    print(reason)
    return 0


class Trace:
    """Write only predefined event codes. Never record a command line, setting, username or exception text."""

    def __init__(self, root):
        if not engine.exists(root):
            vault.private_dir(root)
        inventory.ident(root)
        engine.require(vault.is_private(root))
        self.path = root / ("cli-" + uuid.uuid4().hex + ".log")
        self.file = self.path.open("xb")
        self.stage = "start"

    def note(self, event):
        engine.require(re.fullmatch("[a-z0-9-]{1,48}", event))
        self.stage = event
        row = f"{datetime.now().astimezone().isoformat(timespec='seconds')} {event}\n"
        self.file.write(row.encode("ascii"))
        self.file.flush()
        os.fsync(self.file.fileno())


def wait(plan, log):
    print("已进入等待。保存工作并正常退出下列程序，按 Q 或 Esc 可取消。", flush=True)
    log.note("waiting")
    next_report = time.monotonic() + 15

    def check():
        nonlocal next_report
        remaining = wizard._wait_check(plan) - authorization.CHECK_MARGIN_SECONDS
        if time.monotonic() >= next_report:
            print(f"仍在核对占用，距停止新变更约 {remaining} 秒。按 Q 取消。", flush=True)
            next_report = time.monotonic() + 15

    def event(name):
        log.note(name)
        if name == "quiet":
            print("暂时空闲，正在连续复核 5 秒。", flush=True)
        if name == "ready":
            print("空闲复核通过。操作结束前请勿重开应用。", flush=True)

    def busy(reason):
        print("等待中  " + reason, flush=True)
        if "Codex" in reason:
            log.note("owner-codex")
        if "Orca" in reason:
            log.note("owner-orca")
        for marker, code in (
            ("飞书", "feishu"),
            ("占用", "file"),
            ("技能", "skill"),
            ("重新核实", "resample"),
            ("Antigravity", "antigravity"),
            ("启动器", "launcher"),
        ):
            if marker in reason:
                log.note("owner-" + code)

    wait_exit.wait_until_idle(check, lambda: occupancy.ensure_idle(Path.home()), event, on_busy=busy)


def _initial(home, plan, tools):
    work = home / "OrcaBridgeMaintenance" / plan["window_id"]
    with authorization.real_session(work, home, plan, restoring=False):
        engine.require(vault.is_private(work.parent) and not engine.exists(work))
        vault.private_dir(work)
    engine.install(work, metadata(home), plan=plan, expected_tools=tools)
    try:
        wizard.handoff(plan)
    except engine.Blocked as error:
        engine.restore(work)
        raise engine.Returned from error
    return "install"


def _route(work, doc, action):
    try:
        result = online.perform(work, action, expected=doc)
    except engine.Returned:
        print("在线切换异常，已恢复先前的路由。请用 status 核对。")
        return 3
    print(ROUTE_RESULTS[result])
    return 0


def online_only(action):
    """No arbitrary version, path, command, policy or fallback to the offline writer."""
    home = Path.home()
    authorization.online_account(home)
    with lease.foreground(home):
        work = active(home)
        engine.require(work, "没有受管安装，无法在线切换。")
        doc = engine.load(work)
        decision, reason = online.plan(work, home, doc, action)
        print(reason)
        if decision not in ("current", "online"):
            print("本次未执行切换。在线命令不会自动进入停机维护。")
            return 4
        return _route(work, doc, action)


def _execute(home, action, log):
    log.note("preflight")
    work = active(home)
    if action == "install":
        if work:
            print("已有维护记录。请先检查状态，更新请用 update。")
            return status(home)
        engine.require(candidate.ROUTE_SHA == candidate.GATE_SHA, "路由补丁包不能用于基础安装。")
        base = review(home)
        if base["rules"] == "align-reviewed":
            print("个人规则仅按已审阅的第 24、28 行三处调整，保留原件。")
    else:
        engine.require(work, "没有找到受管安装，不会对其他目录进行操作。")
        old = engine.load(work)
        if old["phase"] not in {"handoff", "restored"}:
            engine.require(action == "rollback", "上次维护未完成，请先运行 rollback。")
        base = {k: old["plan"][k] for k in ("baseline_sha256", "rules_sha256", "rules")}
        print("已安装基础版本", old.get("release", "旧版"))
        decision, reason = online.plan(work, home, old, action)
        print(reason)
        if decision == "older":
            return 4
        if decision == "current":
            return status(home)
        if decision == "online":
            if input("仅切换新会话的路由，无需退出应用。确认继续？[y/N] ").strip().casefold() != "y":
                raise wizard.Cancelled()
            log.note("online")
            return _route(work, old, action)
        if action == "update":
            if "routing_pin" in old and online.supported(home, old):
                engine.require(not online.state(home, old)["history"], "请先在线回退路由，再切换基础组件。")
            engine.require(candidate.ROUTE_SHA == candidate.GATE_SHA, "路由补丁包不能替换基础安装。")
        if action == "repair" and "routing_pin" in old:
            print("受损基础组件修复会归档全部在线版本与会话绑定，并回到内置路由。")
    tools = tools_status()
    reverse = action in {"rollback", "uninstall"}
    if not reverse:
        engine.require(health.complete(tools), "有依赖无法核验。请先修复依赖。")
    if work and not reverse and tools != old.get("tools"):
        print("检测到依赖或程序位置变化。update 将按当前依赖重新构建并核验，请先确认其来源和兼容性。")
    print(MUTATING[action], "。保留原 Orca 启动路径、参数、环境和权限。", sep="")
    print("请确认已授权本次操作、已做恢复演练，已核对原入口、空环境、权限和设置。")
    print("确认所有任务、代理、保留终端和写入均已停止。确认后开始 15 分钟操作及验收，另留 15 分钟恢复。")
    log.note("confirm")
    if input("确认继续？[y/N] ").strip().casefold() != "y":
        raise wizard.Cancelled()
    plan = new_plan(base, work.name if work else None)
    with authorization.confirmed_plan(plan):
        print("验收截止", plan["stop_changes_at"], "前两分钟停止新变更。")
        wait(plan, log)
        log.note("recheck")
        engine.require(
            active(home) == work and (reverse or health.snapshot() == tools), "等待期间依赖或维护记录有变化。"
        )
        if work is None:
            engine.require(review(home) == base, "等待期间有配置变动，未开始替换。")
            log.note("installing")
            print("正在备份、验证恢复副本并安装。", flush=True)
            result = _initial(home, plan, tools)
        else:
            engine.require(engine.load(work) == old)
            log.note("maintaining")
            result = lifecycle.perform(work, action, plan=plan, expected_tools=tools)
        log.note(result)
        print(RESULTS[result] + "。")
        if result == "incompatible":
            return 4
        if result in {"update", "install", "rollback", "repair"}:
            print("现在可以重开 Orca 和 Codex 进行验收。尚未验证实际派单，请勿自动重发任务。")
        return 0


def _reason(error):
    if isinstance(error, KeyboardInterrupt):
        return "interrupt"
    if isinstance(error, OSError):
        return "io"
    reason = str(error)
    for keyword, code in (
        ("宿主进程", "process"),
        ("文件或目录", "handle"),
        ("时间", "timeout"),
        ("计划", "plan"),
        ("设置", "settings"),
        ("配置", "config"),
        ("依赖", "tools"),
        ("版本", "version"),
        ("独立", "parent"),
        ("策略", "policy"),
        ("摘要", "digest"),
        ("占用", "busy"),
        ("入口", "entry"),
        ("组件", "payload"),
        ("权限", "access"),
    ):
        if keyword in reason:
            return code
    return "validation"


def operate(action):
    home = Path.home()
    authorization._native(home)
    with lease.foreground(home):
        trace = Trace(home / "OrcaBridgeMaintenance")
        print("脱敏日志  OrcaBridgeMaintenance\\" + trace.path.name)
        with trace.file:
            trace.note(action)
            try:
                return _execute(home, action, trace)
            except (wizard.Cancelled, EOFError):
                trace.note("cancelled")
                print("已取消，未开始文件替换。")
                return 4
            except engine.Returned:
                trace.note("returned")
                print("操作失败，已恢复并核对操作前文件。请运行 status。")
                return 3
            except (Exception, KeyboardInterrupt) as error:
                stage = trace.stage
                trace.note("stopped-" + stage + "-" + _reason(error))
                if stage == "online":
                    print("未确认在线切换完成。请用 status 核对，若提示中断请用 online-rollback。")
                elif stage in {"installing", "maintaining"}:
                    print("未确认完成。保持应用退出，先运行 status，若提示有未完成记录请执行 rollback。")
                else:
                    print("准备或等待已停止，未启动替换。")
                if isinstance(error, KeyboardInterrupt):
                    return 4
                raise


def _rehearse_online(work, measure, sample):
    """Run the normal writer with a temporary profile and a known rehearsal payload."""
    from unittest.mock import patch

    import slot_loader

    doc = engine.load(work)
    engine.require(doc["plan"] is None and work.parent == Path(tempfile.gettempdir()).resolve())
    home = work / "profile"
    runtime = home / online.RUNTIME
    base = slot_loader.slot_base()
    engine.require(slot_loader.slot_select(runtime, "before") == base)
    print("在线演练 · 隔离样本", sample[0], "仅限本次临时副本。", flush=True)

    def abort(phase):
        if phase == "published":
            raise OSError("isolated fault")

    def undo():
        try:
            online.perform(work, "update", checkpoint=abort)
        except engine.Returned:
            engine.require(engine.load(work) == doc and slot_loader.slot_state(runtime)["active"] == base)
            return
        raise ValueError("未能复现异常回滚。")

    with patch.object(online, "payload", return_value=sample):
        measure("异常自动回滚", undo)
        engine.require(measure("在线更新", lambda: online.perform(work, "update")) == "updated")
        newer = slot_loader.slot_select(runtime, "during")
        engine.require(newer == {"version": sample[0], "sha256": vault.sha(sample[1])})
        engine.require(slot_loader.slot_select(runtime, "before") == base)
        engine.require(measure("在线回退", lambda: online.perform(work, "rollback")) == "rolled-back")
        engine.require(slot_loader.slot_select(runtime, "after") == base)
        engine.require(slot_loader.slot_select(runtime, "during") == newer)
        engine.require(slot_loader.slot_select(runtime, "before") == base)
        engine.require(engine.load(work)["entry"] == doc["entry"])
    print("三个会话各自保持原绑定，固定入口与观察策略核验通过。", flush=True)


def rehearse():
    from unittest.mock import patch

    import slot_loader

    # Always construct the isolated base first, including from a future route-only package.
    if candidate.ROUTE_SHA == candidate.GATE_SHA:
        sample = ("1.1.1", candidate.gate_bytes() + b"\n# Rehearsal only\n")
    else:
        sample = online.payload()
    with (
        patch.object(candidate, "ROUTE_SHA", candidate.GATE_SHA),
        patch.object(lifecycle, "RELEASE", slot_loader.slot_base()["version"]),
    ):
        wizard.timed_rehearsal()
        rehearse_lifecycle(sample)


def rehearse_lifecycle(sample):
    """Exercise cold maintenance and online routing inside one disposable profile."""
    print("独立版本演练 · 合成配置，使用同一份经核验的观察候选。", flush=True)
    with tempfile.TemporaryDirectory(prefix="ob-cli-") as tmp:
        work = Path(tmp).resolve()
        candidate._check_work(work)
        home = work / "profile"
        ui = fixture.seed(work)
        original = inventory.capture(home, ui)
        host = inventory.read_plain(work / "host.json")
        start = time.monotonic()

        def measure(verb, run):
            tick = time.monotonic()
            result = run()
            print(f"  {verb:10} {time.monotonic() - tick:.3f} 秒", flush=True)
            return result

        measure("install", lambda: engine.install(work, ui))
        initial = engine.load(work)

        def check():
            return engine.check_installation(work, home)

        engine.require(measure("status", check)["status"] == "ok")
        engine.require(measure("update", lambda: lifecycle.perform(work, "update")) == "update")
        current = engine.load(work)
        engine.require(current["release"] == lifecycle.RELEASE and current["bid"] != initial["bid"])
        skill = home / engine.TARGETS["worker"] / "SKILL.md"
        intact = inventory.read_plain(skill)
        skill.rename(work / "simulated-loss")
        engine.require(measure("repair", lambda: lifecycle.perform(work, "repair")) == "repair")
        engine.require(inventory.read_plain(skill) == intact and check()["status"] == "ok")
        _rehearse_online(work, measure, sample)
        engine.require(measure("rollback", lambda: lifecycle.perform(work, "rollback")) == "rollback")
        engine.require(engine.load(work)["bid"] == initial["bid"] and check()["status"] == "ok")
        engine.require(measure("uninstall", lambda: lifecycle.perform(work, "uninstall")) == "restored")
        engine.require(
            inventory.capture(home, ui) == original and inventory.read_plain(work / "host.json") == host
        )
        elapsed = time.monotonic() - start
    engine.require(not engine.exists(work))
    print(f"基础维护与在线切换核验通过，合计 {elapsed:.3f} 秒。临时副本已清理。")


def main(args):
    print(
        f"Orca Agent Bridge CLI {lifecycle.CLI_VERSION}  /  基础 {lifecycle.RELEASE}"
        f"  /  随包路由 {lifecycle.ROUTE_VERSION}  /  {candidate.LABEL}  /  observe"
    )
    if not args or args == ["--help"]:
        print(r"用法  .\Bridge.cmd <命令>  或  bash ./bridge.sh <命令>")
        print("离线包  npx --offline --yes ./包名.tgz <命令>")
        for verb, label in MUTATING.items():
            print(f"  {verb:12} {label}")
        print("  online-update    直接在线更新兼容路由，不再询问或等待退出")
        print("  online-rollback  仅撤回在线版本或接管在线中断，不撤销基础安装")
        print("  status       只读检查安装、依赖和入口\n  rehearse     临时副本计时演练")
        return 0
    if len(args) != 1 or args[0] not in {*MUTATING, *ONLINE, "status", "rehearse"}:
        print("命令无效。请使用 --help。")
        return 2
    action = args[0]
    try:
        if action in ONLINE:
            return online_only(ONLINE[action])
        if action == "status":
            return status(Path.home())
        if action == "rehearse":
            rehearse()
            return 0
        engine.require(sys.stdin.isatty() and sys.stdout.isatty(), "需要独立的交互终端。禁止管道确认。")
        return operate(action)
    except (Exception, KeyboardInterrupt) as error:
        msg = str(error)
        # Never echo filesystem exception text, tracebacks or caller-supplied arguments.
        if (
            isinstance(error, ValueError)
            and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 ，。、（）_！-]{1,100}", msg)
            and re.search(r"[\u4e00-\u9fff]", msg)
        ):
            print(msg)
        else:
            print("核对失败。请保留现场，检查依赖、版本及维护记录。")
        return 4


def _desktop_path():
    """Match Explorer search order without inheriting an agent shell's extra tools."""
    import winreg

    parts = []
    for hive, name in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(hive, name) as key:
                value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            if hive == winreg.HKEY_CURRENT_USER:
                continue
            raise
        engine.require(kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str))
        parts.append(os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value)
    return os.pathsep.join(parts)


def entry(args):
    if not (
        len(args) == 1
        and args[0] in {"status", *ONLINE}
        and ("CODEX_THREAD_ID" in os.environ or "ORCA_AGENT_SESSION_ID" in os.environ)
    ):
        return main(args)
    old = os.environ.get("PATH")
    try:
        os.environ["PATH"] = _desktop_path()
    except (OSError, ValueError):
        print("无法核对桌面依赖路径，请在独立窗口重新检查。")
        return 4
    try:
        return main(args)
    finally:
        if old is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old


if __name__ == "__main__":
    raise SystemExit(entry(sys.argv[1:]))
