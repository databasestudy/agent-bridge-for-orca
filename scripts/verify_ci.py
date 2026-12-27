"""Emit a compact, path-free JSON report for one explicitly selected CI profile."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ci_suite import ROOT, complete

OFFLINE = ("lint", "format", "base", "package")
INTEGRATION = ("plugin_source", "plugin_installed", "windows")
PYTHON = [sys.executable, "-B", "-X", "utf8"]
PUBLIC_LIST = "tools/public-files.txt"
PUBLIC_PIN = "bc8adad72cbdcf08c869b33f5956b2c0964da8930c4f95ba6d9346b1177c1de8"


def source_digest():
    # Include uncommitted inputs without scanning runtime state or requiring .git.
    from doctor import safe

    paths = {
        ROOT / name
        for name in (
            "bridge.py",
            "hooks.json",
            "ruff.toml",
            ".antigravity-plugin/plugin.json",
            "README.md",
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
            "docs/quickstart.md",
            "docs/quickstart.en.md",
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
    }
    try:
        for pattern in (
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            "assets/*.svg",
            "examples/*.toml",
            "hooks/*.py",
            "runtime/*.py",
            "runtime/*.cs",
            "runtime/*.toml",
            "scripts/*.py",
            "skills/**/*.md",
            "skills/**/*.py",
            "tests/**/*.py",
            "tests/**/*.cs",
        ):
            paths.update(ROOT.glob(pattern))
        # A full distribution has an independent, reviewed list. A core-only
        # checkout must not silently stand in for a broken full distribution.
        if any(os.path.lexists(ROOT / name) for name in ("maintenance", "compat", "tools")):
            manifest = safe(ROOT / PUBLIC_LIST).read_bytes()
            if hashlib.sha256(manifest).hexdigest() != PUBLIC_PIN:
                return None
            paths = {ROOT / name for name in manifest.decode("ascii").splitlines()}
        digest = hashlib.sha256()
        for path in sorted(paths, key=lambda p: p.relative_to(ROOT).as_posix()):
            digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(safe(path).read_bytes()).digest())
        return digest.hexdigest()
    except (OSError, ValueError):
        return None


def not_run(reason):
    return {"status": "not_run", "exit_code": None, "reason": reason}


def outcome(code, **data):
    return {"status": "passed" if code == 0 else "failed", "exit_code": code, **data}


def check(action, *args):
    try:
        return action(*args)
    except subprocess.CalledProcessError as exc:
        return outcome(exc.returncode, reason="command_failed")
    except subprocess.TimeoutExpired:
        return outcome(None, reason="timeout")
    except OSError:
        return outcome(None, reason="io_error")
    except (ValueError, KeyError, TypeError):
        return outcome(1, reason="invalid_evidence")


def command(*args, env=None, timeout=30, strict=True):
    return subprocess.run(
        args, cwd=ROOT, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, check=strict
    )


def suite(name, versions=None):
    result = command(*PYTHON, ROOT / "scripts/ci_suite.py", name, timeout=300, strict=False)
    try:
        evidence = json.loads(result.stdout)
        tests = evidence["tests"]
    except (ValueError, KeyError, TypeError):
        return outcome(result.returncode or 1, reason="missing_test_counts")
    if "reason" in evidence:
        return outcome(result.returncode or 1, tests=tests, reason=evidence["reason"])
    if name == "windows":
        for key in ("orca", "codex"):
            versions[key] = evidence["versions"][key]
        if not tests["package_passed"]:
            return outcome(1, tests=tests, reason="no_package_passed")
    return outcome(result.returncode or int(not complete(tests)), tests=tests)


def isolated(home):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PROGRAMFILES",
            "PATH",
            "PATHEXT",
            "PROCESSOR_ARCHITECTURE",
            "SYSTEMDRIVE",
            "OS",
            "NUMBER_OF_PROCESSORS",
        }
    }
    env.update({k: str(home) for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")})
    return env


def package():
    with tempfile.TemporaryDirectory(prefix="bridge-package-") as tmp:
        home = Path(tmp).resolve()
        env = isolated(home)
        config = home / ".codex/config.toml"
        config.parent.mkdir()
        config.write_bytes(b"# preserve\n")
        args = ("--home", home, "--apply")
        command(*PYTHON, "bridge.py", "install", *args, env=env)
        files = [
            home / ".gemini/config/plugins/orca-agent-bridge/hooks.json",
            home / ".codex/skills/orca-worker/SKILL.md",
            home / ".codex/skills/orca-review/SKILL.md",
            home / ".orca-agent-bridge/installed.json",
        ]
        if not all(path.is_file() for path in files):
            return outcome(1, reason="incomplete_install")
        command(*PYTHON, "bridge.py", "rollback", *args, env=env)
        if any(path.exists() for path in files) or config.read_bytes() != b"# preserve\n":
            return outcome(1, reason="incomplete_rollback")
    return outcome(0)


def version(exe, env=None):
    text = command(exe, "--version", env=env, timeout=10).stdout.decode("utf8")
    match = re.fullmatch(r"(?:ruff |agy |v)?(\d+\.\d+\.\d+)\s*", text)
    if not match:
        raise ValueError("Unexpected version")
    return match[1]


def ruff_check(exe, versions, *args):
    if not exe:
        return not_run("missing_ruff")
    if "ruff" not in versions:
        versions["ruff"] = version(exe)
    return outcome(command(exe, *args, "--no-cache", ".").returncode)


def plugin(exe, versions, installed):
    if not exe:
        return not_run("missing_agy")
    with tempfile.TemporaryDirectory(prefix="bridge-plugin-") as tmp:
        home = Path(tmp).resolve()
        env = isolated(home)
        if "agy" not in versions:
            versions["agy"] = version(exe, env)
        target = ROOT
        if installed:
            command(*PYTHON, "bridge.py", "install", "--plugin", "--home", home, "--apply", env=env)
            target = home / ".gemini/config/plugins/orca-agent-bridge"
        result = command(exe, "plugin", "validate", target, "--strict", "--json", env=env)
        data = json.loads(result.stdout)
        skills = 1 if installed else 3
        if (
            data["name"] != "orca-agent-bridge"
            or data["components"]["skills"] != skills
            or data["components"]["hooks"] != 1
        ):
            return outcome(1, reason="unexpected_layout")
    return outcome(0, skills=skills, hooks=1)


def windows(versions):
    import doctor
    from build import COMPILER

    missing = []
    doctor.host("runtime", lambda key, status, *_: missing.append(key) if status == "BLOCKED" else None)
    if sys.platform != "win32":
        missing = ["windows"]
    if missing:
        return dict(not_run("missing_dependencies"), missing=missing)
    with tempfile.TemporaryDirectory(prefix="bridge-version-") as tmp:
        env = isolated(Path(tmp).resolve())
        versions["node"] = version(Path(os.environ["ProgramFiles"]) / "nodejs/node.exe", env)
        banner = command(Path(os.environ["WINDIR"]) / COMPILER, "/help", env=env).stdout
        match = re.search(rb"\b\d+\.\d+\.\d+\.\d+\b", banner)
        if not match:
            raise ValueError("Missing compiler version")
        versions["compiler"] = match[0].decode("ascii")
    return suite("windows", versions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["offline", "integration"])
    args = parser.parse_args()
    versions = {"python": platform.python_version()}
    checks = {name: not_run("not_selected") for name in OFFLINE + INTEGRATION}
    checks["live"] = not_run("requires_authorization")
    report = {
        "schema": 1,
        "profile": args.profile,
        "source_sha256": source_digest(),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "versions": versions,
        "checks": checks,
    }
    if report["source_sha256"] is None:
        report.update(exit_code=1, reason="source_unavailable")
        for name in OFFLINE if args.profile == "offline" else INTEGRATION:
            checks[name] = not_run("source_unavailable")
        print(json.dumps(report, indent=2))
        return 1
    if args.profile == "offline":
        required = OFFLINE
        ruff = shutil.which("ruff")
        checks["lint"] = check(ruff_check, ruff, versions, "check")
        checks["format"] = check(ruff_check, ruff, versions, "format", "--check")
        checks["base"] = check(suite, "base")
        checks["package"] = check(package)
    else:
        required = INTEGRATION
        agy = shutil.which("agy")
        checks["plugin_source"] = check(plugin, agy, versions, False)
        checks["plugin_installed"] = check(plugin, agy, versions, True)
        checks["windows"] = check(windows, versions)
    report["exit_code"] = int(any(checks[key]["status"] != "passed" for key in required))
    if report["source_sha256"] != source_digest():
        report.update(exit_code=1, reason="source_changed")
    print(json.dumps(report, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
