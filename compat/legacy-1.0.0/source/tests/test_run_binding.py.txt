"""Synthetic local CLI responses. No running Orca or account required."""

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "benchmarks/check_run_binding.py"


class RunBinding(unittest.TestCase):
    def check(self, evidence, reason=None, *args):
        data = evidence if isinstance(evidence, bytes) else json.dumps(evidence).encode()
        result = subprocess.run(
            [sys.executable, "-I", "-B", CLI, *args], input=data, capture_output=True, timeout=5
        )
        self.assertEqual(result.returncode, int(reason is not None), result.stderr)
        self.assertEqual(result.stderr, b"")
        expected = dict(
            schema=1,
            binding="blocked" if reason else "consistent",
            activation="unverified",
            dispatch_allowed=False,
            model_requests_allowed=0,
        )
        if reason:
            expected["reason"] = reason
        report = json.loads(result.stdout)
        self.assertEqual(report, expected)
        self.assertIs(report["dispatch_allowed"], False)
        self.assertIs(type(report["model_requests_allowed"]), int)

    def setUp(self):
        session = "324eca16-6261-43c0-9b9f-86ff656c0012"
        self.pin = {
            "runtimeId": "test-runtime",
            "worktreeId": "test-worktree",
            "orcaSessionId": "orca_session_id:" + session,
            "runId": "run_private",
        }
        self.run_row = dict(id="run_private", coordinator_handle=None, consumer_generation=1, legacy=0)
        self.place = dict(
            orcaSessionId=session,
            kind="chat",
            agent="antigravity",
            worktreeId="test-worktree",
            hostId="local",
        )
        self.status = dict(
            runtime=dict(runtimeId="test-runtime", state="ready", reachable=True),
            target=dict(kind="local"),
            app=dict(running=True),
            graph=dict(state="ready"),
            caller=dict(orcaSessionId="orca_session_id:" + session, live=True),
        )
        self.workspace = dict(
            id="test-worktree", hostId="local", environment={"id": "local"}, isArchived=False
        )
        self.agent = dict(orcaSessionId=session, kind="chat", places=[self.place], title="private-data")

        def reply(request, result):
            return dict(id=request, ok=True, result=result, _meta={"runtimeId": "test-runtime"})

        self.data = dict(
            expected=self.pin,
            created=reply("create", {"run": self.run_row.copy()}),
            current=reply("current", {"run": self.run_row}),
            show=reply("show", {"run": self.run_row.copy()}),
            status=reply("status", self.status),
            worktree=reply("tree", {"worktree": self.workspace}),
            agent=reply("agent", self.agent),
        )

    def test_matching_snapshot_never_authorizes(self):
        self.check(self.data)

    def test_all_run_views_match_independent_record(self):
        for source in ("created", "show", "current"):
            for field, value in (
                ("id", "run_previous"),
                ("coordinator_handle", "other"),
                ("consumer_generation", 2),
                ("consumer_generation", True),
                ("legacy", 1),
                ("legacy", False),
            ):
                with self.subTest(source=source, field=field, value=value):
                    changed = dict(self.run_row, **{field: value})
                    view = dict(self.data[source], result={"run": changed})
                    self.check(dict(self.data, **{source: view}), "run")
        self.run_row["id"] = self.pin["runId"] = "run_legacy_local"
        self.data["created"]["result"]["run"]["id"] = "run_legacy_local"
        self.data["show"]["result"]["run"]["id"] = "run_legacy_local"
        self.check(self.data, "run")

    def test_same_runtime_and_success_required_for_every_reply(self):
        for name in ("status", "worktree", "agent", "created", "current", "show"):
            for override in (
                {"ok": 1},
                {"ok": False},
                {"_meta": {"runtimeId": "daily"}},
                {"error": "failed"},
            ):
                with self.subTest(name=name, override=override):
                    self.check(dict(self.data, **{name: dict(self.data[name], **override)}), "runtime")

    def test_local_ready_runtime(self):
        for section, field, value in (
            ("runtime", "runtimeId", "other"),
            ("target", "kind", "remote"),
            ("runtime", "state", "starting"),
            ("runtime", "reachable", 1),
            ("graph", "state", "stopped"),
            ("app", "running", False),
        ):
            with self.subTest(section=section, field=field):
                self.change(self.status[section], field, value, "runtime")

    def change(self, obj, key, value, reason):
        before = obj[key]
        try:
            obj[key] = value
            self.check(self.data, reason)
        finally:
            obj[key] = before

    def test_single_live_antigravity_chat(self):
        caller = self.status["caller"]
        for obj, field, value in (
            (caller, "live", 1),
            (caller, "orcaSessionId", "other"),
            (self.agent, "orcaSessionId", "other"),
            (self.agent, "kind", "terminal"),
            (self.agent, "places", []),
            (self.agent, "places", [self.place, self.place]),
            (self.place, "orcaSessionId", "other"),
            (self.place, "kind", "terminal"),
            (self.place, "agent", "codex"),
        ):
            with self.subTest(field=field):
                self.change(obj, field, value, "coordinator")

    def test_workspace_must_be_local_and_match(self):
        for obj, field, value in (
            (self.workspace, "hostId", "remote"),
            (self.workspace, "environment", {"id": "remote"}),
            (self.workspace, "isArchived", True),
            (self.workspace, "id", "previous"),
            (self.place, "worktreeId", "other"),
            (self.place, "hostId", "remote"),
        ):
            with self.subTest(field=field):
                self.change(obj, field, value, "workspace")

    def test_independent_values_must_be_present_and_typed(self):
        for field, value in (
            ("orcaSessionId", None),
            ("orcaSessionId", "orca_session_id:"),
            ("orcaSessionId", "missing-prefix"),
            ("worktreeId", " "),
            ("runtimeId", []),
            ("runId", ""),
        ):
            with self.subTest(field=field, value=value):
                self.change(self.pin, field, value, "evidence")

    def test_two_null_holders_without_creation_receipt_do_not_make_a_binding(self):
        del self.data["created"]
        self.check(self.data, "evidence")

    def test_repeated_reply_is_not_an_independent_read(self):
        self.check(dict(self.data, show=self.data["current"]), "evidence")
        self.check(dict(self.data, current=self.data["created"]), "evidence")
        self.change(self.data["created"], "id", "", "evidence")

    def test_inputs_are_unambiguous(self):
        raw = json.dumps(self.data).encode()
        for payload in (
            b'{"current":null,' + raw[1:],
            raw.replace(b'"legacy": 0', b'"legacy": 1, "legacy": 0'),
            raw.replace(b'"private-data"', b"NaN"),
            b"invalid-private-content",
            raw + raw,
            dict(self.data, dispatch_allowed=True),
            dict(self.data, agent=None),
            {},
        ):
            with self.subTest(kind=type(payload).__name__):
                self.check(payload, "evidence")

    def test_no_cli_overrides(self):
        self.check(self.data, "evidence", "--from", "private-holder")

    def test_native_chat_requires_a_new_run_receipt_instead_of_a_terminal(self):
        for field, value in (
            ("coordinator_handle", "terminal"),
            ("consumer_generation", 0),
            ("consumer_generation", 2),
        ):
            changed = copy.deepcopy(self.data)
            for view in ("created", "current", "show"):
                changed[view]["result"]["run"][field] = value
            with self.subTest(field=field, value=value):
                self.check(changed, "run")

    def test_empty_current_run_stops_before_show(self):
        self.check({"current": {"ok": True, "result": {"run": None}}}, "unbound")
