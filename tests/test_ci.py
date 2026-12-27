"""Black-box checks of CI reports in disposable source trees, without live dispatch."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET = "private-fixture-value"
DISTRIBUTION = (
    ".gitattributes",
    ".gitignore",
    ".github/ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "SECURITY.md",
    "docs/history.md",
    "docs/orca-guide.md",
    "docs/release.md",
    "docs/setup.md",
    "docs/verification.md",
    "scripts/source-files.txt",
    "benchmarks/README.md",
)
BENCHMARK = (
    "benchmarks/report.py",
    "benchmarks/example.json",
    "benchmarks/cases/ledger.md",
    "benchmarks/cases/order.md",
    "benchmarks/cases/overlap.md",
    "benchmarks/cases/trace.md",
    "benchmarks/cases/boundary.md",
    "benchmarks/check_controls.py",
    "benchmarks/check_candidate.py",
    "benchmarks/check_skill_sources.py",
    "benchmarks/check_run_binding.py",
    "benchmarks/check_preflight.py",
    "benchmarks/billing_signals.py",
    "benchmarks/preflight_hooks.py",
    "benchmarks/preflight_ledger.py",
    "benchmarks/preflight.meter.example.json",
    "benchmarks/preflight.example.json",
    "benchmarks/controls.example.json",
    "benchmarks/controls/mix-local.md",
    "benchmarks/controls/mix-full.md",
    "benchmarks/controls/reject.md",
)


class ReportCase(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="bridge CI ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        shutil.copytree(ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "tests").mkdir()
        self.sample = self.root / "tests/test_sample.py"
        self.sample.write_text(
            "import unittest\n\n\nclass Sample(unittest.TestCase):\n    def test_ok(self):\n        pass\n",
            "utf8",
        )
        self.env = dict(os.environ, PATH="", PRIVATE_SENTINEL=SECRET)
        self.env.pop("ORCA_CLI_COMMAND", None)

    def invoke(self, script, profile, code):
        target = self.root / "scripts" / script
        self.assertTrue(target.is_file(), f"Missing CI entry point {script}")
        p = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", target, profile],
            env=self.env,
            cwd=self.root,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(p.returncode, code, p.stderr.decode("utf8"))
        for text in (SECRET, str(self.root)):
            self.assertNotIn(text, (p.stdout + p.stderr).decode("utf8"))
        return json.loads(p.stdout)


class SuiteResults(ReportCase):
    def test_discovers_project_imports(self):
        self.sample.write_text("from scripts import migration_demo\n" + self.sample.read_text("utf8"), "utf8")
        self.assertEqual(self.invoke("ci_suite.py", "base", 0)["tests"]["passed"], 1)

    def test_passed_count(self):
        tests = self.invoke("ci_suite.py", "base", 0)["tests"]
        self.assertEqual((tests["run"], tests["passed"], tests["skipped"]), (1, 1, 0))

    def test_skips_and_subtest_failures_are_not_passes(self):
        with self.sample.open("a", encoding="utf8") as f:
            f.write(f"""
    def test_skipped(self):
        self.skipTest("{SECRET}")

    def test_failed(self):
        print("{SECRET}")
        for i in range(2):
            with self.subTest(i=i):
                self.fail("{SECRET}")
""")
        tests = self.invoke("ci_suite.py", "base", 1)["tests"]
        self.assertEqual((tests["run"], tests["passed"], tests["skipped"]), (3, 1, 1))
        self.assertEqual(tests["failures"], 2)

    def test_windows_requires_package_tests_before_probing(self):
        (self.root / "tests/windows").mkdir()
        report = self.invoke("ci_suite.py", "windows", 1)
        self.assertEqual(report["reason"], "missing_package_tests")
        self.assertEqual(report["tests"]["run"], 0)

    def test_empty_and_only_skipped(self):
        self.sample.write_text("", "utf8")
        self.assertEqual(self.invoke("ci_suite.py", "base", 1)["tests"]["run"], 0)
        self.sample.write_text("import unittest\nraise unittest.SkipTest('missing host')\n", "utf8")
        tests = self.invoke("ci_suite.py", "base", 1)["tests"]
        self.assertEqual((tests["passed"], tests["skipped"]), (0, 1))


class Acceptance(ReportCase):
    def setUp(self):
        super().setUp()
        for folder in (".antigravity-plugin", "assets", "hooks", "skills", "runtime"):
            shutil.copytree(ROOT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "docs").mkdir()
        (self.root / "benchmarks/cases").mkdir(parents=True)
        (self.root / "benchmarks/controls").mkdir()
        for name in (
            "bridge.py",
            "hooks.json",
            "ruff.toml",
            "README.md",
            "docs/quickstart.md",
            "docs/quickstart.en.md",
            *BENCHMARK,
            *DISTRIBUTION,
        ):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.root / name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env.update(PATH=str(self.bin), USERPROFILE=str(self.root), HOME=str(self.root))

    def tool(self, name, version, output, code=0):
        # Command-line doubles for installations that need no real host executables.
        if os.name == "nt":
            path = self.bin / (name + ".cmd")
            body = f'@echo off\nif "%1"=="--version" (echo {version}& exit /b 0)\necho {output}\nexit /b {code}\n'
        else:
            path = self.bin / name
            body = f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo '{version}'; exit 0; fi
echo '{output}'
exit {code}
"""
        path.write_text(body, "ascii")
        path.chmod(0o755)

    def offline(self, code):
        return self.invoke("verify_ci.py", "offline", code)

    def test_missing_ruff_does_not_hide_base_and_install(self):
        report = self.offline(1)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["profile"], "offline")
        self.assertEqual(report["exit_code"], 1)
        self.assertEqual(report["versions"]["python"], ".".join(map(str, sys.version_info[:3])))
        self.assertTrue(report["platform"]["system"])
        checks = report["checks"]
        for key in ("lint", "format"):
            self.assertEqual(checks[key]["status"], "not_run")
            self.assertEqual(checks[key]["reason"], "missing_ruff")
            self.assertIsNone(checks[key]["exit_code"])
        self.assertEqual(checks["base"]["tests"]["passed"], 1)
        self.assertEqual(checks["package"]["status"], "passed")
        for key in ("plugin_source", "plugin_installed", "windows", "live"):
            self.assertEqual(checks[key]["status"], "not_run")
        self.assertEqual(checks["live"]["reason"], "requires_authorization")
        self.assertFalse((self.root / ".orca-agent-bridge").exists())

    def test_offline_source_changes_and_live_rejection(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        report = self.offline(0)
        self.assertRegex(report["source_sha256"], "^[a-f0-9]{64}$")
        self.assertEqual(report["versions"]["ruff"], "0.16.9")
        for key in ("lint", "format", "base", "package"):
            self.assertEqual(report["checks"][key]["exit_code"], 0)
        self.assertEqual(report["exit_code"], 0)
        with self.sample.open("a", encoding="utf8") as f:
            f.write("\n# changed\n")
        self.assertNotEqual(report["source_sha256"], self.offline(0)["source_sha256"])
        result = subprocess.run(
            [sys.executable, "-B", self.root / "scripts/verify_ci.py", "live"],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)

    def test_failing_commands_preserve_evidence(self):
        self.tool("ruff", "ruff 0.16.9", SECRET, 17)
        self.sample.write_text("import unittest\nraise unittest.SkipTest('skip')\n", "utf8")
        (self.root / "skills/orca-review/SKILL.md").unlink()
        report = self.offline(1)
        checks = report["checks"]
        self.assertEqual(checks["lint"]["exit_code"], 17)
        self.assertEqual(checks["format"]["exit_code"], 17)
        self.assertEqual(checks["base"]["tests"]["skipped"], 1)
        for key in ("lint", "format", "base", "package"):
            self.assertEqual(checks[key]["status"], "failed")

    def test_missing_source_returns_report_without_paths(self):
        (self.root / "bridge.py").unlink()
        report = self.offline(1)
        self.assertIsNone(report["source_sha256"])
        self.assertEqual(report["reason"], "source_unavailable")
        self.assertEqual(report["checks"]["base"]["status"], "not_run")

    def test_digest_covers_distribution(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        digest = self.offline(0)["source_sha256"]
        for name in ("TODO.md", "HANDOVER.md", "docs/candidate-0.2.md"):
            (self.root / name).write_text(SECRET, "ascii")
        self.assertEqual(self.offline(0)["source_sha256"], digest)
        for name in DISTRIBUTION:
            with self.subTest(name=name):
                with (self.root / name).open("ab") as f:
                    f.write(b"\n")
                changed = self.offline(0)["source_sha256"]
                self.assertNotEqual(digest, changed)
                digest = changed
        (self.root / "LICENSE").unlink()
        self.assertEqual(self.offline(1)["reason"], "source_unavailable")

    def test_digest_tracks_quickstart_inputs(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        digest = self.offline(0)["source_sha256"]
        for name in ("README.md", "docs/quickstart.md", "docs/quickstart.en.md"):
            with self.subTest(name=name):
                with (self.root / name).open("a", encoding="utf8") as f:
                    f.write("\nExample change\n")
                changed = self.offline(0)["source_sha256"]
                self.assertNotEqual(digest, changed)
                digest = changed
        (self.root / "docs/quickstart.en.md").unlink()
        self.assertEqual(self.offline(1)["reason"], "source_unavailable")

    def test_digest_tracks_benchmark_but_excludes_user_runs(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        digest = self.offline(0)["source_sha256"]
        (self.root / "benchmarks/user-run.json").write_text(SECRET, "ascii")
        (self.root / ".local").mkdir()
        (self.root / ".local/trial.json").write_text(SECRET, "ascii")
        (self.root / ".local/meter.json").write_text(SECRET, "ascii")
        (self.root / "benchmarks/preflight.meter.json").write_text(SECRET, "ascii")
        (self.root / ".local/controls.json").write_text(SECRET, "ascii")
        self.assertEqual(self.offline(0)["source_sha256"], digest)
        for rel in BENCHMARK:
            with self.subTest(rel=rel):
                path = self.root / rel
                path.write_bytes(path.read_bytes() + b"\n")
                changed = self.offline(0)["source_sha256"]
                self.assertNotEqual(digest, changed)
                digest = changed
        for card in (
            "cases/order.md",
            "controls/reject.md",
            "check_candidate.py",
            "check_skill_sources.py",
            "check_run_binding.py",
            "check_preflight.py",
            "billing_signals.py",
            "preflight_hooks.py",
            "preflight_ledger.py",
            "preflight.meter.example.json",
            "preflight.example.json",
        ):
            with self.subTest(missing=card):
                path = self.root / "benchmarks" / card
                previous = path.read_bytes()
                path.unlink()
                self.assertEqual(self.offline(1)["reason"], "source_unavailable")
                path.write_bytes(previous)

    def test_digest_ignores_personal_runtime_state(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        original = self.offline(0)["source_sha256"]
        for rel in ("runtime/binding.json", "runtime/policy.json", "runtime/runtime/intent.json"):
            path = self.root / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text(SECRET, "ascii")
        self.assertEqual(self.offline(0)["source_sha256"], original)

    def test_source_changed_while_testing(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        self.sample.write_text(
            "from pathlib import Path\n"
            "Path(__file__).with_name('generated.py').write_bytes(b'changed')\n"
            + self.sample.read_text("utf8"),
            "utf8",
        )
        report = self.offline(1)
        self.assertEqual(report["checks"]["base"]["status"], "passed")
        self.assertEqual(report["reason"], "source_changed")

    def test_crash_keeps_real_exit_code(self):
        self.tool("ruff", "ruff 0.16.9", SECRET)
        self.sample.write_text("import os\nos._exit(77)\n", "utf8")
        base = self.offline(1)["checks"]["base"]
        self.assertEqual(base["exit_code"], 77)
        self.assertEqual(base["status"], "failed")

    def integration(self):
        # Explicitly missing host: never start a real Windows suite from a unit test.
        self.env["ORCA_CLI_COMMAND"] = str(self.root / "missing/orca.exe")
        return self.invoke("verify_ci.py", "integration", 1)

    def test_integration_missing_dependencies(self):
        report = self.integration()
        checks = report["checks"]
        for key in ("plugin_source", "plugin_installed"):
            self.assertEqual(checks[key]["status"], "not_run")
            self.assertEqual(checks[key]["reason"], "missing_agy")
        self.assertEqual(checks["windows"]["status"], "not_run")
        self.assertIn("orca" if os.name == "nt" else "windows", checks["windows"]["missing"])
        self.assertIsNone(checks["windows"]["exit_code"])
        self.assertEqual(checks["live"]["status"], "not_run")
        self.assertEqual(checks["base"]["status"], "not_run")

    def test_integration_checks_both_plugin_layouts(self):
        for count, passing in ((3, "plugin_source"), (1, "plugin_installed")):
            output = json.dumps({"name": "orca-agent-bridge", "components": {"skills": count, "hooks": 1}})
            self.tool("agy", "1.6.4", output)
            report = self.integration()
            self.assertEqual(report["versions"]["agy"], "1.6.4")
            for key in ("plugin_source", "plugin_installed"):
                self.assertEqual(report["checks"][key]["status"], "passed" if key == passing else "failed")

    def test_integration_bad_validator(self):
        self.tool("agy", "1.6.4", SECRET, 21)
        report = self.integration()
        for key in ("plugin_source", "plugin_installed"):
            self.assertEqual(report["checks"][key]["exit_code"], 21)
        self.tool("agy", "1.6.4", SECRET)
        report = self.integration()
        self.assertEqual(report["checks"]["plugin_source"]["status"], "failed")


class Workflow(unittest.TestCase):
    def test_portable_build_gate_runs_without_installation(self):
        for name in (
            "test_recomputed_checksums_do_not_authorize_mismatched_component_versions",
            "test_gate_patch_is_required_and_independently_pinned",
            "test_exact_manifest_and_pinned_source",
            "test_unexpected_payload_or_scripts_rejected",
            "test_compatibility_pins_survive_document_replacement",
        ):
            self.assertIn("PackCLI." + name, self.workflow)
        self.assertIn("maintenance/test_pack_cli.py", self.workflow)
        self.assertIn("tools/test_public_source.py", self.workflow)
        self.assertNotIn("maintenance/cli.py install", self.workflow)

    def setUp(self):
        path = ROOT / ".github/workflows/ci.yml"
        self.assertTrue(path.is_file(), "Missing GitHub Actions workflow")
        self.workflow = path.read_text("utf8")
        self.offline = self.workflow

    def test_automatic_runs_are_hosted_only(self):
        self.assertIn("pull_request:", self.offline)
        self.assertIn("push:", self.offline)
        self.assertIn("github.event.repository.private == false", self.offline)
        self.assertIn("vars.BRIDGE_CI_ENABLED == 'true'", self.offline)
        self.assertIn("runs-on: windows-", self.offline)
        self.assertNotIn("self-hosted", self.offline)
        self.assertIn("scripts/verify_ci.py offline", self.offline)
        self.assertNotIn("scripts/verify_ci.py integration", self.offline)
        self.assertIn("tools/public_source.py check", self.offline)
        self.assertIn("tools/test_public_source.py", self.offline)
        self.assertIn("tools/scan_source.py", self.offline)
        self.assertIn("git ls-files", self.offline)
        self.assertIn("Get-FileHash", self.offline)
        self.assertNotIn("integration:", self.offline)

    def test_pip_arguments_cannot_be_parsed_as_yaml_keys(self):
        self.assertIn("ruff==0.16.9", self.offline)
        for line in self.offline.splitlines():
            if line.lstrip().startswith("run: python"):
                self.assertNotIn(": ", line.split("run: ", 1)[1])

    def test_permissions_and_artifacts(self):
        self.assertIn("contents: read", self.workflow)
        for forbidden in (
            "pull_request_target",
            "secrets.",
            "contents: write",
            "continue-on-error",
            "worker-start",
        ):
            self.assertNotIn(forbidden, self.workflow)
        for line in self.workflow.splitlines():
            if "uses:" in line:
                self.assertRegex(line, r"uses: actions/[a-z-]+@[a-f0-9]{40}( |$)")
        self.assertIn("persist-credentials: false", self.offline)
        self.assertIn("actions/upload-artifact@", self.offline)
        self.assertIn("if: always()", self.offline)
        self.assertIn("if-no-files-found: error", self.offline)
        self.assertIn("exit $code", self.offline)
        paths = [line.strip() for line in self.offline.splitlines() if line.strip().startswith("path:")]
        self.assertEqual(paths, ["path: ${{ runner.temp }}/bridge-offline.json"])
