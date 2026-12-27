"""Only synthetic process identities. Never launch or query a real host."""

import _winapi
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ancestry
import chain
import health

HOME = Path("C:/Fixture/private-value")
ORCA = HOME / "AppData/Local/Programs/orca/Orca.exe"
DAEMON = HOME / "AppData/Local/Orca/daemon-host-profiles/0123456789abcdef/1.4.322/build-0123456789ab/Orca.exe"
CLI = ORCA.parent / "resources/bin/orca.exe"
CODEX = HOME / "npm/vendor/bin/codex.exe"
FIXED = HOME / ".codex/worker-launcher/launcher-v2.exe"
BRIDGE = HOME / ".codex/orca-agent-bridge/launcher-v2.exe"
SHELL = Path("C:/Windows/System32/cmd.exe")


class ActiveChains(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private-value"

    def local(self, path):
        return self.home / path.relative_to(HOME) if path.is_relative_to(HOME) else path

    def put(self, path, data=b"synthetic Orca host"):
        file = self.local(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    def check(self, expected, *paths, failure=None):
        rows, images = {}, {}
        for tree, names in enumerate(paths, 1):
            for pos, name in enumerate(names, 1):
                pid = tree * 1000 + pos
                rows[pid] = (pid - 1 if pos > 1 else 0, name.name.casefold())
                images[pid] = (self.local(name), pos * 10)
        samples = 0

        def parents():
            nonlocal samples
            samples += 1
            if failure == "snapshot":
                raise OSError("private-value")
            result = rows.copy()
            if failure == "exit" and samples > 1:
                result.pop(1001)
            if failure == "replace" and samples > 1:
                self.put(DAEMON, b"new host")
                self.put(ORCA, b"new host")
            if failure == "cycle":
                result[1002] = (1002, result[1002][1])
            return result

        def image(pid):
            path, birth = images[pid]
            if failure == "daemon-drift" and pid == 1002:
                return path, birth + samples
            if pid == 1001:
                if failure == "denied":
                    raise PermissionError("private-value")
                if failure == "renamed":
                    return path.with_name("another.exe"), birth
                if failure == "reuse":
                    return path, 60
                if failure == "drift":
                    return path, birth + samples
                if failure == "invalid":
                    return path, 0
            return path, birth

        def tools(key):
            return [self.local({"orca": CLI, "codex": CODEX}[key])]

        with (
            patch.object(ancestry, "_parents", parents),
            patch.object(ancestry, "_image", image),
            patch.object(health, "_files", tools),
        ):
            value = chain.observe(self.home)
        self.assertEqual(set(value), {"status", "line"})
        self.assertEqual(value["status"], expected, value)
        self.assertNotIn("private-value", value["line"])
        self.assertIn(
            {"observed": "观察到", "unknown": "未验证", "bypass": "疑似绕过"}[expected], value["line"]
        )
        if expected != "unknown":
            self.assertEqual(samples, 2)

    def test_complete_fixed_chain_and_no_approval_from_partial_evidence(self):
        self.check("observed", (ORCA, FIXED, BRIDGE, CODEX))
        self.check("observed", (ORCA, ORCA, FIXED, BRIDGE, CODEX), (SHELL, CODEX))
        for tree in ((ORCA, FIXED), (ORCA, FIXED, BRIDGE), (ORCA, FIXED, CODEX)):
            self.check("unknown", tree)

    def test_direct_bypass_takes_precedence(self):
        for child in (CODEX, BRIDGE):
            self.check("bypass", (ORCA, child))
            self.check("bypass", (ORCA, child), (ORCA, FIXED, BRIDGE, CODEX))

    def test_daemon_copy_between_live_host_and_fixed_entry(self):
        self.put(ORCA)
        other = DAEMON.parents[3] / "ABCDEF1234567890/2.0.1/build-123456789ABC/orca.exe"
        for daemon in (DAEMON, other):
            self.put(daemon)
            self.check("observed", (ORCA, daemon, FIXED, BRIDGE, CODEX))

    def test_daemon_bypass_also_takes_precedence(self):
        self.put(ORCA)
        self.put(DAEMON)
        for child in (CODEX, BRIDGE):
            with self.subTest(child=child.name):
                self.check("bypass", (ORCA, DAEMON, child))
                self.check("bypass", (ORCA, FIXED, BRIDGE, CODEX), (ORCA, DAEMON, child))
                self.check("bypass", (ORCA, DAEMON, FIXED, BRIDGE, CODEX), (ORCA, child))

    def test_daemon_requires_exact_layout_and_direct_installed_parent(self):
        self.put(ORCA)
        self.put(DAEMON)
        profiles = DAEMON.parents[3]
        for other in (
            HOME / "other" / DAEMON.relative_to(profiles),
            profiles / "not-a-profile" / "1.4.322" / DAEMON.parent.name / "Orca.exe",
            DAEMON.parents[2] / "latest" / DAEMON.parent.name / "Orca.exe",
            DAEMON.parents[1] / "build-other" / "Orca.exe",
            DAEMON.parent / "subdir" / "Orca.exe",
        ):
            self.put(other)
            with self.subTest(path=other):
                self.check("unknown", (ORCA, other, FIXED, BRIDGE, CODEX))
                self.check("unknown", (ORCA, other, CODEX))
        for prefix in (
            (DAEMON,),
            (CLI, DAEMON),
            (ORCA, SHELL, DAEMON),
            (ORCA, DAEMON, DAEMON),
            (ORCA, DAEMON, SHELL),
        ):
            with self.subTest(prefix=prefix):
                self.check("unknown", (*prefix, FIXED, BRIDGE, CODEX))
                self.check("unknown", (*prefix, BRIDGE))

    def test_daemon_requires_nonempty_matching_regular_files(self):
        self.put(ORCA)
        for data in (None, b"", b"synthetic fake host"):
            if data is not None:
                self.put(DAEMON, data)
            with self.subTest(data=data):
                self.check("unknown", (ORCA, DAEMON, FIXED, BRIDGE, CODEX))
                self.check("unknown", (ORCA, DAEMON, CODEX))
        self.local(DAEMON).unlink()
        self.local(DAEMON).hardlink_to(self.local(ORCA))
        self.check("unknown", (ORCA, DAEMON, BRIDGE))

    def test_daemon_directory_cannot_be_a_junction_to_an_identical_copy(self):
        self.put(ORCA)
        self.put(HOME / "elsewhere/Orca.exe")
        folder = self.local(DAEMON).parent
        folder.parent.mkdir(parents=True)
        _winapi.CreateJunction(str(self.home / "elsewhere"), str(folder))
        self.check("unknown", (ORCA, DAEMON, FIXED, BRIDGE, CODEX))
        self.check("unknown", (ORCA, DAEMON, CODEX))

    def test_unreadable_daemon_cannot_mask_verified_direct_bypass(self):
        self.put(ORCA)
        self.check("bypass", (ORCA, DAEMON, FIXED, BRIDGE, CODEX), (ORCA, CODEX))
        self.put(DAEMON)
        self.check("bypass", (ORCA, DAEMON, FIXED, BRIDGE, CODEX), (ORCA, BRIDGE), failure="denied")

    def test_daemon_chain_must_be_stable_in_both_samples(self):
        for error in (
            "exit",
            "cycle",
            "denied",
            "renamed",
            "reuse",
            "drift",
            "invalid",
            "daemon-drift",
            "replace",
        ):
            for tree in ((ORCA, DAEMON, FIXED, BRIDGE, CODEX), (ORCA, DAEMON, CODEX)):
                with self.subTest(error=error, tree=tree):
                    self.put(ORCA)
                    self.put(DAEMON)
                    self.check("unknown", tree, failure=error)

    def test_no_activity_independent_terminals_and_lookalikes(self):
        self.check("unknown")
        unrelated = HOME / "unrelated"
        for tree in (
            (ORCA,),
            (CODEX,),
            (ORCA, SHELL, CODEX),
            (ORCA, SHELL, FIXED, BRIDGE, CODEX),
            (ORCA, unrelated / "orca-terminal-host.exe", CODEX),
            (ORCA, unrelated / "codex.exe"),
            (ORCA, unrelated / "launcher-v2.exe"),
            (unrelated / "Orca.exe", CODEX),
            (CLI, CODEX),
            (BRIDGE, CODEX),
        ):
            self.check("unknown", tree)

    def test_unstable_or_denied_identity_is_unknown(self):
        for error in ("snapshot", "exit", "cycle", "denied", "renamed", "reuse", "drift", "invalid"):
            for tree in ((ORCA, FIXED, BRIDGE, CODEX), (ORCA, CODEX)):
                with self.subTest(error=error):
                    self.check("unknown", tree, failure=error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
