"""Windows lock lifetime tests. The only child processes are isolated Python fixtures."""

import _thread
import _winapi
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import lease  # noqa: E402


def python(*args):
    return [sys.executable, "-I", "-S", "-B", "-X", "utf8", HERE, *args]


def fixture(mode, base):
    path = base / "maintenance.lock"
    ready = base / "ready"
    if mode == "foreground":
        try:
            with lease.foreground(base):
                return 0
        except ValueError:
            return 20
    if mode == "outer":

        def crash():
            while not ready.exists():
                time.sleep(0.02)
            os._exit(23)

        with lease.hold(path):
            threading.Thread(target=crash, daemon=True).start()
            lease.run_writer(python("writer", base), cwd=base, env=os.environ.copy())
    elif mode == "writer":
        ready.touch()
        limit = time.monotonic() + 10
        while not (base / "release").exists() and time.monotonic() < limit:
            time.sleep(0.02)
        (base / "finished").touch()
    elif mode == "delayed":
        sys.stdout.write("private" * 100000)
        sys.stderr.write("private" * 100000)
        time.sleep(0.4)
        (base / "finished").touch()
        return 7
    return 0


class Lease(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="lease-test-"))).resolve()
        self.path = self.base / "maintenance.lock"

    def test_hold_is_exclusive_and_reusable(self):
        with lease.hold(self.path):
            self.assertTrue(self.path.exists())
            with self.assertRaises(ValueError), lease.hold(self.path):
                self.fail("reentry")
        self.assertEqual(self.path.read_bytes(), b"")
        identity = self.path.stat().st_ino
        with lease.hold(self.path):
            self.assertTrue(self.path.exists())
        self.assertEqual(self.path.stat().st_ino, identity)

    def test_foreground_rejects_a_second_process_without_writing(self):
        def probe():
            return subprocess.run(
                python("foreground", self.base), timeout=8, creationflags=subprocess.CREATE_NO_WINDOW
            ).returncode

        with lease.foreground(self.base):
            self.assertEqual(probe(), 20)
        self.assertEqual(probe(), 0)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_unknown_lock_never_removed_or_truncated(self):
        self.path.write_bytes(b"unrecognized owner")
        with self.assertRaises(ValueError), lease.hold(self.path):
            self.fail("occupied lock")
        self.assertEqual(self.path.read_bytes(), b"unrecognized owner")
        target = self.base / "target"
        target.touch()
        link = self.base / "hardlink"
        link.hardlink_to(target)
        with self.assertRaises(ValueError), lease.hold(link):
            self.fail("hardlink")
        dest = self.base / "dest"
        dest.mkdir()
        junction = self.base / "junction"
        _winapi.CreateJunction(str(dest), str(junction))
        for invalid in (junction, junction / "lock", self.base / "dest/../lock", self.base / "lock:stream"):
            with self.assertRaises(ValueError), lease.hold(invalid):
                self.fail("unsafe path")
        self.assertEqual(list(dest.iterdir()), [])

    def test_hidden_lock_stream_is_not_an_empty_file(self):
        self.path.touch()
        extra = self.base / "maintenance.lock:archive"
        extra.write_bytes(b"existing")
        with self.assertRaises(ValueError), lease.hold(self.path):
            self.fail("alternate stream")
        self.assertEqual(extra.read_bytes(), b"existing")

    def test_writer_without_lock_requires_explicit_fixture_mode(self):
        with self.assertRaises(ValueError):
            lease.run_writer(python("delayed", self.base), cwd=self.base, env=os.environ.copy())
        self.assertFalse((self.base / "finished").exists())

    def test_crashed_parent_does_not_release_writer_lock(self):
        try:
            result = subprocess.run(python("outer", self.base), capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 23)
            self.assertTrue((self.base / "ready").is_file())
            with self.assertRaises(ValueError), lease.hold(self.path):
                self.fail("orphaned writer lost its lock")
        finally:
            (self.base / "release").touch()
            until = time.monotonic() + 5
            while time.monotonic() < until:
                try:
                    with lease.hold(self.path):
                        break
                except ValueError:
                    time.sleep(0.03)
        self.assertTrue((self.base / "finished").is_file())
        with lease.hold(self.path):
            self.assertTrue(self.path.exists())

    def test_interrupt_and_deadline_do_not_kill_writer(self):
        out = io.StringIO()
        alarm = threading.Timer(0.15, _thread.interrupt_main)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), lease.hold(self.path):
            alarm.start()
            try:
                result = lease.run_writer(
                    python("delayed", self.base), cwd=self.base, env=os.environ.copy(), warn_after=0.05
                )
            finally:
                alarm.cancel()
                alarm.join()
        self.assertEqual(result, 7)
        self.assertNotIn("private", out.getvalue())
        self.assertIn("等待", out.getvalue())
        self.assertTrue((self.base / "finished").is_file())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("outer", "writer", "delayed", "foreground"):
        raise SystemExit(fixture(sys.argv[1], Path(sys.argv[2])))
    unittest.main(verbosity=2)
