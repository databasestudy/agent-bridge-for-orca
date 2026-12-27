"""Chinese maintenance notices. Delivery must never decide a maintenance transaction."""

import ctypes
import os
import uuid
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from candidate import _plain
from inventory import ident, read_plain

_EVENTS = {
    "installed": (
        "文件已迁移并核对，固定入口自检通过。尚未完成宿主验收。",
        "无需修改 Orca 设置。仅为验收重开 Orca 和 Codex，禁止派单或恢复旧任务。"
        "从维护开始计时，前 15 分钟内无法完成验收时，正常退出相关程序，选择 3 恢复。",
    ),
    "returned": (
        "迁移未完成。异常自动回滚成功，原件已复核。",
        "请核对旧配置和权限，确认可用后再恢复工作。不要自动重发任务。",
    ),
    "restored": (
        "原件已恢复并复核。",
        "请核对旧设置和权限，确认可用后再恢复工作。不要自动重发任务。",
    ),
    "cancelled": ("已取消等待，未启动文件迁移。", "无需为本次等待执行恢复。"),
    "stopped": (
        "准备或等待中止，本次没有启动文件迁移。",
        "请查看窗口提示并核对任务、计划和依赖程序。本次无文件需要恢复，不要强退程序。",
    ),
    "blocked": (
        "未宣告成功，请保留现场。",
        "不要重开 Orca 和 Codex，不要重试迁移。确认写入已结束后选择 4 核实占用。"
        "如有未完成记录，确认可以安全恢复后选择 3。",
    ),
    "healthy": (
        "静态检查通过。实际加载和派单仍未验证。",
        "请核对 Orca 启动命令和宿主中实际加载的技能与派单检查。此结果不能替代验收。",
    ),
    "changed": (
        "工具版本或程序文件发生变化。",
        "请暂停新派单，保留完整工具，复核兼容性和宿主中的实际加载情况。不要重发任务。",
    ),
    "bypass": (
        "发现 Orca 直接启动 Codex 或 Bridge，疑似绕过固定入口。",
        "请暂停新派单，在 Orca 设置页核对启动命令，检查当前工作区所在主机和实际进程链。",
    ),
    "drift": (
        "组件静态核对通过，初装后的文件发生变化。自动恢复条件未满足。",
        "请保留运行日志和现场，在需要回退时先核对变化。不要删除文件或强制覆盖。",
    ),
    "unhealthy": (
        "健康检查未通过。",
        "请暂停新派单并保留现场，核查固定入口、组件和依赖。不要强行覆盖或重试迁移。",
    ),
}


def _save(folder, summary, action):
    identity = ident(_plain(folder))
    now = datetime.now().astimezone()
    result = folder / f"Bridge-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex}.md"
    pending = result.with_suffix(".pending")
    report = (
        "# Orca Agent Bridge 维护报告\n\n"
        f"记录时间  {now.isoformat(timespec='seconds')}\n\n"
        f"## 结果\n\n{summary}\n\n## 接下来怎么做\n\n{action}\n\n"
        "本报告只记录当时的检查结果。宿主实际加载、权限和真实派单效果需另行验收。\n"
    ).encode("utf-8")
    # Create exclusively in the same directory. Windows rename never replaces
    # another report, even if someone claims its name before publication.
    created = None
    try:
        with pending.open("xb") as out:
            created = os.fstat(out.fileno())
            out.write(report)
            out.flush()
            os.fsync(out.fileno())
        if ident(folder) != identity or not os.path.samestat(created, pending.lstat()):
            raise ValueError("report changed")
        if pending.stat().st_size != len(report) or read_plain(pending) != report:
            raise ValueError("invalid report")
        pending.rename(result)
    except Exception:
        if created and ident(folder) == identity and os.path.samestat(created, pending.lstat()):
            pending.unlink()
        raise
    return result


def _echo(*lines):
    try:
        print(*lines, sep="\n", flush=True)
    except (OSError, ValueError):
        pass


def _popup(event, text):
    # No untimed fallback. A popup must not consume the remaining recovery window.
    show = ctypes.windll.user32.MessageBoxTimeoutW
    show.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.UINT,
        wintypes.WORD,
        wintypes.DWORD,
    ]
    show.restype = ctypes.c_int
    icon = 0x40 if event in ("installed", "restored", "healthy", "cancelled") else 0x30
    if not show(None, text, "Orca Agent Bridge 维护通知", icon | 0x10000, 0, 8000):
        raise OSError("notification unavailable")


def publish(folder, event, *, popup=False, seconds=None) -> Path | None:
    """Report an outcome. None as folder means no transaction directory exists yet."""
    if type(event) is not str or event not in _EVENTS:
        event = "blocked"
    if event == "installed" and seconds is not None and not (type(seconds) is int and 0 < seconds <= 900):
        event = "blocked"
    summary, action = _EVENTS[event]
    if event == "installed" and seconds is not None:
        action += f" 报告生成时距验收截止约 {seconds} 秒，请独立计时。"
    path = None
    status = ""
    if folder is not None:
        try:
            path = _save(Path(folder), summary, action)
            status = f"本地脱敏报告 {path.name}"
        except Exception:
            status = "报告未保存，请保留本窗口的结果。"
    _echo(summary, action, status)
    if popup is True:
        try:
            _popup(event, "\n\n".join((summary, action, status)))
        except Exception:
            _echo("弹窗未显示，请以本窗口结果为准。")
    return path
