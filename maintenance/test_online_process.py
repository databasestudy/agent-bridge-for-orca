"""Real Windows readers and writers in synthetic accounts. Never launch a host or model."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import candidate  # noqa: E402
import engine  # noqa: E402
import fixture  # noqa: E402

PREFIX = "bridge-online-process-"
BASE = {"version": "1.1.0", "sha256": ""}


def future_package():
    return "1.1.1", candidate.gate_bytes() + b"\n# Synthetic release for process isolation tests.\n"


def swarm_reader(runtime):
    import slot_loader

    version, data = future_package()
    target = {"version": version, "sha256": hashlib.sha256(data).hexdigest()}
    pinned = {}

    def verify(session, expected):
        release = slot_loader.slot_select(runtime, session)
        raw = slot_loader.slot_bytes(runtime, release)
        if release != expected or raw != (None if expected == BASE else data):
            raise AssertionError("reader observed a mixed release or changed session")

    print("ready", flush=True)
    for line in sys.stdin:
        shared, before, after = json.loads(line)
        # First claim the same fresh ID as all peers, then a private ID.
        verify(shared, before)
        private = str(uuid.uuid4())
        verify(private, before)
        pinned.update({shared: before, private: before})
        for _ in range(3):
            verify(None, before)
        deadline = time.monotonic() + 25
        reads = 0
        while True:
            observed = slot_loader.slot_select(runtime, None)
            if observed not in (BASE, target):
                raise AssertionError("invalid pointer during publication")
            if slot_loader.slot_bytes(runtime, observed) != (None if observed == BASE else data):
                raise AssertionError("incomplete version during publication")
            reads += 1
            if reads == 1:
                if observed != before:
                    raise AssertionError("pointer moved before all readers were active")
                print("armed", flush=True)
            if observed == after:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("version switch not observed")
        for _ in range(3):
            verify(None, after)
        for session, expected in pinned.items():
            verify(session, expected)
        print(reads, flush=True)


def child(work, role):
    import online
    import slot_loader

    if work.parent != Path(tempfile.gettempdir()).resolve() or not work.name.startswith(PREFIX):
        raise ValueError("not a laboratory root")
    candidate._check_work(work)
    if engine.load(work)["plan"] is not None:
        raise ValueError("not a synthetic installation")
    runtime = work / "profile" / engine.TARGETS["runtime"]
    if role == "swarm":
        return swarm_reader(runtime)
    if role == "reader":
        session = str(uuid.uuid4())
        first = slot_loader.slot_select(runtime, session)
        path = runtime / "profile_gate.py"
        if first["sha256"]:
            path = runtime / "runtime/online-v1/versions" / first["sha256"] / path.name
        # A Windows task holds the original file open throughout both pointer changes.
        # Re-read through the public API at each barrier, not from the first result.
        with path.open("rb") as retained:
            for line in sys.stdin:
                if line.strip() != "read":
                    raise ValueError("unexpected barrier")
                release = slot_loader.slot_select(runtime, session)
                data = slot_loader.slot_bytes(runtime, release)
                retained.seek(0)
                original = retained.read()
                if first != release or original != (path.read_bytes() if data is None else data):
                    raise AssertionError("live session lost its original version")
                print(json.dumps(release), flush=True)
        return

    def interrupt(step):
        if step == "published":
            os._exit(73)

    with patch.object(online, "payload", future_package):
        if role == "crash":
            online.perform(work, "update", checkpoint=interrupt)
            raise AssertionError("publication checkpoint not reached")
        if role == "recover":
            print(online.perform(work, "rollback"))
            return
        if role == "competitor":
            try:
                online.perform(work, "update")
            except engine.Blocked as exc:
                if "另一进程占用维护锁" not in str(exc):
                    raise
                print("locked")
                return
        raise AssertionError("unknown operation or competing writer admitted")


class LiveProcesses(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("online"), "missing online version switch")
        self.assertIsNotNone(find_spec("slot_loader"), "missing session version selection")
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix=PREFIX))).resolve()
        self.home = self.work / "profile"
        ui = fixture.seed(self.work)
        ui["capture"] = "fixed"
        engine.install(self.work, ui)
        self.runtime = self.home / engine.TARGETS["runtime"]
        self.assertEqual(engine.load(self.work)["release"], BASE["version"])
        self.executor = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.fixed = [self.runtime / "profile_gate.py", self.home / engine.LAUNCH / "launcher-v2.exe"]
        self.before = [(p.stat().st_ino, p.read_bytes()) for p in self.fixed]

    def command(self, role):
        return [sys.executable, "-I", "-S", "-B", "-X", "utf8", HERE, "--child", self.work, role]

    def writer(self, role, code=0):
        result = subprocess.run(
            self.command(role),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(result.returncode, code, result.stderr.decode(errors="replace")[-500:])
        return result.stdout.strip()

    def reader(self, role="reader"):
        proc = self.enterContext(
            subprocess.Popen(
                self.command(role),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        )

        def close():
            proc.stdin.close()
            try:
                self.assertEqual(proc.wait(timeout=8), 0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=8)
                raise

        self.addCleanup(close)
        return proc

    def receive(self, proc):
        answer = self.executor.submit(proc.stdout.readline).result(timeout=30)
        self.assertTrue(answer, "reader exited before the barrier")
        return answer.strip()

    def check_session(self, proc, expected):
        self.assertIsNone(proc.poll())
        proc.stdin.write(b"read\n")
        proc.stdin.flush()
        self.assertEqual(json.loads(self.receive(proc)), expected)

    def check_fixed(self):
        self.assertEqual(json.loads((self.runtime / "policy.json").read_bytes()), {"mode": "observe"})
        for path, (identity, contents) in zip(self.fixed, self.before, strict=True):
            self.assertEqual(path.stat().st_ino, identity)
            self.assertEqual(path.read_bytes(), contents)

    def test_readers_span_both_switches_and_losing_writer_is_refused(self):
        import online

        version, data = future_package()
        upgraded = {"version": version, "sha256": hashlib.sha256(data).hexdigest()}
        old = self.reader()
        self.check_session(old, BASE)
        seen = []

        def barrier(step):
            seen.append(step)
            if step == "prepared":
                self.assertEqual(self.writer("competitor"), b"locked")
            self.check_session(old, BASE)

        with patch.object(online, "payload", future_package):
            self.assertEqual(online.perform(self.work, "update", checkpoint=barrier), "updated")
            self.assertIn("prepared", seen)
            new = self.reader()
            self.check_session(new, upgraded)
            self.check_session(old, BASE)
            self.assertEqual(online.perform(self.work, "rollback"), "rolled-back")
        latest = self.reader()
        self.check_session(latest, BASE)
        self.check_session(old, BASE)
        self.check_session(new, upgraded)
        self.check_fixed()

    def test_hard_exit_then_fresh_writer_recovers_with_reader_alive(self):
        version, data = future_package()
        upgraded = {"version": version, "sha256": hashlib.sha256(data).hexdigest()}
        old = self.reader()
        self.check_session(old, BASE)
        self.writer("crash", 73)
        interrupted = self.reader()
        self.check_session(interrupted, upgraded)
        self.check_session(old, BASE)
        self.assertEqual(self.writer("recover"), b"recovered")
        self.check_session(old, BASE)
        self.check_session(interrupted, upgraded)
        self.check_session(self.reader(), BASE)
        self.check_fixed()

    def test_parallel_first_claim_and_live_reads_during_both_publications(self):
        import online

        version, data = future_package()
        upgraded = {"version": version, "sha256": hashlib.sha256(data).hexdigest()}
        peers = [self.reader("swarm") for _ in range(6)]
        senders = self.enterContext(ThreadPoolExecutor(max_workers=len(peers)))
        for peer in peers:
            self.assertEqual(self.receive(peer), b"ready")
        samples = []

        def arm(before, after):
            request = json.dumps([str(uuid.uuid4()), before, after]).encode() + b"\n"
            start = Barrier(len(peers), timeout=10)

            def release(peer):
                start.wait()
                peer.stdin.write(request)
                peer.stdin.flush()

            list(senders.map(release, peers))
            for peer in peers:
                self.assertEqual(self.receive(peer), b"armed")

        def finish():
            counts = [int(self.receive(peer)) for peer in peers]
            self.assertTrue(all(count > 0 for count in counts))
            samples.append(counts)

        def watch(step):
            if step == "prepared":
                arm(before, after)
            elif step == "published":
                finish()

        with patch.object(online, "payload", future_package):
            for action, result, before, after in (
                ("update", "updated", BASE, upgraded),
                ("rollback", "rolled-back", upgraded, BASE),
            ):
                self.assertEqual(online.perform(self.work, action, checkpoint=watch), result)
        self.assertEqual(len(samples), 2)
        self.assertTrue(all(min(counts) >= 2 for counts in samples))
        arm(BASE, BASE)
        finish()
        sessions = self.runtime / "runtime/online-v1/sessions"
        self.assertEqual(len(list(sessions.glob("*.dpapi"))), 3 * (1 + len(peers)))
        self.assertFalse(list(sessions.glob("*.pending")))
        self.check_fixed()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
