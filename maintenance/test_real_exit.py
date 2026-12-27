"""Windows integration: only short-lived test children touch a temporary skill."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import occupancy
import wait_exit


class RealExit(unittest.TestCase):
    def test_real_handle_release_and_exit_between_enumeration_and_query(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        target = home / ".codex/skills/orca-worker/SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"temporary synthetic skill")
        snapshot = occupancy._snapshot
        children = []
        transitions = []
        reports = []
        started = time.monotonic()

        def stop(child):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
            self.assertNotIn(child.pid, occupancy._check(target))

        def start():
            code = "import sys\nwith open(sys.argv[1], 'rb'):\n    sys.stdin.buffer.read()"
            child = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", "-c", code, target],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.addCleanup(stop, child)
            children.append(child)
            deadline = time.monotonic() + 10
            while child.pid not in occupancy._check(target):
                self.assertIsNone(child.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)

        def fixture_snapshot():
            # Enumerate real processes, isolating the test from the user's open
            # apps. Only the test child's role in the snapshot is synthetic.
            rows = snapshot()
            child = children[-1]
            if child.pid not in rows:
                return {}
            self.assertEqual(rows[child.pid], Path(sys.executable).name.casefold())
            if len(children) == 1:
                return {child.pid: "codex.exe"}
            # Deliver a stale row. OpenProcess, QueryFullProcessImageNameW and
            # the follow-up enumeration all use real Windows APIs and this PID.
            stop(child)
            self.assertNotIn(child.pid, snapshot())
            return {child.pid: "chatgpt.exe"}

        def notify(event):
            transitions.append((event, time.monotonic()))
            if len(transitions) == 1:
                self.assertEqual(event, "busy")
                stop(children[0])
            elif len(transitions) == 2:
                self.assertEqual(event, "quiet")
                start()

        def check():
            self.assertLess(time.monotonic() - started, 45)

        start()
        with patch.object(occupancy, "_snapshot", fixture_snapshot):
            wait_exit.wait_until_idle(
                check, lambda: occupancy.ensure_idle(home), notify, on_busy=reports.append
            )
        self.assertEqual([name for name, _ in transitions], ["busy", "quiet", "busy", "quiet", "ready"])
        self.assertEqual(len(reports), 2)
        self.assertIn("技能", reports[0])
        self.assertIn("Codex", reports[0])
        self.assertIn("重新核实", reports[1])
        self.assertNotIn(str(home), "".join(reports))
        self.assertGreaterEqual(transitions[-1][1] - transitions[-2][1], wait_exit.QUIET_SECONDS)
        self.assertEqual(target.read_bytes(), b"temporary synthetic skill")
        self.assertEqual(set(occupancy._check(target)), set())
        self.assertTrue(all(child.poll() == 0 for child in children))
        self.assertIn(os.getpid(), snapshot())


if __name__ == "__main__":
    unittest.main(verbosity=2)
