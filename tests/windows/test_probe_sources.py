"""Exercise the optional preflight check through a disposable stdio peer."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from probe import check

# Python runs the file named app-server in the disposable working directory.
PEER = """
import json
import sys
from pathlib import Path

for line in sys.stdin:
    req = json.loads(line)
    if req["method"] == "initialized":
        continue
    if req["method"] == "skills/list":
        Path("refresh.json").write_text(json.dumps(req["params"]["forceReload"]), "utf8")
    result = {
        "initialize": {},
        "config/read": json.loads(Path("config.json").read_bytes()),
        "skills/list": json.loads(Path("result.json").read_bytes()),
    }[req["method"]]
    print(json.dumps({"id": req["id"], "result": result}), flush=True)
"""


class ProbeSources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bridge-probe-")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name).resolve()
        (self.cwd / "app-server").write_text(PEER, "utf8")
        self.config_result = {"config": {"approvals_reviewer": None}}
        self.entry = {
            "cwd": str(self.cwd),
            "skills": [{"enabled": True, "path": "private-source"}],
            "errors": [],
        }

    def probe(self, data, **options):
        (self.cwd / "config.json").write_text(json.dumps(self.config_result), "utf8")
        (self.cwd / "result.json").write_text(json.dumps(data), "utf8")
        return check("fixture", sys.executable, self.cwd, os.environ.copy(), **options)

    def test_reviewer_change_is_visible_in_protected_settings(self):
        data = {"data": [self.entry]}
        self.config_result["config"]["approvals_reviewer"] = "user"
        _, before = self.probe(data)
        self.config_result["config"]["approvals_reviewer"] = "guardian_subagent"
        _, after = self.probe(data)
        self.assertNotEqual(before, after)
        self.assertEqual(before["approvals_reviewer"], "user")
        self.assertEqual(after["approvals_reviewer"], "guardian_subagent")
        self.assertNotIn("approval_reviewer", before)

    def test_missing_reviewer_stops_before_skill_discovery(self):
        cases = {"missing": {}, "singular_only": {"approval_reviewer": "private-value"}, "null_config": None}
        for case, config in cases.items():
            with self.subTest(case=case):
                self.config_result = {"config": config}
                with self.assertRaisesRegex(ValueError, r"^Missing config/read field: approvals_reviewer$"):
                    self.probe({"data": [self.entry]})
                self.assertFalse((self.cwd / "refresh.json").exists())

    def test_missing_config_object_reports_unavailable_reviewer(self):
        for result in ({"unexpected": "private-value"}, None):
            with self.subTest(result_type=type(result).__name__):
                self.config_result = result
                with self.assertRaisesRegex(ValueError, r"^Missing config/read field: approvals_reviewer$"):
                    self.probe({"data": [self.entry]})
                self.assertFalse((self.cwd / "refresh.json").exists())

    def test_explicit_null_reviewer_is_preserved(self):
        _, protected = self.probe({"data": [self.entry]})
        self.assertIsNone(protected["approvals_reviewer"])

    def test_default_summary_is_unchanged(self):
        summary, protected = self.probe({"data": [self.entry]})
        self.assertEqual(summary["skills"], 1)
        self.assertNotIn("private-source", json.dumps([summary, protected]))

    def test_refresh_only_when_checking_sources(self):
        self.probe({"data": [self.entry]})
        request = self.cwd / "refresh.json"
        self.assertIs(json.loads(request.read_bytes()), False)
        self.probe({"data": [self.entry]}, verify_skills=lambda result: None)
        self.assertIs(json.loads(request.read_bytes()), True)

    def test_full_response_before_summary(self):
        data = {"data": [self.entry, {"cwd": "unexpected"}]}
        seen = []

        def verify(result):
            seen.append(result)
            return "source"

        with self.assertRaisesRegex(ValueError, "^Skill source check failed$"):
            self.probe(data, verify_skills=verify)
        self.assertEqual(seen, [data])

    def test_accepted_result_keeps_private_paths_out_of_summary(self):
        data = {"data": [self.entry]}
        seen = []
        summary, protected = self.probe(data, verify_skills=seen.append)
        self.assertEqual(seen, [data])
        self.assertEqual(summary["skills"], 1)
        self.assertNotIn("private-source", json.dumps([summary, protected]))
