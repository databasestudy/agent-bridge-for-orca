"""Exercise the public commands in an empty home, without the user's settings."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_routing import ROOT, SPEC


class Distribution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bridge 测试 ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "ORCA_", "ANTIGRAVITY_"))
        }
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        self.plugin = self.home / ".gemini/config/plugins/orca-agent-bridge"
        self.worker = self.home / ".codex/skills/orca-worker"
        self.review = self.home / ".codex/skills/orca-review"

    def invoke(self, *argv, data=b"", code=0):
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", *argv],
            input=data,
            capture_output=True,
            timeout=8,
            cwd=self.home,
            env=self.env,
        )
        self.assertEqual(result.returncode, code, result.stderr.decode("utf8"))
        return result.stdout.decode("utf8")

    def bridge(self, action, *flags, code=0):
        return self.invoke(ROOT / "bridge.py", action, "--home", self.home, *flags, code=code)

    def test_dry_run(self):
        self.assertIn("orca-agent-bridge", self.bridge("install"))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_install_rollback(self):
        prior = self.home / ".codex/config.toml"
        prior.parent.mkdir()
        prior.write_bytes(b"# unchanged\n")
        self.bridge("install", "--apply")
        for path in (self.plugin / "skills/orca-codex-orchestrator", self.worker, self.review):
            self.assertTrue((path / "SKILL.md").is_file())
        self.assertTrue((self.plugin / "hooks/pre_tool_use.py").is_file())
        self.assertFalse((self.home / ".codex/orca-agent-bridge").exists())
        self.assertFalse((self.plugin / "tests").exists())
        self.assertFalse((self.plugin / "skills/orca-worker").exists())
        self.bridge("install", "--apply", code=1)
        self.bridge("rollback")
        self.assertTrue(self.plugin.exists())
        self.bridge("rollback", "--apply")
        for folder in (self.worker, self.review, self.plugin):
            self.assertFalse(folder.exists())
        self.assertEqual(prior.read_bytes(), b"# unchanged\n")
        self.assertTrue(list(self.home.glob(".orca-agent-bridge/archive/*/plugin/hooks.json")))

    def test_conflict_precedes_writes(self):
        self.review.mkdir(parents=True)
        sentinel = self.review / "SKILL.md"
        sentinel.write_bytes(b"unchanged")
        self.bridge("install", "--apply", code=1)
        self.assertFalse(self.worker.exists())
        self.assertFalse(self.plugin.exists())
        self.assertEqual(sentinel.read_bytes(), b"unchanged")

    def test_keep_edits_if_modified(self):
        self.bridge("install", "--apply")
        (self.worker / "SKILL.md").write_bytes(b"my changes")
        self.bridge("rollback", "--apply", code=1)
        self.assertTrue(self.plugin.exists())
        self.assertEqual((self.worker / "SKILL.md").read_bytes(), b"my changes")

    def test_default_bundle_never_starts_an_unmanaged_runtime(self):
        self.bridge("install", "--apply")
        other = self.home / ".codex/orca-agent-bridge"
        other.mkdir()
        (other / "binding.json").write_text("{}", "utf8")
        (other / "profile_gate.py").write_text(
            "from pathlib import Path\nPath('was-started').touch()\n", "utf8"
        )
        task = self.home / "task.md"
        task.write_text(SPEC, "utf8")
        cmd = f'orca orchestration worker-start --agent codex --spec-file "{task}" --model test --effort low'
        data = {
            "hookEventName": "PreToolUse",
            "conversationId": "mock",
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
        }
        hook = self.plugin / "hooks/pre_tool_use.py"
        self.assertEqual(json.loads(self.invoke(hook, data=json.dumps(data).encode())), {})
        self.assertFalse((other / "was-started").exists())

    def test_mid_install_failure_reverses_completed_moves(self):
        import importlib.util
        from unittest.mock import patch

        spec = importlib.util.spec_from_file_location("bridge", ROOT / "bridge.py")
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        rename = Path.rename

        def interrupt(src, dest):
            if dest == self.review:
                raise PermissionError("Simulated conflict at last move")
            return rename(src, dest)

        with (
            patch.object(Path, "rename", interrupt),
            patch("builtins.print"),
            patch.dict(os.environ, self.env, clear=True),
        ):
            with self.assertRaises(PermissionError):
                bridge.execute(self.home, "install", False, True)
        self.assertFalse(self.worker.exists())
        self.assertFalse(self.plugin.exists())
        self.assertFalse((self.home / ".orca-agent-bridge/installed.json").exists())
        self.bridge("install", "--apply")
        self.assertTrue(self.review.is_dir())

    def test_hook_neutral_and_deny(self):
        self.bridge("install", "--apply")
        hook = self.plugin / "hooks/pre_tool_use.py"
        spec = self.home / "sample task.md"
        spec.write_text(SPEC, "utf8")

        def call(command):
            data = {
                "hookEventName": "PreToolUse",
                "conversationId": "mock",
                "toolCall": {"name": "run_command", "args": {"CommandLine": command}},
            }
            return json.loads(self.invoke(hook, data=json.dumps(data).encode()))

        self.assertEqual(call("git status"), {})
        command = f'orca orchestration worker-start --agent codex --spec-file "{spec}"'
        self.assertEqual(call(command)["decision"], "deny")
        self.assertEqual(call(command + " --model example --effort medium"), {})
        spec.unlink()
        result = call(command + " --model example --effort medium")
        self.assertEqual(result["decision"], "deny")
        self.assertNotIn(str(self.home), result["reason"])

    def test_flags(self):
        script = ROOT / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        self.invoke(script, "L1", code=2)
        self.invoke(script, "L0", "--model", "bad value", code=2)
        for tier, effort in enumerate(("low", "medium", "high", "xhigh")):
            text = self.invoke(script, f"L{tier}", "--model", "example")
            self.assertEqual(text.strip(), f"--model example --effort {effort}")
        self.env["ORCA_BRIDGE_MODEL"] = "standard"
        self.env["ORCA_BRIDGE_LIGHT_MODEL"] = "small"
        self.assertIn("--model small ", self.invoke(script, "L0"))
        self.assertIn("--model standard ", self.invoke(script, "L1"))

    def test_doctor_empty(self):
        self.assertIn("Orca Agent Bridge", self.bridge("doctor"))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_doctor_usage(self):
        self.invoke(ROOT / "bridge.py", "doctor", "--home", self.home / "missing", code=1)
        for option in ("--apply", "--with-runtime", "--unknown"):
            self.bridge("doctor", option, code=2)

    def doctor(self, *args, code=0):
        result = json.loads(self.bridge("doctor", "--json", *args, code=code))
        self.assertEqual(result["schema"], 1)
        self.assertEqual(result["blocked"], bool(code))
        for check in result["checks"]:
            self.assertTrue(check["message"] and check["advice"])
            self.assertIn(check["status"], ("OK", "WARN", "UNKNOWN", "BLOCKED", "NOT_APPLICABLE"))
        return {c["id"]: c["status"] for c in result["checks"]}

    def test_doctor_report(self):
        self.assertIn("环境诊断", self.bridge("doctor"))
        self.assertEqual(self.doctor()["activation"], "UNKNOWN")
        self.assertNotIn("activation", self.doctor("--component", "skills"))
        self.assertEqual(self.doctor("--component", "plugin")["activation"], "UNKNOWN")
        self.bridge("doctor", "--component", "bad", code=2)
        self.bridge("install", "--json", code=2)
        self.bridge("rollback", "--component", "skills", code=2)
        report = json.loads(
            self.invoke(ROOT / "bridge.py", "doctor", "--home", self.home / "missing", "--json", code=1)
        )
        self.assertTrue(report["blocked"])

    def test_doctor_old_python(self):
        data = self.invoke(
            "-c",
            "import sys,runpy;sys.version_info=(3,10,0);sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')",
            ROOT / "bridge.py",
            "doctor",
            "--home",
            self.home,
            "--json",
            code=1,
        )
        self.assertIn("python", [x["id"] for x in json.loads(data)["checks"] if x["status"] == "BLOCKED"])

    def test_doctor_host(self):
        host = self.home / "host"
        host.mkdir()
        self.env.update(
            PATH=str(host), PROGRAMFILES=str(host), WINDIR=str(host), ORCA_CLI_COMMAND=str(host / "orca.exe")
        )
        self.assertEqual(self.doctor("--component", "skills")["python"], "OK")
        self.assertEqual(self.doctor()["antigravity"], "UNKNOWN")
        (host / ("agy.exe" if os.name == "nt" else "agy")).touch()
        self.assertEqual(self.doctor()["antigravity"], "OK")
        if os.name != "nt":
            self.assertEqual(self.doctor()["runtime"], "NOT_APPLICABLE")
            self.doctor("--component", "runtime", code=1)
            return

        # Windows can restore ProgramFiles at process creation. Set it inside the child.
        def runtime(code):
            script = "import sys,os,runpy;os.environ['ProgramFiles']=sys.argv.pop(1);sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')"
            data = self.invoke(
                "-c",
                script,
                host,
                ROOT / "bridge.py",
                "doctor",
                "--home",
                self.home,
                "--component",
                "runtime",
                "--json",
                code=code,
            )
            return {x["id"]: x["status"] for x in json.loads(data)["checks"]}

        missing = runtime(1)
        for name in ("orca", "compiler", "node"):
            self.assertEqual(missing[name], "BLOCKED")
        for name in ("orca.exe", "Microsoft.NET/Framework64/v4.0.30319/csc.exe", "nodejs/node.exe"):
            path = host / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        pkg = self.home / "AppData/Roaming/npm/node_modules/@openai/codex"
        (pkg / "bin").mkdir(parents=True)
        (pkg / "package.json").write_text('{"name":"@openai/codex"}', "utf8")
        (pkg / "bin/codex.js").touch()
        (pkg / "bin/codex.exe").touch()
        found = runtime(0)
        for key in ("node", "compiler", "codex", "orca"):
            self.assertEqual(found[key], "OK")
        self.assertEqual(found["compatibility"], "UNKNOWN")
        other = self.home / "empty"
        other.mkdir()
        result = self.invoke(ROOT / "bridge.py", "doctor", "--home", other, "--json")
        self.assertEqual(json.loads(result)["installation"], "fresh")

    @unittest.skipUnless(os.name == "nt", "Windows build layout")
    def test_doctor_missing_codex(self):
        script = """import sys,runpy,winreg
from unittest.mock import patch
sys.argv.pop(0)
with patch.object(winreg,'OpenKey',side_effect=OSError):
    runpy.run_path(sys.argv[0],run_name='__main__')
"""
        result = self.invoke(
            "-c",
            script,
            ROOT / "bridge.py",
            "doctor",
            "--home",
            self.home,
            "--component",
            "runtime",
            "--json",
            code=1,
        )
        self.assertIn("codex", [x["id"] for x in json.loads(result)["checks"] if x["status"] == "BLOCKED"])

    def test_doctor_legacy(self):
        self.bridge("install", "--apply")
        old = self.home / ".codex/worker-launcher"
        old.mkdir(parents=True)
        (old / "launcher-v2.exe").touch()
        (old / "policy.json").write_text('{"mode":"enabled"}', "utf8")
        self.assertEqual(self.doctor(code=1)["legacy"], "BLOCKED")
        self.assertIn("enabled", self.bridge("doctor", code=1))
        self.doctor("--component", "skills")
        self.doctor("--component", "plugin")
        hook = self.home / ".gemini/config/plugins/personal-guardrails/hooks.json"
        hook.parent.mkdir(parents=True)
        hook.touch()
        self.assertEqual(self.doctor("--component", "plugin", code=1)["personal_hook"], "BLOCKED")
        shared = self.home / ".agents/skills/orca-codex-orchestrator"
        shared.mkdir(parents=True)
        self.assertEqual(self.doctor("--component", "skills", code=1)["shared"], "BLOCKED")
        self.assertEqual(json.loads(self.bridge("doctor", "--json", code=1))["installation"], "mixed")

    def test_doctor_managed(self):
        self.bridge("install", "--apply")
        data = json.loads(self.bridge("doctor", "--json"))
        self.assertEqual(data["installation"], "managed")
        self.assertEqual(self.doctor()["manifest"], "OK")
        self.bridge("rollback", "--apply")
        self.worker.mkdir(parents=True)
        self.assertEqual(self.doctor("--component", "skills", code=1)["worker"], "BLOCKED")
        self.doctor("--component", "plugin")

    def test_doctor_manifest(self):
        self.bridge("install", "--apply")
        receipt = self.home / ".orca-agent-bridge/installed.json"
        original = json.loads(receipt.read_bytes())
        for invalid in (
            [],
            {},
            dict(original, format=True),
            dict(original, project="other"),
            dict(original, version=""),
            dict(original, runtime=1),
            dict(original, files={}),
            dict(original, files={**original["files"], "worker": {"../other": "a" * 64}}),
            dict(original, files={**original["files"], "worker": {"SKILL.md": "x"}}),
        ):
            receipt.write_text(json.dumps(invalid), "utf8")
            self.assertEqual(self.doctor(code=1)["manifest"], "BLOCKED")
        receipt.write_bytes(b"{")
        self.assertEqual(self.doctor(code=1)["manifest"], "BLOCKED")

    def test_doctor_drift(self):
        self.bridge("install", "--apply")
        (self.review / "SKILL.md").unlink()
        (self.worker / "SKILL.md").write_bytes(b"edit")
        (self.plugin / "personal.txt").touch()
        result = self.doctor(code=1)
        for name in ("review.missing", "worker.modified", "plugin.extra"):
            self.assertEqual(result[name], "BLOCKED")
        self.assertEqual(json.loads(self.bridge("doctor", "--json", code=1))["installation"], "damaged")

    def test_doctor_runtime_state(self):
        import hashlib

        self.bridge("install", "--apply")
        root = self.home / ".codex/orca-agent-bridge"
        root.mkdir()
        receipt = self.home / ".orca-agent-bridge/installed.json"
        data = json.loads(receipt.read_bytes())
        data["runtime"] = True
        data["files"]["runtime"] = {}
        for name in (
            "profile_gate.py",
            "bridge_rules.py",
            "compat.py",
            "binding.json",
            "launcher-v2.exe",
            "notify.exe",
            "local-worker.config.toml",
        ):
            (root / name).write_bytes(b"stub")
            data["files"]["runtime"][name] = hashlib.sha256(b"stub").hexdigest()
        receipt.write_text(json.dumps(data), "utf8")
        (root / "policy.json").write_text('{"mode":"observe"}', "utf8")
        for name in ("logs", "compat-cache", "runtime"):
            (root / name).mkdir()
            (root / name / "current").touch()
        self.assertEqual(self.doctor()["runtime"], "OK")
        self.assertIn("observe", self.bridge("doctor"))
        (root / "launcher-v2.exe").unlink()
        self.assertEqual(self.doctor(code=1)["runtime.missing"], "BLOCKED")

    def test_doctor_recovery(self):
        state = self.home / ".orca-agent-bridge"
        state.mkdir()
        (state / "operation.lock").touch()
        (state / "stage-interrupted").mkdir()
        self.env["CODEX_HOME"] = str(self.home / "custom")
        report = self.doctor(code=1)
        for name in ("lock", "staging", "codex_home"):
            self.assertEqual(report[name], "BLOCKED")
        old = self.home / ".codex/worker-launcher"
        old.mkdir(parents=True)
        (old / "DEGRADED.txt").touch()
        self.assertEqual(self.doctor(code=1)["degraded"], "WARN")
        self.assertNotEqual(json.loads(self.bridge("doctor", "--json", code=1))["installation"], "fresh")

    def test_doctor_custom_home(self):
        self.env["CODEX_HOME"] = str(self.home / ".codex")
        self.doctor()
        self.env["CODEX_HOME"] = str(self.home / "other")
        self.assertEqual(self.doctor("--component", "skills", code=1)["codex_home"], "BLOCKED")
        self.doctor("--component", "plugin")

    def test_doctor_links(self):
        outside = self.home / "outside"
        outside.mkdir()
        link = self.home / ".codex"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.doctor(code=1)["path"], "BLOCKED")
        self.invoke(ROOT / "bridge.py", "doctor", "--home", link, "--json", code=1)
        self.assertEqual(list(outside.iterdir()), [])

    def test_doctor_file_conflict(self):
        (self.home / ".codex").touch()
        self.assertEqual(self.doctor(code=1)["path"], "BLOCKED")
        (self.home / ".codex").unlink()
        self.worker.parent.mkdir(parents=True)
        self.worker.touch()
        self.assertEqual(self.doctor(code=1)["worker"], "BLOCKED")

    def test_doctor_passive(self):
        import hashlib

        secret = "private_sentinel_413"
        self.bridge("install", "--apply")
        (self.home / ".codex/auth.json").write_text(secret, "utf8")
        (self.home / ".codex/config.toml").write_text(secret, "utf8")
        (self.worker / secret).write_text(secret, "utf8")
        self.env["OPENAI_API_KEY"] = secret

        def snapshot():
            return {
                p.relative_to(self.home): (
                    p.stat().st_mtime_ns,
                    hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None,
                )
                for p in self.home.rglob("*")
            }

        before = snapshot()
        harness = r"""
import sys,os,runpy
def audit(event,args):
    if event=="open":
        path,_,flags=args
        if flags & (os.O_CREAT|os.O_TRUNC|os.O_APPEND|os.O_RDWR|os.O_WRONLY) or str(path).endswith(("auth.json","config.toml","private_sentinel_413")):
            raise AssertionError(event)
    if event in {"os.mkdir","os.rename","os.remove","os.rmdir","os.system","os.chmod","os.utime","subprocess.Popen","socket.connect"}:
        raise AssertionError(event)
sys.addaudithook(audit)
sys.argv.pop(0)
runpy.run_path(sys.argv[0],run_name="__main__")
"""

        def report(*flags, code=1):
            p = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-X",
                    "utf8",
                    "-c",
                    harness,
                    ROOT / "bridge.py",
                    "doctor",
                    "--home",
                    self.home,
                    *flags,
                ],
                capture_output=True,
                cwd=self.home,
                env=self.env,
                timeout=8,
            )
            self.assertEqual(p.returncode, code)
            if code == 1:
                self.assertEqual(p.stderr, b"")
            for text in (p.stdout, p.stderr):
                self.assertNotIn(secret.encode(), text)
                self.assertNotIn(str(self.home).encode(), text)
            return p.stdout

        self.assertEqual(report("--json"), report("--json"))
        self.assertIn("BLOCKED", report().decode())
        report("--component", secret, code=2)
        report("--" + secret, code=2)
        self.assertEqual(snapshot(), before)

    def test_doctor_other_shared_skills(self):
        for name in ("orca-worker", "orca-review"):
            (self.home / ".agents/skills" / name).mkdir(parents=True)
        checks = self.doctor("--component", "skills", code=1)
        self.assertEqual(checks["shared.worker"], "BLOCKED")
        self.assertEqual(checks["shared.review"], "BLOCKED")
        self.doctor("--component", "plugin")

    def test_doctor_staging_not_fresh(self):
        (self.home / ".orca-agent-bridge/stage-orphan").mkdir(parents=True)
        data = json.loads(self.bridge("doctor", "--json", code=1))
        self.assertEqual(data["installation"], "incomplete")

    def test_doctor_duplicate_fields(self):
        self.bridge("install", "--apply")
        receipt = self.home / ".orca-agent-bridge/installed.json"
        receipt.write_bytes(b'{"runtime":true,' + receipt.read_bytes()[1:])
        self.assertEqual(self.doctor(code=1)["manifest"], "BLOCKED")

    def test_doctor_runtime_file(self):
        target = self.home / ".codex/orca-agent-bridge"
        target.parent.mkdir()
        target.touch()
        self.assertEqual(self.doctor(code=1)["runtime"], "BLOCKED")

    @unittest.skipUnless(os.name == "nt", "Windows npm discovery")
    def test_doctor_skips_linked_native(self):
        import _winapi

        pkg = self.home / "AppData/Roaming/npm/node_modules/@openai/codex"
        (pkg / "bin").mkdir(parents=True)
        (pkg / "bin/codex.js").touch()
        (pkg / "package.json").write_text('{"name":"@openai/codex"}', "utf8")
        separate = self.home / "separate"
        (separate / "bin").mkdir(parents=True)
        (separate / "bin/codex.exe").touch()
        arch = "arm64" if self.env.get("PROCESSOR_ARCHITECTURE") == "ARM64" else "x64"
        link = pkg / "node_modules/@openai" / ("codex-win32-" + arch)
        link.parent.mkdir(parents=True)
        _winapi.CreateJunction(str(separate), str(link))
        self.assertEqual(self.doctor()["codex"], "WARN")

    def test_doctor_unsupported_python_with_install(self):
        self.bridge("install", "--apply")
        script = """import sys,runpy,hashlib
sys.version_info=(3,10,0)
del hashlib.file_digest
sys.argv.pop(0)
runpy.run_path(sys.argv[0],run_name="__main__")
"""
        data = self.invoke("-c", script, ROOT / "bridge.py", "doctor", "--home", self.home, "--json", code=1)
        self.assertTrue(json.loads(data)["blocked"])

    def test_doctor_linked_receipt(self):
        self.bridge("install", "--apply")
        receipt = self.home / ".orca-agent-bridge/installed.json"
        actual = receipt.rename(receipt.with_suffix(".original"))
        try:
            receipt.symlink_to(actual)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Windows without symlink privilege. Simulate the filesystem metadata
            # and fail if doctor opens the file despite its symbolic link type.
            receipt.write_bytes(actual.read_bytes())
            script = """import sys,runpy,stat,os
from pathlib import Path
from unittest.mock import patch
original=Path.lstat
def linked(path):
    info=original(path)
    if path.name=='installed.json':
        return os.stat_result((stat.S_IFLNK, *info[1:]))
    return info
sys.argv.pop(0)
with patch.object(Path,'lstat',linked):
    runpy.run_path(sys.argv[0],run_name='__main__')
"""
            data = self.invoke(
                "-c", script, ROOT / "bridge.py", "doctor", "--home", self.home, "--json", code=1
            )
            self.assertIn("path", [x["id"] for x in json.loads(data)["checks"] if x["status"] == "BLOCKED"])
            return
        self.assertEqual(self.doctor(code=1)["path"], "BLOCKED")
        self.assertTrue(receipt.is_symlink())

    def test_flags_config_precedence(self):
        self.bridge("install", "--apply")
        script = self.plugin / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        cfg = self.home / ".orca-agent-bridge/config.toml"
        cfg.write_text(
            'schema_version=1\n[models]\ndefault="normal"\nlight="small"\n[effort]\nL2="high"\n', "utf8"
        )
        self.assertEqual(self.invoke(script, "L0").strip(), "--model small --effort low")
        self.assertEqual(self.invoke(script, "L2").strip(), "--model normal --effort high")
        self.env["ORCA_BRIDGE_MODEL"] = "from-env"
        self.assertIn("--model from-env ", self.invoke(script, "L0"))
        self.env["ORCA_BRIDGE_LIGHT_MODEL"] = "fast"
        self.assertIn("--model fast ", self.invoke(script, "L0"))
        self.assertIn("--model manual ", self.invoke(script, "L0", "--model", "manual"))
        self.assertIn("--model from-env ", self.invoke(script, "L3"))
        self.bridge("rollback", "--apply")
        self.assertTrue(cfg.is_file())

    def test_flags_invalid_config(self):
        script = ROOT / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        cfg = self.home / ".orca-agent-bridge/config.toml"
        cfg.parent.mkdir()
        for bad in (
            "",
            "schema_version=true",
            "schema_version=2",
            "schema_version=1\n[auth]",
            "schema_version=1\nmodels=1",
            "schema_version=1\n[models]\nother=1",
            'schema_version=1\n[models]\ndefault="bad name"',
            'schema_version=1\n[effort]\nL0="xhigh"',
            'schema_version=1\n[effort]\nL4="ultra"',
            'schema_version=1\n[models]\nlight="a"\nlight="b"',
            "[invalid",
        ):
            with self.subTest(bad=bad):
                cfg.write_text(bad, "utf8")
                self.assertEqual(self.invoke(script, "L1", "--model", "manual", code=2), "")
        cfg.write_text('schema_version=1\n[models]\nlight="small"', "utf8")
        self.invoke(script, "L1", code=2)
        self.invoke(script, "L0", "--model", "a", "--model", "b", code=2)
        self.env["ORCA_BRIDGE_MODEL"] = "bad name"
        self.invoke(script, "L0", code=2)

    def test_flags_legacy_layout(self):
        self.bridge("install", "--apply")
        receipt = self.home / ".orca-agent-bridge/installed.json"
        data = json.loads(receipt.read_bytes())
        key = "skills/orca-codex-orchestrator/scripts/bridge_rules.py"
        data["files"]["plugin"].pop(key)
        data.pop("layer", None)
        (self.plugin / key).unlink()
        receipt.write_text(json.dumps(data), "utf8")
        self.assertEqual(self.doctor()["manifest"], "OK")
        self.bridge("rollback", "--apply")

    def test_flags_example(self):
        cfg = self.home / ".orca-agent-bridge/config.toml"
        cfg.parent.mkdir()
        cfg.write_bytes((ROOT / "examples/config.example.toml").read_bytes())
        script = ROOT / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        self.invoke(script, "L1", code=2)
        self.assertIn("--model manual ", self.invoke(script, "L1", "--model", "manual"))

    def test_flags_skill_preferences(self):
        script = ROOT / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        cfg = self.home / ".orca-agent-bridge/config.toml"
        cfg.parent.mkdir()
        base = "schema_version=1\n[routing]\n"
        for suffix in (
            'mode="enabled"',
            'approval_policy="never"',
            'local_skills=["*"]',
            'local_skills=["tdd","tdd"]',
            'local_skills="foo"',
            'local_skills=["captain-crew"]',
        ):
            cfg.write_text(base + suffix, "utf8")
            self.invoke(script, "L2", "--model", "ok", code=2)
        cfg.write_text(base + 'local_skills=["tdd","my-text-check"]', "utf8")
        self.assertIn("--effort high", self.invoke(script, "L2", "--model", "ok"))

    def test_flags_local_title(self):
        script = ROOT / "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py"
        first = self.invoke(script, "L1", "--model", "sample", "--local-title")
        self.assertRegex(first, r"^--model sample --effort medium --task-title bridge-[0-9a-f]{32}\r?\n$")
        self.assertNotEqual(first, self.invoke(script, "L1", "--model", "sample", "--local-title"))

    def test_layer_preview(self):
        skills = self.bridge("install", "--skills")
        self.assertIn("orca-codex-orchestrator", skills)
        self.assertIn("orca-worker", skills)
        self.assertNotIn(".gemini", skills)
        plugin = self.bridge("install", "--plugin")
        for word in ("plugin", "Antigravity", "backup", "archive", "rollback", "Python"):
            self.assertIn(word, plugin)
        self.assertNotIn("orca-worker", plugin)
        self.bridge("install", "--skills", "--with-runtime", code=2)
        self.assertFalse(list(self.home.iterdir()))

    def test_layer_shared_conflicts(self):
        for rel, key in (
            (".agents/skills/orca-worker", "shared.worker"),
            (".gemini/config/plugins/personal-guardrails/hooks.json", "personal_hook"),
            (".codex/worker-launcher", "legacy"),
        ):
            path = self.home / rel
            path.mkdir(parents=True, exist_ok=True)
            flags = ["--with-runtime"] if key == "legacy" else []
            for extra in ([], ["--apply"]):
                self.assertIn(key, self.bridge("install", *flags, *extra, code=1))
            self.assertFalse((self.home / ".orca-agent-bridge").exists())
            path.rmdir()

    def test_layer_skills_existing_plugin_coordinator(self):
        # A manually installed plugin already supplies the same coordinator.
        skill = self.plugin / "skills/orca-codex-orchestrator/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_bytes(b"personal")
        self.assertEqual(self.doctor("--component", "skills", code=1)["plugin.coordinator"], "BLOCKED")
        for args in ([], ["--apply"]):
            self.assertIn("plugin.coordinator", self.bridge("install", "--skills", *args, code=1))
        self.assertFalse((self.home / ".orca-agent-bridge").exists())
        self.assertEqual(skill.read_bytes(), b"personal")

    def test_layer_duplicate_after_skills_install(self):
        self.bridge("install", "--skills", "--apply")
        self.doctor("--component", "skills")
        duplicate = self.plugin / "skills/orca-codex-orchestrator"
        duplicate.mkdir(parents=True)
        self.assertEqual(self.doctor("--component", "skills", code=1)["plugin.coordinator"], "BLOCKED")
        self.bridge("rollback", "--apply")
        self.assertTrue(duplicate.exists())

    def test_layer_install(self):
        for layer, keys in (("--skills", {"coordinator", "worker", "review"}), ("--plugin", {"plugin"})):
            self.bridge("install", layer, "--apply")
            state = self.home / ".orca-agent-bridge"
            receipt = state / "installed.json"
            self.assertEqual(set(json.loads(receipt.read_bytes())["files"]), keys)
            self.assertEqual(self.doctor()["manifest"], "OK")
            self.assertEqual(self.plugin.exists(), layer == "--plugin")
            self.assertEqual(
                (self.home / ".agents/skills/orca-codex-orchestrator/scripts/bridge_rules.py").is_file(),
                layer == "--skills",
            )
            self.assertEqual(self.worker.exists(), layer == "--skills")
            self.bridge("install", layer, code=1)
            self.bridge("rollback", "--apply")
            self.assertFalse(receipt.exists())

    def test_layer_corrupt_receipt(self):
        self.bridge("install", "--apply")
        receipt = self.home / ".orca-agent-bridge/installed.json"
        for raw in (b"[]", b'{"format":1}', b"{"):
            receipt.write_bytes(raw)
            p = subprocess.run(
                [sys.executable, "-B", ROOT / "bridge.py", "rollback", "--home", self.home, "--apply"],
                capture_output=True,
                env=self.env,
            )
            self.assertEqual(p.returncode, 1)
            self.assertNotIn(b"Traceback", p.stderr)
            self.assertTrue(self.plugin.exists())

    def test_layer_backup(self):
        import hashlib

        self.bridge("install", "--apply")
        state = self.home / ".orca-agent-bridge"
        backup = next((state / "backup").glob("*/installed.json"), None)
        self.assertIsNotNone(backup)
        self.assertEqual(backup.read_bytes(), (state / "installed.json").read_bytes())
        metadata = json.loads(backup.read_bytes())
        for component, files in metadata["files"].items():
            for name, digest in files.items():
                self.assertEqual(
                    hashlib.sha256((backup.parent / component / name).read_bytes()).hexdigest(), digest
                )

    def test_layer_staging_changed_during_backup(self):
        import runpy
        import shutil
        from unittest.mock import patch

        execute = runpy.run_path(str(ROOT / "bridge.py"))["execute"]
        copy = shutil.copytree

        def corrupt(src, dest, *args, **kwargs):
            result = copy(src, dest, *args, **kwargs)
            if Path(src).name.startswith("stage-"):
                (src / "worker/SKILL.md").write_bytes(b"changed")
            return result

        with (
            patch.dict(os.environ, self.env, clear=True),
            patch.object(shutil, "copytree", corrupt),
            patch("builtins.print"),
        ):
            with self.assertRaises(ValueError):
                execute(self.home, "install", False, True)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.worker.exists())

    def interrupt_layer(self, action):
        script = """import os,sys,runpy
from pathlib import Path
rename=Path.rename
def stop(src,dst):
    result=rename(src,dst)
    if src.name in ("plugin","orca-agent-bridge"):
        os._exit(71)
    return result
Path.rename=stop
sys.argv.pop(0)
runpy.run_path(sys.argv[0],run_name='__main__')
"""
        self.invoke("-c", script, ROOT / "bridge.py", action, "--home", self.home, "--apply", code=71)
        return self.home / ".orca-agent-bridge"

    def test_layer_interrupted_install(self):
        state = self.interrupt_layer("install")
        self.assertTrue((state / "operation.json").is_file())
        self.assertEqual(self.doctor(code=1)["pending"], "BLOCKED")
        report = self.bridge("recover")
        self.assertIn("Reverse plugin", report)
        self.assertIn("Pending worker", report)
        self.assertTrue((state / "operation.lock").exists())
        self.bridge("recover", "--apply", code=2)
        (self.plugin / "mine").touch()
        self.bridge("recover", code=1)
        self.assertTrue((self.plugin / "mine").exists())

    def test_layer_interrupted_rollback(self):
        self.bridge("install", "--apply")
        state = self.interrupt_layer("rollback")
        self.assertIn("Reverse plugin", self.bridge("recover"))
        self.plugin.mkdir()
        self.bridge("recover", code=1)
        self.assertTrue(self.plugin.exists())
        (state / "operation.lock").unlink()
        self.bridge("rollback", "--apply", code=1)
        self.assertTrue(self.worker.exists())

    def test_layer_stale_lock(self):
        state = self.home / ".orca-agent-bridge"
        state.mkdir()
        (state / "operation.lock").touch()
        self.bridge("install", "--apply", code=1)
        self.bridge("recover", code=1)
        self.assertTrue((state / "operation.lock").exists())

    def test_layer_administrative_conflict(self):
        state = self.home / ".orca-agent-bridge"
        state.mkdir()
        (state / "backup").write_bytes(b"mine")
        self.bridge("install", "--skills", code=1)
        self.assertEqual((state / "backup").read_bytes(), b"mine")

    def test_layer_collision_and_retry(self):
        for option, target in (("--skills", self.worker), ("--plugin", self.plugin)):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"mine")
            self.bridge("install", option, "--apply", code=1)
            self.assertEqual(target.read_bytes(), b"mine")
            target.unlink()
            self.bridge("install", option, "--apply")
            self.bridge("install", option, "--apply", code=1)
            self.bridge("rollback", "--apply")
            self.assertFalse(target.exists())

    def test_layer_junction(self):
        outside = self.home / "external"
        outside.mkdir()
        for option, name in (("--skills", ".agents"), ("--plugin", ".gemini")):
            link = self.home / name
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(outside), str(link))
            else:
                link.symlink_to(outside, target_is_directory=True)
            self.bridge("install", option, "--apply", code=1)
            self.assertFalse(list(outside.iterdir()))
        self.assertFalse((self.home / ".orca-agent-bridge").exists())

    def test_layer_recovery_backup_changed(self):
        state = self.interrupt_layer("install")
        backup = next((state / "backup").glob("*/worker/SKILL.md"))
        backup.write_text("edited", "utf8")
        self.bridge("recover", code=1)
        self.assertEqual(backup.read_text("utf8"), "edited")
        self.assertTrue(self.plugin.exists())

    def test_layer_late_hook_conflict(self):
        import runpy
        import shutil
        from unittest.mock import patch

        execute = runpy.run_path(str(ROOT / "bridge.py"))["execute"]
        copy = shutil.copytree
        hook = self.home / ".gemini/config/plugins/personal-guardrails/hooks.json"

        def late_hook(src, dest, *args, **kwargs):
            result = copy(src, dest, *args, **kwargs)
            if Path(src).name.startswith("stage-"):
                hook.parent.mkdir(parents=True)
                hook.touch()
            return result

        with (
            patch.dict(os.environ, self.env, clear=True),
            patch.object(shutil, "copytree", late_hook),
            patch("builtins.print"),
        ):
            with self.assertRaises(ValueError):
                execute(self.home, "install", False, True)
        self.assertTrue(hook.exists())
        self.assertFalse(self.plugin.exists())
