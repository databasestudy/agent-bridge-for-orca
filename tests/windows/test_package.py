"""End to end with a packaged plugin, simulated host rows and the installed Codex binary."""

import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import unittest

from fixtures import ROOT, lab, read, write
from probe import check


def manage(h, action, *args, check=True):
    cmd = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-X",
        "utf8",
        ROOT / "bridge.py",
        action,
        "--home",
        h.profile,
        "--apply",
        *args,
    ]
    return subprocess.run(
        cmd,
        check=check,
        cwd=h.profile,
        env=dict(
            {k: v for k, v in os.environ.items() if k != "CODEX_HOME"},
            ORCA_CLI_COMMAND=str(h.cli),
        ),
        stdout=subprocess.PIPE,
        stderr=None if check else subprocess.PIPE,
        timeout=30,
    )


class PackagedWorkflow(unittest.TestCase):
    def installed_hook(self, h, index):
        plugin = h.profile / ".gemini/config/plugins/orca-agent-bridge"
        raw = {
            "hookEventName": "PreToolUse",
            "conversationId": "fixture",
            "cwd": str(h.path),
            "toolCall": {"name": "run_command", "args": {"CommandLine": h.commands[index]}},
        }
        output = subprocess.check_output(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", "hooks/pre_tool_use.py"],
            input=json.dumps(raw).encode(),
            cwd=plugin,
            env=h.env,
            timeout=5,
        )
        self.assertEqual(json.loads(output), {})

    def test_observe_mixed_workers_and_recovery(self):
        with lab() as h:
            plugin = h.profile / ".gemini/config/plugins/orca-agent-bridge"
            runtime = h.profile / ".codex/orca-agent-bridge"
            launcher = runtime / "launcher-v2.exe"
            config = h.config / "config.toml"
            # Ensure the actual app-server sees the disposable config, even
            # when Windows resolves the account directory independently.
            self.assertEqual(h.env.get("CODEX_HOME"), str(h.config))
            config.write_bytes(b'model = "package-test-model"\n' + config.read_bytes())
            original = config.read_bytes()

            def events():
                return [
                    json.loads(line)["reason"]
                    for f in (runtime / "logs").glob("route-*.jsonl")
                    for line in f.read_text("ascii").splitlines()
                ]

            manage(h, "install", "--with-runtime")
            self.assertEqual(read(runtime / "policy.json"), {"mode": "observe"})
            backup = next(h.profile.glob(".orca-agent-bridge/backup/*/runtime"))
            self.assertEqual(read(backup / "policy.json"), {"mode": "observe"})
            self.assertEqual((backup / "launcher-v2.exe").read_bytes(), launcher.read_bytes())
            self.assertEqual(read(runtime / "binding.json")["servers"], ["MCP_DOCKER", "node_repl"])
            self.assertTrue((runtime / "notify.exe").is_file())
            native, protected = check("native", h.binding["codex"], h.path, h.env)
            self.assertEqual(protected["model"], "package-test-model")
            self.installed_hook(h, 0)
            observed, original_protected = check("observe", launcher, h.path, h.worker(0))
            self.assertIn("would-local", events())
            self.assertEqual(original_protected, protected)
            self.assertEqual(observed["plugins"], native["plugins"])

            # Only this throwaway profile switches modes, after observation passed.
            write(runtime / "policy.json", {"mode": "enabled"})
            local = h.add(extra="\n检查本地舍入边界。")
            full = 1
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda i: self.installed_hook(h, i), (local, full)))
                pair = list(pool.map(lambda i: check("pair", launcher, h.path, h.worker(i)), (local, full)))
            (lean, left), (normal, right) = pair
            self.assertEqual(left, protected)
            self.assertEqual(right, protected)
            self.assertEqual((lean["mcp_servers"], lean["plugins"], lean["search"]), (2, 10, "disabled"))
            self.assertEqual(len(lean["localTextFeaturesDisabled"]), 4)
            for field in ("apps", "mcp_servers", "plugins", "search", "localTextFeaturesDisabled", "skills"):
                self.assertEqual(native[field], normal[field], field)
            self.assertEqual(sum(s["errors"] for s in (native, observed, lean, normal)), 0)
            self.assertIn("matched-local", events())
            self.assertIn("matched-full", events())
            self.assertEqual(h.calls("version"), 1)
            self.assertFalse((runtime / "DEGRADED.txt").exists())
            self.assertEqual(config.read_bytes(), original)
            manage(h, "rollback")
            self.assertFalse(runtime.exists())
            self.assertFalse(plugin.exists())
            self.assertEqual(config.read_bytes(), original)

    def candidate(self, h, backup, pin, expected=0):
        cli = ROOT / "benchmarks/check_candidate.py"
        self.assertTrue(cli.is_file(), "Missing read-only verification of the pinned package and backup")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                cli,
                "--home",
                h.profile,
                "--backup-id",
                backup,
                "--manifest-sha256",
                pin,
            ],
            cwd=h.profile,
            env=h.env,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, expected, result.stdout)
        self.assertEqual(result.stderr, b"")
        report = json.loads(result.stdout)
        self.assertEqual(report["activation"], "unverified")
        self.assertIs(report["dispatch_allowed"], False)
        return report

    def test_candidate_snapshot(self):
        with lab() as h:
            manage(h, "install", "--with-runtime")
            state = h.profile / ".orca-agent-bridge"
            (backup,) = (state / "backup").iterdir()
            pin = hashlib.sha256((state / "installed.json").read_bytes()).hexdigest()

            def snapshot():
                return {p: p.read_bytes() if p.is_file() else None for p in h.profile.rglob("*")}

            before = snapshot()
            self.assertEqual(
                self.candidate(h, backup.name, pin.upper()),
                {"schema": 1, "files": "verified", "activation": "unverified", "dispatch_allowed": False},
            )
            self.assertEqual(snapshot(), before)
            self.assertEqual(self.candidate(h, backup.name, "0" * 64, 1)["reason"], "manifest")
            self.assertEqual(self.candidate(h, "0" * 32, pin, 1)["reason"], "backup")
            saved = backup / "runtime/launcher-v2.exe"
            original = saved.read_bytes()
            saved.write_bytes(b"changed")
            self.assertEqual(self.candidate(h, backup.name, pin, 1)["reason"], "backup")
            saved.write_bytes(original)
            manage(h, "rollback")
            self.assertEqual(self.candidate(h, backup.name, pin, 1)["reason"], "installation")

    def test_candidate_must_match_source_even_when_receipts_agree(self):
        with lab() as h:
            manage(h, "install", "--with-runtime")
            state = h.profile / ".orca-agent-bridge"
            (backup,) = (state / "backup").iterdir()
            deployed = {
                "runtime": h.config / "orca-agent-bridge",
                "plugin": h.profile / ".gemini/config/plugins/orca-agent-bridge",
                "worker": h.config / "skills/orca-worker",
                "review": h.config / "skills/orca-review",
            }
            receipt = state / "installed.json"
            for group, name in (
                ("plugin", "hooks.json"),
                ("worker", "SKILL.md"),
                ("review", "SKILL.md"),
                ("runtime", "bridge_rules.py"),
                ("runtime", "profile_gate.py"),
                ("runtime", "compat.py"),
                ("runtime", "local-worker.config.toml"),
            ):
                with self.subTest(group=group, name=name):
                    paths = (deployed[group] / name, backup / group / name)
                    receipts = (receipt, backup / "installed.json")
                    original = {p: p.read_bytes() for p in (*paths, *receipts)}
                    try:
                        other = b"different candidate"
                        for p in paths:
                            p.write_bytes(other)
                        doc = read(receipt)
                        doc["files"][group][name] = hashlib.sha256(other).hexdigest()
                        for p in receipts:
                            write(p, doc)
                        pin = hashlib.sha256(receipt.read_bytes()).hexdigest()
                        self.assertEqual(self.candidate(h, backup.name, pin, 1)["reason"], "source")
                    finally:
                        for path, data in original.items():
                            path.write_bytes(data)
            manage(h, "rollback")

    def test_candidate_requires_observation_and_no_known_conflicts(self):
        with lab() as h:
            manage(h, "install", "--with-runtime")
            state = h.profile / ".orca-agent-bridge"
            (backup,) = (state / "backup").iterdir()
            pin = hashlib.sha256((state / "installed.json").read_bytes()).hexdigest()
            runtime = h.config / "orca-agent-bridge"
            policy = runtime / "policy.json"
            original = policy.read_bytes()
            for mode in ("enabled", "pilot", "off", "invalid"):
                with self.subTest(mode=mode):
                    write(policy, {"mode": mode})
                    self.assertEqual(self.candidate(h, backup.name, pin, 1)["reason"], "policy")
            policy.write_bytes(original)
            for path, reason in (
                (runtime / "DEGRADED.txt", "policy"),
                (state / "operation.lock", "installation"),
                (h.profile / ".gemini/config/plugins/personal-guardrails/hooks.json", "installation"),
                (h.profile / ".agents/skills/orca-worker", "installation"),
                (h.config / "worker-launcher", "installation"),
            ):
                with self.subTest(path=path.name):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"private test data")
                    try:
                        self.assertEqual(self.candidate(h, backup.name, pin, 1)["reason"], reason)
                    finally:
                        path.unlink()
            self.candidate(h, backup.name, pin)
            manage(h, "rollback")

    def test_benchmark_rehearsal(self):
        bench = ROOT / "benchmarks"
        cases = ["ledger", "order", "overlap", "trace", "boundary"]
        controls = ["mix-local", "mix-full", "reject"]
        self.assertCountEqual([p.stem for p in (bench / "controls").glob("*.md")], controls)
        with lab() as h:
            original = (h.config / "config.toml").read_bytes()
            runtime = h.config / "orca-agent-bridge"
            plugin = h.profile / ".gemini/config/plugins/orca-agent-bridge"
            manage(h, "install", "--with-runtime")
            launcher = runtime / "launcher-v2.exe"
            policy = runtime / "policy.json"
            self.assertEqual(read(policy), {"mode": "observe"})
            native, protected = check("baseline", h.binding["codex"], h.path, h.env)
            self.assertEqual(native["errors"], 0)

            def batch(names, reasons):
                ids = []
                for name in names:
                    index = h.add()
                    card = bench / ("cases" if name in cases else "controls") / (name + ".md")
                    data = card.read_bytes()
                    (h.here / f"派单 {index}.md").write_bytes(data)
                    h.tasks[index]["spec"] = data.decode("utf8")
                    ids.append(index)
                h.flush()
                with concurrent.futures.ThreadPoolExecutor(len(ids)) as pool:
                    list(pool.map(lambda i: self.installed_hook(h, i), ids))
                    results = list(
                        pool.map(lambda i: check("worker", launcher, h.path, h.worker(i)), reversed(ids))
                    )
                events = [
                    json.loads(line)
                    for f in (runtime / "logs").glob("route-*.jsonl")
                    for line in f.read_text("ascii").splitlines()
                ]
                for i, reason, (tools, settings) in zip(ids, reasons, reversed(results), strict=True):
                    proof = hashlib.sha256(h.workers[i]["dispatchId"].encode()).hexdigest()[:16]
                    self.assertEqual([e["reason"] for e in events if e["id"] == proof], [reason])
                    self.assertEqual(settings, protected)
                    self.assertEqual(tools["errors"], 0)
                    if reason == "matched-local":
                        self.assertEqual(
                            (tools["mcp_servers"], tools["plugins"], tools["search"]), (2, 10, "disabled")
                        )
                        self.assertEqual(len(tools["localTextFeaturesDisabled"]), 4)
                    else:
                        for key in (
                            "apps",
                            "mcp_servers",
                            "plugins",
                            "search",
                            "localTextFeaturesDisabled",
                            "skills",
                        ):
                            self.assertEqual(tools[key], native[key], key)

            for mode, reason in (("observe", "would-local"), ("enabled", "matched-local")):
                if mode == "enabled":
                    write(policy, {"mode": mode})
                batch(cases[:1], [reason])
                batch(cases[1:], [reason] * 4)
            batch(controls[:2], ["matched-local", "matched-full"])
            batch(controls[2:], ["matched-local"])
            self.assertFalse((runtime / "DEGRADED.txt").exists())
            manage(h, "rollback")
            self.assertFalse(runtime.exists())
            self.assertFalse(plugin.exists())
            self.assertEqual((h.config / "config.toml").read_bytes(), original)

        # The deliberately unbound run should warn. Use the fixture without a desktop notifier.
        with lab() as h:
            self.assertFalse((h.here / "notify.exe").exists())
            write(h.here / "run-current.json", {"result": {"run": None}})
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertEqual([e["reason"] for e in h.routes()], ["no-run", "no-local-intent"])
            self.assertIn("dispatch-no-local-intent", (h.here / "DEGRADED.txt").read_text("utf-8-sig"))

    def test_runtime_lifecycle(self):
        with lab() as h:
            runtime = h.config / "orca-agent-bridge"
            launcher = runtime / "launcher-v2.exe"
            policy = runtime / "policy.json"
            state = h.profile / ".orca-agent-bridge"
            config = h.config / "config.toml"
            original = config.read_bytes()
            command = h.profile / "synthetic-command.txt"
            command.write_bytes(b"personal-codex --custom")
            personal = h.config / "skills/personal/SKILL.md"
            personal.parent.mkdir(parents=True)
            personal.write_bytes(b"personal")
            manage(h, "install", "--with-runtime")
            saved = launcher.read_bytes()
            prefs = state / "config.toml"
            prefs.write_bytes(b'schema_version=1\n[models]\ndefault="synthetic"')
            preference = prefs.read_bytes()
            write(policy, {"mode": "off"})
            stale = runtime / "runtime/intent-old.json"
            stale.write_bytes(b"old")
            manage(h, "upgrade")
            self.assertEqual(read(policy), {"mode": "off"})
            self.assertFalse(stale.exists())
            archived = state / "archive" / read(state / "installed.json")["previous"]["archive"]
            self.assertEqual((archived / "runtime/runtime/intent-old.json").read_bytes(), b"old")
            write(policy, {"mode": "observe"})
            manage(h, "rollback")
            self.assertEqual(read(policy), {"mode": "off"})
            self.assertEqual(launcher.read_bytes(), saved)
            self.assertFalse(stale.exists())
            self.assertEqual(
                check("restored", launcher, h.path, h.env)[1],
                check("native", h.binding["codex"], h.path, h.env)[1],
            )
            write(policy, {"mode": "enabled"})
            manage(h, "upgrade")
            self.assertEqual(read(policy), {"mode": "observe"})
            manage(h, "rollback")
            self.assertEqual(read(policy), {"mode": "observe"})
            manage(h, "uninstall")
            self.assertFalse(runtime.exists())
            self.assertFalse((state / "installed.json").exists())
            self.assertEqual(command.read_bytes(), b"personal-codex --custom")
            self.assertEqual(config.read_bytes(), original)
            self.assertEqual(personal.read_bytes(), b"personal")
            self.assertEqual(prefs.read_bytes(), preference)

    def test_busy_receipt_reverses_moves_and_allows_retry(self):
        with lab() as h:
            manage(h, "install")
            state = h.profile / ".orca-agent-bridge"
            receipt = state / "installed.json"
            original = receipt.read_bytes()
            worker = h.config / "skills/orca-worker/SKILL.md"
            expected = worker.read_bytes()
            # A Windows read handle permits verification but denies the last rename.
            with receipt.open("rb"):
                result = manage(h, "uninstall", check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"WinError 32", result.stderr)
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertEqual(receipt.read_bytes(), original)
            self.assertEqual(worker.read_bytes(), expected)
            self.assertFalse((state / "operation.json").exists())
            self.assertFalse((state / "operation.lock").exists())
            self.assertIn(b"doctor --home", result.stderr)
            manage(h, "uninstall")
            self.assertFalse(receipt.exists())
            self.assertFalse(worker.exists())
