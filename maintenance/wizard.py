"""Portable Windows maintenance wizard. No profile paths or live switches on the command line."""

import getpass
import msvcrt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authorization
import chain
import drills
import engine
import health
import lease
import notice
import occupancy
import vault
import wait_exit

ROOT = Path.home() / "OrcaBridgeMaintenance"


class Cancelled(engine.Blocked):
    """No maintenance directory or file transaction has been started."""


def answer(sentence, word):
    if input(f"{sentence}\n输入 {word} 确认，其余输入取消 > ").strip() != word:
        raise engine.Blocked("已停止，不再执行下一步。")


def settings():
    """Operator readback only. Values are never interpreted or printed."""
    print("按预先保密记录或设置页逐项核对。不要输入凭据。不会显示或执行参数。")
    result = {"command": str(Path.home() / engine.LAUNCH / "launcher-v2.exe")}
    for key, label in (
        ("arguments", "原有各参数，按顺序用 | 分隔"),
        ("permission", "权限选择和继承状态"),
        ("runtime", "聊天运行方式"),
    ):
        raw = getpass.getpass(label + " > ")
        engine.require(0 < len(raw) <= 4096 and raw.isprintable(), "设置记录为空或格式异常。")
        result[key] = raw
    answer("确认旧版 launcher-v2.exe 路径正确，参数、环境和权限已逐项核对，环境项为空。", "MATCH")
    return result


def _wait_check(plan):
    seconds = authorization.check_pending(plan)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise engine.Blocked("交互窗口已断开，取消等待。")
    for _ in range(64):
        if not msvcrt.kbhit():
            return seconds
        if msvcrt.getwch() in ("q", "Q", "\x1b", "\x03"):
            raise Cancelled("已取消等待，未启动文件迁移。")
    raise engine.Blocked("等待期间输入过多，已取消等待。")


def wait_for_exit(plan):
    print("已进入等待。请保存工作并正常退出 Orca、Codex 及相关后台。按 Q 或 Esc 取消。", flush=True)
    messages = {
        "busy": "仍有宿主或文件占用，继续等待。不会结束进程。",
        "quiet": "检测到空闲，继续核实至少 5 秒。重新占用将重新计时。",
        "ready": "空闲复核通过。即将再次检查并自动开始，请勿重新打开宿主。",
    }
    last = None

    def check():
        nonlocal last
        seconds = _wait_check(plan) - authorization.CHECK_MARGIN_SECONDS
        if last is None or last - seconds >= 15:
            print("距停止新变更约", seconds, "秒。", flush=True)
            last = seconds

    try:
        wait_exit.wait_until_idle(
            check,
            lambda: occupancy.ensure_idle(Path.home()),
            lambda event: print(messages[event], flush=True),
        )
    except KeyboardInterrupt:
        raise Cancelled("已取消等待，未启动文件迁移。") from None


def forward(*, wait=False):
    with authorization.pinned_window() as plan:
        if not wait:
            authorization.preflight()
        _confirmed_forward(plan, wait)


def _confirmed_forward(plan, wait):
    work = ROOT / plan["window_id"]
    print(f"正式维护 · {engine.candidate.MENU_LABEL} · 仅 observe")
    print("本次编号", work.name[:8], "  开始", plan["starts_at"])
    print("截止验收", plan["stop_changes_at"], "  预留恢复至", plan["ends_at"])
    print("个人规则方案", plan["rules"])
    print("验收截止前两分钟停止发起新变更，等待耗时计入本次窗口。")
    tools = health.snapshot()
    engine.require(health.complete(tools), "无法确认依赖程序版本或文件，请先复核。")
    confirm = "确认本次已获授权，旧设置已独立保密记录。已核验 Run、Worker、保留终端和写入均已停止。"
    if wait:
        ui = settings()
        authorization.check_pending(plan)
        answer(confirm + "禁止新任务。确认空闲复核后自动迁移一次，并在原路径安装固定入口。", "WAIT-MIGRATE")
    else:
        answer(confirm + "将在原路径安装固定入口。", "MIGRATE")
        ui = settings()
    try:
        if wait:
            wait_for_exit(plan)
        engine.require(health.snapshot() == tools, "依赖程序在准备或退出期间发生变化，停止迁移。")
        with authorization.real_session(work, Path.home(), plan, restoring=False):
            if wait:
                _wait_check(plan)
            if not engine.exists(ROOT):
                vault.private_dir(ROOT)
            engine.require(vault.is_private(ROOT), "维护根目录访问权限不符合要求。")
            engine.require(not engine.exists(work), "此维护编号已经使用。请检查恢复记录。")
            vault.private_dir(work)
    except Cancelled:
        raise
    except (Exception, KeyboardInterrupt):
        notice.publish(None, "stopped", popup=True)
        raise
    try:
        print("正在备份并隔离恢复比对。验证通过后才会迁移，请勿启动其他工具或关闭窗口。", flush=True)
        engine.install(work, ui, plan=plan, expected_tools=tools)
        try:
            seconds = handoff(plan)
        except engine.Blocked as error:
            engine.restore(work)
            raise engine.Returned from error
    except engine.Returned:
        notice.publish(work, "returned", popup=True)
        raise
    except (Exception, KeyboardInterrupt):
        notice.publish(work, "blocked", popup=True)
        raise
    notice.publish(work, "installed", popup=True, seconds=seconds)


def handoff(plan):
    try:
        engine.require(authorization.window() == plan)
        return authorization.remaining(plan)
    except ValueError:
        raise engine.Blocked("计划已变化或时间不足。停止验收，需恢复。") from None


def readback(old):
    print(r"旧入口已就位，候选尚未撤回。旧路径位于用户目录下的 .codex\worker-launcher\launcher-v2.exe。")
    print("如果已改指，在设置页恢复旧路径，并读回原参数、权限和环境。未改指时不要重复保存。")
    print("读回后正常退出宿主及后台。未完成核对可取消，本次记录会保留。")
    return settings() == old


def active_records():
    engine.require(engine.exists(ROOT) and vault.is_private(ROOT), "未找到同账户可用的维护区。")
    choices = []
    for work in ROOT.iterdir():
        if re.fullmatch("[0-9a-f]{32}", work.name) and engine.exists(work / engine.JOURNAL):
            engine.require(vault.is_private(work))
            doc = engine.load(work)
            engine.require(doc["plan"] and doc["plan"]["window_id"] == work.name)
            if doc["phase"] != "restored":
                choices.append(work)
    return choices


def health_check():
    """Independent of the installed launcher and its logs, even if Orca stopped calling it."""
    work = None
    try:
        authorization._native(Path.home())
        choices = active_records()
        engine.require(len(choices) == 1, "未找到唯一的已迁移记录，不能建立或替换基线。")
        work = choices[0]
        result = engine.check_installation(work, Path.home())
        for line in result["lines"]:
            print(line)
        event = {"ok": "healthy", "warning": "changed", "blocked": "unhealthy", "drift": "drift"}[
            result["status"]
        ]
        observation = chain.observe(Path.home())
        print(observation["line"])
        if observation["status"] == "bypass":
            event = "bypass"
    except Exception:
        print("未找到可核实的固定入口记录，或文件与维护记录不一致。")
        event = "unhealthy"
    notice.publish(work, event, popup=True)
    return {"healthy": 0, "changed": 5, "drift": 6}.get(event, 4)


def recover():
    authorization.preflight()
    choices = active_records()
    for number, work in enumerate(choices, 1):
        doc = engine.load(work)
        print(f"{number}  {doc['plan']['starts_at']}  {work.name[:8]}  {doc['phase']}")
    engine.require(bool(choices), "未找到待恢复记录。不会对其他目录执行操作。")
    number = input("选择维护记录序号 > ").strip()
    engine.require(number in [str(i + 1) for i in range(len(choices))], "未选择记录。")
    answer("确认已重新核实无在途任务和并发写入，允许恢复此窗口的原件。", "RESTORE")
    work = choices[int(number) - 1]
    try:
        engine.restore(work, confirm=readback)
    except (Exception, KeyboardInterrupt):
        notice.publish(work, "blocked", popup=True)
        raise
    notice.publish(work, "restored", popup=True)
    print("原件、联接和缺项已核实。请另行验收宿主，不要自动重发任务。")


def timed_rehearsal():
    import timed_lab

    print("隔离计时演练 · 仅使用合成副本，日常程序可保持运行。", flush=True)
    labels = ("原路径固定入口核验后恢复", "验收异常自动回滚", "发布入口后中断并由新进程恢复")
    for n, (mode, label) in enumerate(zip(timed_lab.MODES, labels, strict=True), 1):
        print(f"{n}/3  {label} · 正在等待合成占用释放并核验", flush=True)
        row = timed_lab.scenario(mode)
        engine.require(
            all(row[k] for k in ("forward_ok", "restore_ok", "total_ok", "restored", "cleaned")),
            "隔离演练未达到恢复或计时要求。",
        )
        print(
            f"已恢复。迁移 {row['forward_s']:.3f} 秒（含等待 {row['wait_s']:.3f} 秒），"
            f"恢复 {row['restore_s']:.3f} 秒，合计 {row['total_s']:.3f} 秒。",
            flush=True,
        )
    print("3/3 隔离计时演练通过。未操作日常配置或宿主设置。")


def main(argv):
    if not (
        sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode
        and sys.version_info >= (3, 12)
    ):
        print("请从随附的 Windows 入口启动。")
        return 2
    if argv not in ([], ["--rehearse"]):
        print("不接受外部目录、参数或直接切换开关。")
        return 2
    try:
        if argv:
            choice = "1"
        else:
            print(f"\nOrca Agent Bridge   |   独立维护   |   {engine.candidate.MENU_LABEL}\n")
            print("  1   隔离演练    仅操作新建合成副本")
            print("  2   正式迁移    需要单独批准的维护计划")
            print("  3   恢复原件    使用本账户的加密记录")
            print("  4   只读检查    独立启动与进程、文件占用")
            print("  5   等待退出后自动迁移    需已授权的计划与本人确认")
            print("  6   隔离计时演练    模拟等待退出、异常回滚和中断接管")
            print("  7   独立健康检查    核对工具版本、组件与固定入口，保存脱敏报告")
            print("  0   退出\n")
            choice = input("请选择 [0] > ").strip()
        if choice in ("", "0"):
            return 0
        if choice == "1":
            drills.rehearse()
        elif choice == "6":
            timed_rehearsal()
        elif choice == "4":
            authorization.preflight()
            print("独立启动和本次占用检查通过。仍需人工核实任务队列、权限与设置。本检查不授权迁移。")
        elif choice not in ("2", "3", "5", "7") or not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("正式操作需要在独立交互窗口中确认。")
            return 2
        elif choice == "7":
            with lease.foreground(Path.home()):
                return health_check()
        elif choice in ("2", "5"):
            if not engine.exists(Path(__file__).with_name("window.json")):
                print("正式迁移未开放。尚无单独批准的维护计划，未操作日常目录。")
                return 2
            with lease.foreground(Path.home()):
                forward(wait=choice == "5")
        else:
            with lease.foreground(Path.home()):
                recover()
        return 0
    except engine.Returned:
        return 3
    except Cancelled:
        notice.publish(None, "cancelled", popup=True)
        return 4
    except engine.Blocked as error:
        print("已停止。", str(error))
    except (EOFError, KeyboardInterrupt):
        print("已中断。请保留现场，通过恢复入口核对当前状态。")
    except Exception as error:
        # Never echo a traceback, private path, CLI output or saved setting.
        reason = str(error)
        if (
            isinstance(error, ValueError)
            and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 ，。·（）、。_-]{1,80}", reason)
            and re.search(r"[\u4e00-\u9fff]", reason)
        ):
            print("已停止。", reason)
        else:
            print("核查未通过。请检查候选包、运行依赖、授权、锁和文件摘要。")
    print("未宣告成功。有未完成记录时保留现场，核对后从恢复入口接续。")
    return 4


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
