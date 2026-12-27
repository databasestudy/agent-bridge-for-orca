"""Disposable rehearsals. Only the child writing a synthetic profile can inject a hard exit."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import engine
import fixture
import inventory


def interrupted_install(work):
    """The child accepts no external home, no command from configuration and no live plan."""
    code = """
import os,sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import engine
work=Path(sys.argv[2])
def stop(step):
    if step=='entry-published':
        os._exit(73)
engine.install(work,json.loads((work/'host.json').read_bytes()),checkpoint=stop)
"""
    child = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, Path(__file__).resolve().parent, work],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    while True:
        try:
            exit_code = child.wait()
            break
        except KeyboardInterrupt:
            print("等待隔离子进程安全退出。")
    engine.require(
        exit_code == 73 and (work / "profile" / fixture.RUNTIME / "launcher-v2.exe").is_file(),
        "模拟中断未到达预期阶段。",
    )
    engine.restore(work)


def roundtrip(work, scenario):
    home = work / "profile"
    ui = fixture.seed(work)
    original = inventory.capture(home, ui)
    host = work / "host.json"
    if scenario == "manual":
        engine.install(work, ui)
        launcher = home / fixture.RUNTIME / "launcher-v2.exe"
        engine.require(launcher.is_file() and Path(ui["command"]).is_file())
        engine.require(json.loads(host.read_bytes()) == ui)
        engine.require(engine.check_installation(work, home)["status"] == "ok")
        engine.restore(work)
    elif scenario == "error":
        fault = RuntimeError("fixture-only")

        def reject(step):
            if step == "verified":
                raise fault

        try:
            engine.install(work, ui, checkpoint=reject)
        except engine.Returned as exc:
            engine.require(exc.__cause__ is fault)
        else:
            raise engine.Blocked("未触发预期异常。")
    else:
        engine.require(scenario == "crash")
        interrupted_install(work)
    engine.require(engine.load(work)["phase"] == "restored")
    engine.require(inventory.capture(home, json.loads(host.read_bytes())) == original)
    return len(original["files"]), len(original["links"]), len(original["absent"])


def rehearse():
    print(f"隔离演练 · {engine.candidate.LABEL} · observe · 使用合成资料，不启动宿主", flush=True)
    for index, (mode, label) in enumerate(
        (
            ("manual", "固定入口自检、独立健康检查、原路径恢复"),
            ("error", "验收异常后自动回滚"),
            ("crash", "安装进程中断（退出 73）后由另一进程恢复"),
        ),
        1,
    ):
        print(f"  {index}/3  {label} …", flush=True)
        # Cleanup owns this single freshly allocated, identity-checked fixture.
        with tempfile.TemporaryDirectory(prefix="obm-", delete=False) as tmp:
            work = Path(tmp).resolve()
            identity = inventory.ident(work)
            try:
                files, links, absent = roundtrip(work, mode)
            finally:
                if (
                    inventory.ident(work) == identity
                    and work.name.startswith("obm-")
                    and work.parent == Path(tempfile.gettempdir()).resolve()
                ):
                    import shutil

                    shutil.rmtree(work)
                else:
                    raise engine.Blocked("演练目录身份异常，已停止清理。")
        print(f"       已恢复并核对 {files} 个文件、{links} 个联接、{absent} 个缺项。", flush=True)
    print("隔离演练 3/3 通过。全部临时副本均已清理。")
