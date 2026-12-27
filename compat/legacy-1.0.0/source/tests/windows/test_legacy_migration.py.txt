"""Synthetic host, actual installed hook, launcher and offline Codex config reads."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import migration_demo as demo
from fixtures import ROOT, copy_release, lab, read
from probe import check


class LegacySwitch(unittest.TestCase):
    def prepare(self):
        h = self.enterContext(lab())
        self.h = h
        self.home = h.profile
        self.backup = h.profile.parent / "legacy-copy"
        self.runtime = h.config / "orca-agent-bridge"
        demo.seed(h.profile)
        copy_release(h.path, h.profile / demo.OLD)
        config = h.config / "config.toml"
        config.write_bytes(b'model = "sample-model"\n' + config.read_bytes())
        demo.backup(h.profile, self.backup)

    def manage(self, action):
        args = ["--with-runtime"] if action == "install" else []
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                ROOT / "bridge.py",
                action,
                "--home",
                self.home,
                "--apply",
                *args,
            ],
            env=dict(
                {k: v for k, v in os.environ.items() if k != "CODEX_HOME"}, ORCA_CLI_COMMAND=str(self.h.cli)
            ),
            cwd=self.home,
            timeout=35,
            check=True,
            stdout=subprocess.PIPE,
        )

    def test_switch(self):
        self.prepare()
        h = self.h
        work = self.home.parent / "business"
        work.mkdir()
        (work / "data").write_bytes(b"unchanged")
        demo.switch(self.home, self.backup, self.manage)
        launcher = Path((self.home / demo.COMMAND).read_text("utf8"))
        self.assertEqual(launcher, self.runtime / "launcher-v2.exe")
        self.assertEqual(read(self.runtime / "policy.json"), {"mode": "observe"})
        for name in demo.PRESERVE:
            self.assertEqual((self.home / name).read_bytes(), (self.backup / name).read_bytes())
        guards = [
            (f.parent, cmd["command"])
            for f in self.home.glob(".gemini/config/plugins/*/hooks.json")
            for group in read(f).values()
            for rule in group["PreToolUse"]
            if rule["matcher"] == "run_command"
            for cmd in rule["hooks"]
        ]
        self.assertEqual(len(guards), 1)
        plugin, cmd = guards[0]
        self.assertEqual(cmd, "python -I -S -B -X utf8 hooks/pre_tool_use.py")
        payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "fixture",
            "cwd": str(work),
            "toolCall": {"name": "run_command", "args": {"CommandLine": h.commands[0]}},
        }
        self.assertEqual(
            json.loads(
                subprocess.check_output(
                    [sys.executable, *cmd.split()[1:]],
                    cwd=plugin,
                    env=h.env,
                    input=json.dumps(payload).encode(),
                    timeout=5,
                )
            ),
            {},
        )
        env = {k: v for k, v in h.env.items() if not k.startswith("ORCA_")}

        def snapshot(exe, environment):
            tools, policy = check("migration", exe, work, environment)
            self.assertEqual(policy["model"], "sample-model")
            self.assertEqual(tools.pop("errors"), 0)
            tools.pop("init_ms")
            return tools, policy

        native = snapshot(h.binding["codex"], env)
        self.assertEqual(snapshot(launcher, h.worker(0)), native)
        self.assertIn(
            "would-local",
            [
                json.loads(line)["reason"]
                for f in (self.runtime / "logs").glob("route-*.jsonl")
                for line in f.read_text("ascii").splitlines()
            ],
        )
        self.assertEqual(snapshot(launcher, env), native)
        self.assertEqual(list(work.rglob("*")), [work / "data"])
        self.assertEqual((work / "data").read_bytes(), b"unchanged")

    def test_failed_activation(self):
        self.prepare()

        def reject():
            self.assertIn("orca-agent-bridge", (self.home / demo.COMMAND).read_text("utf8"))
            raise RuntimeError("activation failed")

        with self.assertRaisesRegex(RuntimeError, "activation failed"):
            demo.switch(self.home, self.backup, self.manage, reject)
        demo.verify(self.home, self.backup)
        self.assertFalse(self.runtime.exists())
        self.assertEqual(read(self.home / demo.OLD / "policy.json"), {"mode": "enabled"})
        old = (self.home / demo.COMMAND).read_text("utf8")
        self.assertEqual(old, str(self.home / demo.OLD / "launcher-v2.exe"))
        env = {k: v for k, v in self.h.env.items() if not k.startswith("ORCA_")}
        tools, config = check("restored", old, self.h.path, env)
        self.assertEqual(tools["errors"], 0)
        self.assertEqual(config["model"], "sample-model")

    def test_interruption(self):
        self.prepare()
        with self.assertRaises(KeyboardInterrupt):
            demo.switch(self.home, self.backup, self.manage, self.interrupt)
        plan = demo.recovery_preview(self.home, self.backup)
        self.assertTrue(plan["rollback"])
        self.assertTrue(self.runtime.exists())
        receipt = self.home / ".orca-agent-bridge/installed.json"
        data = receipt.read_bytes()
        receipt.unlink()
        with self.assertRaises(ValueError):
            demo.recovery_preview(self.home, self.backup)
        receipt.write_bytes(data)
        policy = self.backup / demo.OLD / "policy.json"
        original = policy.read_bytes()
        policy.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            demo.restore(self.home, self.backup, self.manage)
        policy.write_bytes(original)
        conflict = self.home / demo.HOOK
        conflict.write_bytes(b"personal")
        with self.assertRaises(ValueError):
            demo.restore(self.home, self.backup, self.manage)
        self.assertEqual(conflict.read_bytes(), b"personal")
        self.assertTrue(self.runtime.exists())
        conflict.unlink()
        demo.restore(self.home, self.backup, self.manage)
        demo.verify(self.home, self.backup)

    def interrupt(self):
        raise KeyboardInterrupt
