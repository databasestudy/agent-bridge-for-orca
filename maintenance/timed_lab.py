"""Windows rehearsal with disposable inputs, a synthetic host and a real first-install transaction."""

import _winapi
import hashlib
import json
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic_ns, sleep

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate
import engine
import fixture
import inventory
import occupancy
import personal

HERE = Path(__file__).resolve().parent

NS = 1_000_000_000
BUDGET = (900, 900, 1800)
COUNTS = {"files": 1305, "links": 24, "dirs": 462, "absent": 15}
BYTES = 25_804_378
MODES = ("manual", "error", "crash")
PYTHON = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c"]


def seconds(delta):
    return round(delta / NS, 6)


def budget(start, split, end):
    """Test the monotonic intervals before rounding, with no grace at the change cutoff."""
    if not start < split < end:
        raise ValueError("invalid timing sample")
    forward, restore, total = split - start, end - split, end - start
    return dict(
        forward_s=seconds(forward),
        restore_s=seconds(restore),
        total_s=seconds(total),
        forward_ok=forward < BUDGET[0] * NS,
        restore_ok=restore <= BUDGET[1] * NS,
        total_ok=total <= BUDGET[2] * NS,
    )


def check_root(work):
    if work.parent != Path(tempfile.gettempdir()).resolve() or not re.fullmatch(
        "obt-[a-z0-9_]{8}", work.name
    ):
        raise ValueError("outside temporary lab")
    candidate._check_work(work)
    return inventory.ident(work)


def seed(work):
    """Match historical inventory counts, not customer file contents or file sizes."""
    check_root(work)
    ui = fixture.seed(work)
    home = work / "profile"
    for i in range(22):
        dest = home / ".agents/skills" / f"fixture-{i:02}"
        fixture.put(dest / "SKILL.md", b"synthetic")
        _winapi.CreateJunction(str(dest), str(home / inventory.LINKS / dest.name))
    key = "rules/AGENTS.md"
    old = home / fixture.OLD / key
    lines = [b"synthetic rule\r\n"] * 69
    lines[23] = "未获当轮明确批准前严禁传 `--approved`。\r\n".encode()
    lines[27] = "全局插件已通过 `PreToolUse` 运行 `hooks/orca_dispatch_guard.py`。\r\n".encode()
    old.write_bytes(b"".join(lines))
    base = inventory.capture(home, ui)
    rules = personal.derive(home, base["files"])
    rules[personal.MANAGED + "hooks.json"] = personal.encode(personal.MANAGED_GROUP)
    aligned = personal.align_reviewed(rules)[personal.NEW + key]
    changes = [
        n for n, (a, b) in enumerate(zip(lines, aligned.splitlines(keepends=True), strict=True), 1) if a != b
    ]
    engine.require(
        changes == [24, 28]
        and b"--approved" not in aligned
        and b"hooks/orca_dispatch_guard.py" not in aligned
    )
    # No maintenance plan is issued. Apply the reviewed phrases to the synthetic input only.
    old.write_bytes(aligned)
    dirs = []
    for i in range(COUNTS["dirs"] - len(base["dirs"])):
        part = home / ".codex/skills" if i % 2 else home / ".agents/skills" / f"fixture-{i % 22:02}"
        folder = part / f"d{i}"
        folder.mkdir()
        dirs.append(folder)
    count = COUNTS["files"] - len(base["files"])
    occupied = sum(map(len, base["files"].values())) - len(base["files"][fixture.OLD + key]) + len(aligned)
    size, extra = divmod(BYTES - occupied, count)
    for i in range(count):
        fixture.put(
            dirs[i % len(dirs)] / f"data{i}.bin",
            hashlib.shake_128(str(i).encode()).digest(size + (i < extra)),
        )
    return ui


def handles(home):
    """Sample the real Windows handles of all existing synthetic maintenance targets."""
    paths = [home / k for k in occupancy._TARGETS if os.path.lexists(home / k)]
    occupancy.ensure_unused(paths)
    return len(paths)


def release_old(work):
    """Use the production wait loop with only synthetic targets and an EOF-driven file owner."""
    from wait_exit import wait_until_idle

    identity = check_root(work)
    home = work / "profile"
    profile = inventory.ident(home)
    old = home / fixture.LAUNCH / "launcher-v2.exe"
    engine.require(inventory.read_plain(old) == b"old non-executable placeholder")
    script = """
import sys
with open(sys.argv[1],"rb") as f:
    print("held",flush=True)
    sys.stdin.buffer.read()
"""
    with subprocess.Popen(
        [*PYTHON, script, old],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        states = []
        busy = idle = 0
        idle_since = None

        def check():
            engine.require(monotonic_ns() - start < 60 * NS)
            engine.require(check_root(work) == identity and inventory.ident(home) == profile)
            engine.require(not os.path.lexists(work / engine.JOURNAL))

        def probe():
            nonlocal busy, idle, idle_since
            try:
                if not busy:
                    # The initial sample must catch the actual occupied placeholder.
                    occupancy.ensure_unused([old])
                    raise ValueError("missed synthetic owner")
                handles(home)
            except occupancy.Busy:
                busy += 1
                idle_since = None
                raise
            engine.require(child.poll() == 0)
            if idle_since is None:
                idle_since = monotonic_ns()
            idle += 1

        def notify(event):
            if not states or event != states[-1]:
                states.append(event)
            if event == "busy" and not child.stdin.closed:
                engine.require(busy > 0 and child.poll() is None)
                child.stdin.close()
                engine.require(child.wait(timeout=10) == 0)

        try:
            # Never block on a missing startup line. The child only writes a short marker.
            deadline = monotonic_ns() + 10 * NS
            pipe = msvcrt.get_osfhandle(child.stdout.fileno())
            while _winapi.PeekNamedPipe(pipe, 0)[0] < 4:
                engine.require(child.poll() is None and monotonic_ns() < deadline)
                sleep(0.02)
            engine.require(child.stdout.read(4) == b"held")
            start = monotonic_ns()
            wait_until_idle(check, probe, notify)
            check()
            end = monotonic_ns()
            engine.require(states == ["busy", "quiet", "ready"] and busy and idle >= 3)
            engine.require(idle_since is not None and end - idle_since >= 5 * NS)
        finally:
            child.stdin.close()
            engine.require(child.wait(timeout=10) == 0)
    return dict(
        old_exit=child.returncode,
        busy_checks=busy,
        idle_checks=idle,
        wait_states=states,
        wait_s=seconds(end - start),
        stable_s=seconds(end - idle_since),
    )


def child_task(work, mode):
    """Internal process body. No arbitrary target, actual home or imported host settings."""
    check_root(work)
    home = work / "profile"
    inventory.ident(home)
    host = work / "host.json"
    settings = personal.strict(inventory.read_plain(host))
    launcher = home / fixture.RUNTIME / "launcher-v2.exe"
    if mode == "restore":
        engine.require(engine.load(work)["plan"] is None)
        handles(home)
        engine.restore(work)
        return
    engine.require(mode in MODES)
    fault = RuntimeError("synthetic acceptance failure")

    def checkpoint(step):
        if step in ("prepared", "preview", "installed", "entry-published", "verified"):
            handles(home)
        if step == "entry-published":
            engine.require(personal.strict(inventory.read_plain(host)) == settings)
            entry = home / fixture.LAUNCH / "launcher-v2.exe"
            engine.require(settings["command"] == str(entry))
            engine.require(engine.signature(home, fixture.LAUNCH) == engine.entry_tree(engine.load(work)))
        if mode == "crash" and step == "entry-published":
            os._exit(73)
        if mode == "error" and step == "verified":
            # monotonic_ns in CPython 3.12 on Windows uses the same clock for all processes.
            print(monotonic_ns(), flush=True)
            raise fault

    try:
        engine.install(work, settings, checkpoint=checkpoint)
    except engine.Returned as exc:
        engine.require(mode == "error" and exc.__cause__ is fault)
        return
    engine.require(mode == "manual" and launcher.is_file())
    engine.require(
        personal.strict(inventory.read_plain(launcher.parent / "policy.json")) == {"mode": "observe"}
    )
    engine.require(personal.strict(inventory.read_plain(host)) == settings)
    engine.require(engine.check_installation(work, home)["status"] == "ok")


def invoke(work, mode):
    code = "import sys,pathlib; sys.path.insert(0,sys.argv[1]); import timed_lab as t; t.child_task(pathlib.Path(sys.argv[2]),sys.argv[3])"
    with subprocess.Popen(
        [*PYTHON, code, HERE, work, mode],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as proc:
        result = proc.stdout.read()
        code = proc.wait()
    engine.require(code == (73 if mode == "crash" else 0))
    return code, result


def scenario(mode):
    setup = monotonic_ns()
    with tempfile.TemporaryDirectory(prefix="obt-", delete=False) as tmp:
        work = Path(tmp).resolve()
        identity = check_root(work)
        try:
            ui = seed(work)
            home = work / "profile"
            before = inventory.capture(home, ui)
            host = inventory.read_plain(work / "host.json")
            counts = {key: len(before[key]) for key in COUNTS}
            engine.require(counts == COUNTS and sum(map(len, before["files"].values())) == BYTES)
            start = monotonic_ns()
            waiting = release_old(work)
            precheck = handles(home)
            handoff = monotonic_ns()
            code, raw = invoke(work, mode)
            if mode == "error":
                split = int(raw)
            else:
                split = monotonic_ns()
                engine.require((home / fixture.RUNTIME / "launcher-v2.exe").is_file())
                engine.require(engine.load(work)["phase"] == ("installing" if mode == "crash" else "handoff"))
                handles(home)
                invoke(work, "restore")
            engine.require(engine.load(work)["phase"] == "restored")
            engine.require(inventory.read_plain(work / "host.json") == host)
            engine.require(
                engine.signature(work / "ready", fixture.LAUNCH) == engine.entry_tree(engine.load(work))
            )
            engine.require(
                inventory.capture(home, personal.strict(inventory.read_plain(work / "host.json"))) == before
            )
            postcheck = handles(home)
            engine.require(precheck == postcheck and precheck > 10)
            end = monotonic_ns()
        finally:
            engine.require(check_root(work) == identity)
            shutil.rmtree(work)
    engine.require(not os.path.lexists(work))
    return dict(
        scenario=mode,
        entry_published=True,
        host_unchanged=True,
        exit_stage={"manual": "handoff", "error": "verified", "crash": "entry-published"}[mode],
        counts=counts,
        rules_lines=len(before["files"][fixture.OLD + "rules/AGENTS.md"].splitlines()),
        bytes=sum(map(len, before["files"].values())),
        old_held=True,
        old_released=True,
        **waiting,
        precheck_files=precheck,
        postcheck_files=postcheck,
        install_exit=code,
        fresh_recovery_process=mode != "error",
        restored=True,
        cleaned=True,
        setup_s=seconds(start - setup),
        handoff_s=seconds(handoff - start),
        cleanup_s=seconds(monotonic_ns() - end),
        **budget(start, split, end),
    )


def main(argv):
    if argv or not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        print(json.dumps({"passed": False, "reason": "invalid invocation", "live": False}))
        return 2
    start = monotonic_ns()
    doc = dict(
        scope="synthetic",
        live=False,
        candidate=candidate.LABEL,
        passed=False,
        policy="observe",
        clock="monotonic_ns",
        budget_s=BUDGET,
        runs=[],
        rules="synthetic-aligned-before-timing",
        settings="simulated",
        real_queue_checked=False,
    )
    try:
        for mode in MODES:
            doc["runs"].append(scenario(mode))
        doc["passed"] = all(row[k] for row in doc["runs"] for k in ("forward_ok", "restore_ok", "total_ok"))
    except (Exception, KeyboardInterrupt) as exc:
        doc["error"] = type(exc).__name__
    doc["elapsed_s"] = seconds(monotonic_ns() - start)
    print(json.dumps(doc))
    return 0 if doc["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
