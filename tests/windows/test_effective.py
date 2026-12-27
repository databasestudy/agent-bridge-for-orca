import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from build import load_module
from fixtures import STAGE, TESTS, WORK, compile_cs, lab, read, write

compat = load_module(STAGE, "compat")


class Effective(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=WORK, prefix="future-")
        cls.folder = Path(cls.tmp.name)
        cls.cli = cls.folder / "codex.exe"
        compile_cs(cls.cli, TESTS / "ChangedCli.cs")
        compile_cs(cls.folder / "notify.exe", TESTS / "NoticeFixture.cs")
        (cls.folder / "installed.txt").write_text(read(STAGE / "binding.json")["codex"], "utf8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def change(self, host, mode):
        (self.folder / "simulation.txt").write_text(mode, "ascii")
        host.binding["codex"] = str(self.cli)
        write(host.here / "binding.json", host.binding)

    def test_1_reject_ignored_options(self):
        with lab() as h:
            self.change(h, "ignore")
            elapsed = h.hook()
            self.assertEqual(h.decide()[0], "full", h.stats())
            self.assertIn("tool-options", (h.here / "DEGRADED.txt").read_text("utf-8-sig"), h.stats())
            self.assertLess(elapsed, 3950)

    def test_2_timeout_reaps_failed_probe(self):
        with lab() as h:
            self.change(h, "hang")
            elapsed = h.hook()
            self.assertEqual(h.decide()[0], "full", h.stats())
            self.assertLess(elapsed, 3950)
            self.assertIn("probe-timeout", (h.here / "DEGRADED.txt").read_text("utf-8-sig"))
            self.assertFalse(list((h.here / "compat-cache").glob("probe-*")))
            locked = self.folder / "child.lock"
            self.assertTrue(locked.exists())
            locked.unlink()  # FileShare.None holds a lock for the full life of the child
            self.assertFalse(locked.exists())

    def test_reader_start_failure_reaps_server_and_closes_pipes(self):
        spawned = []
        popen = subprocess.Popen

        def launch(*args, **kwargs):
            proc = popen(*args, **kwargs)
            spawned.append(proc)
            return proc

        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            try:
                with (
                    patch.object(subprocess, "Popen", side_effect=launch),
                    patch.object(threading.Thread, "start", side_effect=RuntimeError("reader unavailable")),
                    self.assertRaisesRegex(RuntimeError, "reader unavailable"),
                ):
                    compat.server_config(
                        Path(sys.executable),
                        ["-I", "-S", "-c", "import time; time.sleep(5)"],
                        Path(tmp),
                        [],
                        time.monotonic() + 2,
                    )
                (server,) = spawned
                self.assertIsNotNone(server.poll(), "probe still running")
                self.assertTrue(server.stdin.closed and server.stdout.closed)
            finally:
                for proc in spawned:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(2)
                    proc.stdin.close()
                    proc.stdout.close()

    def test_delayed_reader_shutdown_cannot_certify(self):
        release = threading.Event()
        readers = []

        class SlowShutdown(threading.Thread):
            def run(self):
                readers.append(self)
                super().run()
                release.wait(4)

        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            try:
                with (
                    patch.object(threading, "Thread", SlowShutdown),
                    self.assertRaisesRegex(compat.Problem, "probe-cleanup"),
                ):
                    compat.server_config(
                        Path(read(STAGE / "binding.json")["codex"]), [], Path(tmp), [], time.monotonic() + 5
                    )
            finally:
                release.set()
                for reader in readers:
                    reader.join(2)
                    self.assertFalse(reader.is_alive())
            self.assertEqual(len(readers), 1)

    def test_3_failed_cache_and_limited_notifications(self):
        with lab() as h:
            self.change(h, "exit")
            shutil.copy2(self.folder / "notify.exe", h.here / "notify.exe")
            for i in range(3):
                task = h.add()
                h.hook(task)
                self.assertEqual(h.decide(task)[0], "full")
            self.assertEqual(h.calls("version"), 1)
            self.assertEqual(len(list(h.here.glob("test-notice-*"))), 1)
            record = next(p for p in (h.here / "compat-cache").glob("*.json") if len(p.stem) == 64)
            j = read(record)
            self.assertIs(j["ok"], False)
            j["checked"] -= 121
            write(record, j)
            h.hook(h.add())
            self.assertEqual(h.calls("version"), 2)
            self.assertEqual(len(list(h.here.glob("test-notice-*"))), 1)

    def test_4_config_safety_checks(self):
        for key in [
            "model",
            "model_reasoning_effort",
            "service_tier",
            "sandbox_mode",
            "hooks",
            "permissions",
            "approval_policy",
            "new_setting",
        ]:
            a = {
                k: None
                for k in (
                    "model",
                    "model_reasoning_effort",
                    "service_tier",
                    "sandbox_mode",
                    "hooks",
                    "permissions",
                    "approval_policy",
                )
            }
            b = {**a, key: "changed"}
            with self.assertRaisesRegex(compat.Problem, "protected-drift"):
                compat.compare(a, b, (), ())

    def test_5_partial_contract_fails(self):
        with self.assertRaisesRegex(compat.Problem, "config-schema"):
            compat.compare({}, {}, (), ())

    def test_6_process_env_filtered(self):
        with tempfile.TemporaryDirectory(dir=WORK) as d:
            env = compat.isolated_env(Path(d), self.cli)
            self.assertEqual(Path(env["CODEX_HOME"]), Path(d))
            self.assertFalse(
                set(env)
                & {
                    "OPENAI_API_KEY",
                    "ORCA_AGENT_SESSION_ID",
                    "ORCA_CLI_COMMAND",
                    "CODEX_THREAD_ID",
                    "ORCA_TERMINAL_HANDLE",
                    "CODEX_ACCESS_TOKEN",
                    "ORCA_ENVIRONMENT",
                }
            )

    def test_7_cli_path_unbound(self):
        with lab() as h:
            other = h.here / "unapproved.exe"
            shutil.copy2(h.cli, other)
            h.env["ORCA_CLI_COMMAND"] = str(other)
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertEqual(h.calls("version") + h.calls("help") + h.calls("call"), 0)
            self.assertTrue((h.here / "DEGRADED.txt").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
