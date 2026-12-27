"""Run unittest in a child process and return counts without logs or fixture contents."""

import argparse
import contextlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Counts(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = 0
        self.package_passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1
        if type(test).__module__ == "test_package":
            self.package_passed += 1


def measure(suite):
    result = Counts()
    suite.run(result)
    return {
        "run": result.testsRun,
        "passed": result.passed,
        "package_passed": result.package_passed,
        "skipped": len(result.skipped),
        "failures": len(result.failures) + len(result.unexpectedSuccesses),
        "errors": len(result.errors),
        "expected_failures": len(result.expectedFailures),
    }


def complete(counts):
    return (
        counts["run"] > 0
        and counts["passed"] == counts["run"]
        and not any(counts[key] for key in ("skipped", "failures", "errors", "expected_failures"))
    )


def windows():
    if not (ROOT / "tests/windows/test_package.py").is_file():
        return {"tests": measure(unittest.TestSuite()), "reason": "missing_package_tests"}
    if not __debug__ or sys.platform != "win32":
        return {"tests": measure(unittest.TestSuite()), "reason": "unsupported_runtime"}
    from verify_windows import verify

    def collect(suite, versions):
        return {"tests": measure(suite), "versions": versions}

    with tempfile.TemporaryDirectory(prefix="bridge-ci-") as folder:
        report = verify(Path(folder).resolve(), run_tests=collect)
    if not report["tests"]["package_passed"]:
        report["reason"] = "no_package_passed"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["base", "windows"])
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        if args.suite == "windows":
            report = windows()
        else:
            report = {"tests": measure(unittest.defaultTestLoader.discover(str(ROOT / "tests")))}
    print(json.dumps(report))
    return 0 if complete(report["tests"]) and "reason" not in report else 1


if __name__ == "__main__":
    raise SystemExit(main())
