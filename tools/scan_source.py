"""Run the pinned Gitleaks binary against a disposable public export, never the development tree."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_source as source  # noqa: E402

WINDOWS_X64 = "17157e2ee8b76fc8b1d8bee607a250e34b8a8023c8bc81822d4b5ee4d78fcb7c"
TEST = "tests/test_distribution.py"
FROZEN_TEST = source.FROZEN + TEST + ".txt"
SENTINEL = b'        secret = "' + b'private_sentinel_413"'


def classify(files, findings):
    """Check the exact contents of each reported line. Never skip an entire file."""
    accepted = set()
    for finding in findings:
        name = Path(finding["File"]).as_posix()
        line = finding["StartLine"]
        if (
            finding["RuleID"] == "generic-api-key"
            and name in (TEST, FROZEN_TEST)
            and name not in accepted
            and line == finding["EndLine"]
            and line > 0
            and files[name].splitlines()[line - 1] == SENTINEL
        ):
            accepted.add(name)
    return len(accepted), len(findings) - len(accepted)


def run(exe, directory, report):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GITLEAKS")}
    result = subprocess.run(
        [
            exe,
            "dir",
            ".",
            "--no-banner",
            "--redact=100",
            "--report-format",
            "json",
            "--report-path",
            report,
            "--max-archive-depth=2",
            "--exit-code=23",
        ],
        cwd=directory,
        env=env,
        capture_output=True,
        timeout=90,
    )
    source.require(result.returncode in (0, 23), "scanner")
    findings = json.loads(report.read_bytes())
    source.require(isinstance(findings, list) and bool(findings) == (result.returncode == 23), "report")
    return findings


def scan(exe):
    exe = source.core.safe(exe.absolute())
    source.require(source.pin(exe.read_bytes()) == WINDOWS_X64, "scanner-pin")
    files, details = source.collect()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        tree = folder / "source"
        source.export(tree, files)
        findings = run(exe, tree, folder / "report.json")
        source.verify(tree, files)
        known, unknown = classify(files, findings)
        # Verify a different value in the very same test cannot inherit the exception.
        probe = folder / "probe"
        marker = probe / TEST
        marker.parent.mkdir(parents=True)
        data = SENTINEL + b"\n" + SENTINEL.replace(b"413", b"414") + b"\n"
        marker.write_bytes(data)
        control = run(exe, probe, folder / "control.json")
        source.require(classify({TEST: data}, control) == (1, 1), "control")
        source.require(known >= 1, "coverage")
    return {
        "source_sha256": details["source_sha256"],
        "findings": len(findings),
        "fixtures": known,
        "unresolved": unknown,
        "control": "passed",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gitleaks", type=Path)
    try:
        report = scan(parser.parse_args().gitleaks)
    except (
        source.core.Blocked,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "reason": str(error) if isinstance(error, source.core.Blocked) else "scanner",
                }
            )
        )
        return 1
    print(json.dumps(report))
    return int(report["unresolved"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
