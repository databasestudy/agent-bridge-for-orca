"""Check the public Windows guides against the local CLI. Never execute Markdown as shell code."""

import json
import re
import subprocess
import sys

from test_contract import guard
from test_lifecycle import ROOT, ProfileCase
from test_routing import g

GUIDES = ("docs/quickstart.md", "docs/quickstart.en.md")


def blocks(guide, language):
    return re.findall(rf"(?ms)^~~~{language}\n(.*?)\n~~~$", guide)


class QuickStart(ProfileCase):
    def test_trial_from_readme(self):
        readme = (ROOT / "README.md").read_text("utf8")
        trials = []
        for path in GUIDES:
            with self.subTest(path=path):
                self.assertIn(f"]({path})", readme, "Missing quick start in README")
                guide = (ROOT / path).read_text("utf8")
                trial = blocks(guide, "powershell")[0]
                self.assertNotIn("$HOME", trial)
                self.assertIn("[guid]::NewGuid()", trial)
                self.assertIn("finally", trial)
                self.assertIn("$env:CODEX_HOME = $saved", trial)
                trials.append(trial)
        if len(trials) != 2:
            return  # Failed subtests already identify the missing entry.
        self.assertEqual(*trials)
        commands = [line.strip() for line in trials[0].splitlines() if line.lstrip().startswith("python ")]
        steps = [
            ("doctor", "--json", "fresh"),
            ("install", "", "Preview only"),
            ("install", "--apply", "Verified backup"),
            ("doctor", "--json", "managed"),
            ("rollback", "", "No previous release"),
            ("rollback", "--apply", "Preserved in"),
            ("doctor", "--json", "fresh"),
        ]
        self.assertEqual(len(commands), len(steps))
        self.env["CODEX_HOME"] = str(self.home / ".codex")
        for command, (action, option, expected) in zip(commands, steps, strict=True):
            self.assertEqual(
                command, f'python -B -X utf8 bridge.py {action} --home "$demo" {option}'.rstrip()
            )
            before = self.snapshot()
            output = self.cli(action, *option.split())
            if option != "--apply":
                self.assertEqual(self.snapshot(), before)
            if action == "doctor":
                report = json.loads(output)
                self.assertFalse(report["blocked"])
                self.assertEqual(report["installation"], expected)
            else:
                self.assertIn(expected, output)
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.worker.exists())
        self.assertFalse(self.plugin.exists())
        self.assertEqual(len(list(self.state.glob("archive/*/installed.json"))), 1)
        self.assertEqual(self.command.read_bytes(), b"custom command --keep")

    def test_maintenance_previews_and_recovery(self):
        commands = [
            f'python -B -X utf8 bridge.py {action} --home "$HOME"' + (" --json" if action == "doctor" else "")
            for action in ("doctor", "install", "upgrade", "rollback", "uninstall", "recover")
        ]
        for path in GUIDES:
            snippets = blocks((ROOT / path).read_text("utf8"), "powershell")[1:]
            previews = [line for block in snippets for line in block.splitlines() if "bridge.py " in line]
            self.assertCountEqual(previews, commands, path)

        self.cli("install", "--apply")
        original = self.receipt.read_bytes()
        self.assertIn("No previous release", self.cli("rollback"))
        self.assertIn("Already up to date", self.cli("upgrade"))
        self.release("0.2.0")
        before = self.snapshot()
        for action in ("upgrade", "uninstall"):
            self.assertIn("Preview only", self.cli(action))
            self.assertEqual(self.snapshot(), before)
        self.cli("upgrade", "--apply")
        self.assertIn("Restore", self.cli("rollback"))
        self.cli("rollback", "--apply")
        self.assertEqual(self.receipt.read_bytes(), original)

        (self.state / "operation.lock").touch()
        before = self.snapshot()
        report = json.loads(self.cli("doctor", "--json", code=1))
        self.assertTrue(report["blocked"])
        self.assertIn("No usable journal", self.cli("recover", code=1))
        self.assertEqual(self.snapshot(), before)

    def test_legacy_demo_uses_only_synthetic_data(self):
        cmd = "python -B -X utf8 scripts/migration_demo.py --verify-backup"
        for path in GUIDES:
            self.assertIn(cmd, blocks((ROOT / path).read_text("utf8"), "powershell"), path)
        before = self.snapshot()
        demo = subprocess.run(
            [sys.executable, *cmd.split()[1:]],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            check=True,
            timeout=20,
        )
        self.assertIn(b"Synthetic backup verified", demo.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_task_cards_and_dispatch_template(self):
        roles = ("IMPLEMENTATION", "READONLY", "INDEPENDENT_REVIEW", "RE_REVIEW")
        flags = "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        generator = f"python -B -X utf8 {flags} L1 --model MODEL_ID --local-title"
        for path in GUIDES:
            with self.subTest(path=path):
                guide = (ROOT / path).read_text("utf8")
                samples = blocks(guide, "text")
                self.assertEqual(len(samples), 5, "Expected a command template and four task cards")
                template, *cards = samples
                self.assertIn(generator, blocks(guide, "powershell"))
                self.assertTrue(template.startswith("& $env:ORCA_CLI_COMMAND orchestration worker-start "))
                self.assertIn("--worktree current --agent codex", template)
                seen = set()
                for role, card, kind in zip(roles, cards, ("local", "full", "local", "local"), strict=True):
                    self.assertIn("任务类型：" + role, card)
                    self.assertIn("工具需求：" + kind, card)
                    self.assertEqual(g.classify(card), kind)
                    args = (
                        subprocess.check_output(
                            [sys.executable, *generator.split()[1:]], cwd=ROOT, env=self.env, timeout=10
                        )
                        .decode()
                        .strip()
                    )
                    self.assertRegex(
                        args, r"^--model MODEL_ID --effort medium --task-title bridge-[0-9a-f]{32}$"
                    )
                    self.assertNotIn(args, seen)
                    seen.add(args)
                    spec = self.home / "task card.md"
                    spec.write_text(card, "utf8")
                    command = template.replace("ABSOLUTE_SPEC_PATH", str(spec)).replace(
                        "--model MODEL_ID --effort medium --task-title TASK_TITLE", args
                    )
                    self.assertIn(args, command)
                    payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
                    self.assertEqual(guard["evaluate"](payload)[0], "allow")
                    payload["toolCall"]["args"]["CommandLine"] = command.replace("--effort medium", "")
                    self.assertEqual(guard["evaluate"](payload)[0], "deny")
