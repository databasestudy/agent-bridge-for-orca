"""Check Plan B against a second, independently keyed stream of synthetic events."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmarks"
CLI = ROOT / "check_preflight.py"


class EvidenceCLI(unittest.TestCase):
    mode = "--reconcile"

    def check(self, reason=None, *, raw=None):
        p = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", CLI, self.mode],
            input=json.dumps(self.data).encode() if raw is None else raw,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(p.stderr, b"")
        self.assertNotIn(b"private", p.stdout)
        result = json.loads(p.stdout)
        self.assertEqual(result.get("reason"), reason, result)
        self.assertEqual(p.returncode, int(reason is not None))
        self.assertEqual(result["budget"], "blocked" if reason else "consistent")
        self.assertEqual(result["activation"], "unverified")
        self.assertIs(result["dispatch_allowed"], False)
        self.assertEqual(result["model_requests_allowed"], 0)
        return result


class Reconciliation(EvidenceCLI):
    def setUp(self):
        self.data = json.loads((ROOT / "preflight.meter.example.json").read_bytes())
        self.record = self.data["record"] = json.loads((ROOT / "preflight.example.json").read_bytes())
        self.events = self.data["events"]
        self.lead, self.codex = self.record["antigravity"], self.record["codex"]

    def test_two_channels_must_match_request_id_even_with_identical_counts(self):
        self.events[0]["ref"] = self.events[1]["ref"] = 7
        self.check("metering")
        self.setUp()
        self.events.insert(0, self.events[0].copy())
        self.check("metering")
        self.setUp()
        self.events[3]["ref"] = self.events[4]["ref"] = 1
        self.check("metering")
        self.setUp()
        self.events[0]["session"] = 9
        self.check("identity")
        self.setUp()
        self.assertEqual(self.check()["observed"], {"antigravity": 1, "codex": 1})

    def test_pinned_account_and_actual_identity_must_agree_on_both_channels(self):
        for index, key, value in (
            (0, "account", 12),
            (1, "account", 12),
            (0, "account", True),
            (3, "model", "private"),
            (3, "effort", "high"),
            (3, "kind", "title"),
        ):
            with self.subTest(index=index, key=key):
                self.setUp()
                self.events[index][key] = value
                self.check("identity")
        self.setUp()
        self.data["accounts"]["antigravity"] = self.events[0]["account"] = self.events[1]["account"] = True
        self.check("identity")

    def test_bill_must_be_identified_included_and_exactly_zero(self):
        for key, value in (
            ("charge", "credits"),
            ("charge", None),
            ("charge", "api"),
            ("fee_micros", 1),
            ("fee_micros", -1),
            ("fee_micros", False),
            ("fee_micros", 0.0),
            ("paid_credits", None),
            ("paid_credits", 1),
            ("paid_credits", "0"),
            ("reloaded", True),
            ("reloaded", 0),
        ):
            with self.subTest(key=key, value=value):
                self.setUp()
                self.events[1][key] = value
                self.check("billing")
        for receipt in (301, True, None):
            self.setUp()
            self.events[4]["receipt"] = receipt
            self.check("metering")

    def test_equal_totals_cannot_hide_per_attempt_token_or_status_mismatches(self):
        for key, value in (
            ("input_tokens", 121),
            ("cached_input_tokens", 11),
            ("output_tokens", 19),
            ("input_tokens", 120.0),
            ("output_tokens", None),
            ("status", "cancelled"),
        ):
            with self.subTest(key=key):
                self.setUp()
                self.events[1][key] = value
                self.check("metering")
        self.setUp()
        self.events[1]["input_tokens"], self.events[4]["input_tokens"] = 80, 120
        self.check("metering")
        self.setUp()
        self.events[4]["cached_input_tokens"] = False
        self.check("metering")

    def at_limits(self):
        for chat, account, start, extra in ((self.lead, 11, 11050, 3), (self.codex, 12, 13050, 1)):
            for offset in range(extra):
                ref = 10 * account + offset
                t = start + 100 * offset
                row = dict(
                    chat["attempts"][0],
                    ref=ref,
                    start_ms=t,
                    end_ms=t + 50,
                    kind=("discovery", "title", "background")[offset],
                )
                chat["attempts"].append(row)
                chat["metered_attempts"] += 1
                self.events.extend(
                    [
                        dict(
                            event="start",
                            at_ms=t + 1,
                            session=row["session"],
                            ref=ref,
                            account=account,
                            model=row["model"],
                            effort="medium",
                            kind=row["kind"],
                        ),
                        dict(
                            event="final",
                            at_ms=t + 70,
                            session=row["session"],
                            ref=ref,
                            account=account,
                            receipt=700 + ref,
                            charge="included",
                            fee_micros=0,
                            paid_credits=0,
                            reloaded=False,
                            status="succeeded",
                            input_tokens=row["input_tokens"],
                            cached_input_tokens=row["cached_input_tokens"],
                            output_tokens=row["output_tokens"],
                        ),
                    ]
                )
        self.events[2]["attempts"] = 4
        self.events[5]["attempts"] = 2
        self.events.sort(key=lambda event: event["at_ms"])

    def test_union_counts_meter_only_attempts_even_after_close_and_reopens_failure(self):
        self.at_limits()
        self.assertEqual(self.check()["observed"], {"antigravity": 4, "codex": 2})
        for session, side, count in ((1, "antigravity", 5), (2, "codex", 3)):
            with self.subTest(side=side):
                original = next(e for e in self.events if e["session"] == session and e["event"] == "start")
                self.events.append(dict(original, at_ms=13999, kind="background", ref=99))
                result = self.check("limit")
                self.assertEqual(result["observed"][side], count)
                self.assertIn("metering", result["issues"])
                self.events.pop()

    def test_duplicate_delivery_is_an_error_without_double_counting(self):
        self.events.insert(2, self.events[1].copy())
        self.assertEqual(self.check("metering")["observed"]["antigravity"], 1)
        self.setUp()
        self.events.pop(0)
        self.assertEqual(self.check("metering")["observed"]["antigravity"], 1)
        self.setUp()
        self.events[0]["ref"] = self.events[1]["ref"] = 7
        self.assertEqual(self.check("metering")["observed"]["antigravity"], 2)

    def test_meter_close_count_can_expose_hidden_attempts_without_fabricating_ids(self):
        self.events[2]["attempts"] = 5
        result = self.check("limit")
        self.assertEqual(result["observed"]["antigravity"], 1)
        self.assertIn("metering", result["issues"])
        for count in (None, True, -1, 0, 2, 1.0):
            self.events[2]["attempts"] = count
            self.check("metering")

    def test_request_end_is_not_a_paid_or_included_receipt(self):
        self.events.pop(4)
        result = self.check("settlement")
        self.assertEqual(result["in_flight"]["codex"], 0)
        self.assertEqual(result["unreconciled"]["codex"], 1)
        self.assertEqual(result["unreconciled"]["antigravity"], 0)
        self.codex["attempts"][0].update(status="pending", end_ms=None)
        result = self.check("settlement")
        self.assertEqual(result["in_flight"]["codex"], 1)
        self.assertEqual(result["observed"]["codex"], 1)
        self.setUp()
        self.events[4]["output_tokens"] = None
        self.assertEqual(self.check("metering")["unreconciled"]["codex"], 1)
        self.setUp()
        self.events[4]["paid_credits"] = None
        self.assertEqual(self.check("billing")["unreconciled"]["codex"], 1)
        self.setUp()
        self.assertEqual(self.check()["unreconciled"], {"antigravity": 0, "codex": 0})

    def test_cancellation_never_closes_a_request_or_erases_a_stop(self):
        self.events.insert(4, {"event": "cancel", "at_ms": 12490, "session": 2, "ref": 2})
        # A late success and an included invoice do not undo cancellation.
        result = self.check("settlement")
        self.assertEqual(result["unreconciled"]["codex"], 0)
        self.assertEqual(result["observed"]["codex"], 1)
        for status in ("cancelled", "failed"):
            self.codex["attempts"][0]["status"] = self.events[5]["status"] = status
            result = self.check("settlement")
            self.assertEqual(result["in_flight"]["codex"], 0)
            self.assertEqual(result["unreconciled"]["codex"], 0)
        self.events.pop(5)
        self.codex["attempts"][0].update(status="timeout", end_ms=12495)
        result = self.check("settlement")
        self.assertEqual(result["in_flight"]["codex"], 1)
        self.assertEqual(result["unreconciled"]["codex"], 1)
        self.events[4]["ref"] = 19
        result = self.check("metering")
        self.assertEqual(result["observed"]["codex"], 2)
        self.assertIn("settlement", result["issues"])

    def test_conflicting_or_shared_receipts_leave_affected_requests_unreconciled(self):
        self.events.insert(2, dict(self.events[1], charge="credits", paid_credits=1))
        result = self.check("billing")
        self.assertIn("metering", result["issues"])
        self.assertEqual(result["unreconciled"]["antigravity"], 1)
        self.setUp()
        self.events[4]["receipt"] = self.events[1]["receipt"]
        result = self.check("metering")
        self.assertEqual(result["unreconciled"], {"antigravity": 1, "codex": 1})
        self.setUp()
        self.events[4]["account"] = 11
        self.assertEqual(self.check("identity")["unreconciled"]["codex"], 1)

    def test_close_requires_an_independent_zero_pending_count_on_both_sides(self):
        for index in (2, 5):
            with self.subTest(index=index):
                self.setUp()
                self.events.pop(index)
                self.check("settlement")
                for pending in (1, None, -1, False, 0.0):
                    self.setUp()
                    self.events[index]["pending"] = pending
                    self.check("settlement")

    def test_receipt_and_close_cannot_precede_work_or_arrive_across_launches(self):
        for index, at_ms in (
            (0, 10499),
            (0, True),
            (1, 10599),
            (1, None),
            (1, 12001),
            (2, 10999),
            (2, 12001),
            (3, 12399),
            (4, 13501),
            (5, 15000),
        ):
            with self.subTest(index=index, at_ms=at_ms):
                self.setUp()
                self.events[index]["at_ms"] = at_ms
                self.check("time")
        self.setUp()
        self.events[2]["at_ms"] = self.codex["start_ms"]
        self.check()
        self.events[1], self.events[2] = self.events[2], self.events[1]
        self.events[2]["at_ms"] = self.events[1]["at_ms"]
        self.check("time")
        self.setUp()
        self.events[1]["at_ms"] = 10599
        self.assertEqual(self.check("time")["unreconciled"]["antigravity"], 1)

    def test_unlaunched_second_chat_is_not_a_zero_cost_success(self):
        self.record["codex"] = None
        del self.events[3:]
        self.record["elapsed_ms"] = 12000
        result = self.check("incomplete")
        self.assertIsNone(result["observed"]["codex"])
        self.assertIsNone(result["in_flight"]["codex"])
        self.assertIsNone(result["unreconciled"]["codex"])
        self.assertEqual(result["unreconciled"]["antigravity"], 0)
        self.lead["settled_ms"] = None
        self.events.pop()
        self.events.pop()
        self.lead["attempts"][0].update(status="pending", end_ms=None, charge=None)
        self.record["elapsed_ms"] = 129999
        result = self.check("settlement")
        self.assertEqual(result["in_flight"]["antigravity"], 1)
        self.assertNotIn("time", result["issues"])
        for elapsed in (130000, 900000):
            self.record["elapsed_ms"] = elapsed
            result = self.check("time")
            self.assertEqual(result["in_flight"]["antigravity"], 1)
            self.assertIn("settlement", result["issues"])
        self.setUp()
        self.record["elapsed_ms"] = 900000
        self.check("time")

    def test_open_second_chat_and_stale_aggregate_are_not_early_timeouts(self):
        self.codex["settled_ms"] = None
        self.codex["attempts"][0].update(status="pending", end_ms=None, charge=None)
        del self.events[4:]
        self.record["elapsed_ms"] = 131999
        result = self.check("settlement")
        self.assertNotIn("time", result["issues"])
        self.record["elapsed_ms"] = 132000
        self.assertEqual(self.check("time")["in_flight"]["codex"], 1)
        self.setUp()
        self.lead["settled_ms"] = None
        self.check("time")
        self.setUp()
        self.events[0]["at_ms"] = self.events[1]["at_ms"]
        self.events[0], self.events[1] = self.events[1], self.events[0]
        self.check("time")

    def test_synthetic_meter_must_not_be_attached_to_a_recorded_host(self):
        self.record["source"] = "recorded"
        self.check("evidence")
        self.data["source"] = "recorded"
        result = self.check()
        self.assertEqual(result["source"], "recorded")
        self.assertEqual(result["reconciliation"], "matched")
        self.events[0]["model"] = "private"
        self.assertEqual(self.check("identity")["reconciliation"], "blocked")

    def test_hidden_overruns_and_provider_pending_remain_visible_during_failure(self):
        self.lead["attempts"][0]["status"] = self.events[1]["status"] = "failed"
        self.codex["metered_attempts"] = 3
        self.events[5]["pending"] = 2
        result = self.check("limit")
        self.assertEqual(result["meter_pending"], {"antigravity": 0, "codex": 2})
        self.assertIn("settlement", result["issues"])
        self.assertIn("metering", result["issues"])
        self.assertEqual(result["in_flight"]["codex"], 0)
        self.events.pop()
        self.assertIsNone(self.check("limit")["meter_pending"]["codex"])

    def test_reused_host_identity_cannot_leave_an_apparently_balanced_report(self):
        self.lead["attempts"].append(self.lead["attempts"][0].copy())
        self.assertEqual(self.check("metering")["unreconciled"]["antigravity"], 1)
        self.setUp()
        self.codex["attempts"][0]["ref"] = self.events[3]["ref"] = self.events[4]["ref"] = 1
        result = self.check("metering")
        self.assertEqual(result["unreconciled"], {"antigravity": 1, "codex": 1})
        self.setUp()
        self.events[4]["at_ms"] = False
        self.assertEqual(self.check("time")["unreconciled"]["codex"], 1)

    def test_invalid_meter_envelope_never_echoes_content(self):
        raw = json.dumps(self.data)
        for bad in (
            raw.replace('"event": "start"', '"event": "private", "event": "start"').encode(),
            raw.replace('"fee_micros": 0', '"fee_micros": NaN').encode(),
            raw.encode("utf-16"),
            b" " * 65537,
            b"[" * 2000,
        ):
            self.check("evidence", raw=bad)
        for bad in (None, {}, [None], [{"event": "private"}], [dict(self.events[0], extra="private")]):
            self.data["events"] = bad
            self.check("evidence")

    def test_first_failure_does_not_mask_a_second_billing_risk(self):
        self.lead["attempts"][0]["status"] = self.events[1]["status"] = "failed"
        self.codex["billing"] = "api"
        self.assertIn("settlement", self.check("billing")["issues"])
        self.codex["billing"] = "subscription_only"
        self.codex["attempts"][0]["charge"] = "credits"
        self.assertIn("settlement", self.check("billing")["issues"])
        self.setUp()
        self.events[3]["kind"] = self.codex["attempts"][0]["kind"] = "retry"
        self.check("attempt")

    def test_unsettled_attempt_cannot_hide_a_retry_or_changed_route(self):
        self.record["codex"] = None
        del self.events[1:]
        self.lead["settled_ms"] = None
        row = self.lead["attempts"][0]
        row.update(status="pending", end_ms=None, charge=None, kind="retry")
        self.events[0]["kind"] = "retry"
        self.assertIn("settlement", self.check("attempt")["issues"])
        row["kind"] = self.events[0]["kind"] = "prompt"
        row["model"] = self.events[0]["model"] = "private"
        self.assertIn("settlement", self.check("attempt")["issues"])


class NativeHooks(EvidenceCLI):
    mode = "--hooks"

    def setUp(self):
        self.pin = dict(session_id="private", thread_id="th", turn_id="turn", model="test-model")
        self.pre = dict(
            self.pin,
            hook_event_name="PreModelRequest",
            kind="sampling",
            request_id="private-r",
            attempt_number=1,
        )
        self.post = dict(
            self.pre,
            hook_event_name="PostModelRequest",
            status="completed",
            response_id="private-reply",
            error=None,
            token_usage=dict(input_tokens=80, cached_input_tokens=15, output_tokens=20),
        )
        self.events = [self.pre, self.post]
        self.data = dict(side="codex", pin=self.pin, events=self.events)

    def test_codex_retries_share_request_id_but_count_separately(self):
        self.events.insert(
            1, dict(self.post, status="failed", token_usage=None, response_id=None, error="private")
        )
        self.events.insert(2, dict(self.pre, attempt_number=2))
        self.post["attempt_number"] = 2
        result = self.check("attempt")
        self.assertEqual(result["observed"], 2)
        self.assertEqual(result["in_flight"], 0)
        self.assertIsNone(result["usage"])
        self.assertIn("settlement", result["issues"])
        self.assertIn("metering", result["issues"])
        self.events.append(dict(self.pre, request_id="another", kind="background_compaction"))
        result = self.check("limit")
        self.assertEqual(result["observed"], 3)
        self.assertEqual(result["in_flight"], 1)
        self.setUp()
        result = self.check("unverified")
        self.assertEqual(
            result["usage"], {"input_tokens": 80, "cached_input_tokens": 15, "output_tokens": 20}
        )
        self.assertEqual(result["observed"], 1)
        self.assertEqual(result["in_flight"], 0)
        self.assertEqual(result["issues"], [])

    def test_codex_bindings_pairing_and_status_are_not_inferred(self):
        for key in ("session_id", "thread_id", "turn_id", "model"):
            self.setUp()
            self.post[key] = "other"
            result = self.check("identity")
            self.assertIsNone(result["usage"])
            self.assertEqual(result["in_flight"], 1)
        self.setUp()
        self.post["kind"] = "foreground_compaction"
        self.check("identity")
        self.setUp()
        self.events.reverse()
        self.check("metering")
        self.setUp()
        self.events.append(self.post.copy())
        self.assertIsNone(self.check("metering")["usage"])
        self.setUp()
        self.events.insert(1, dict(self.pre, request_id="other"))
        self.assertEqual(self.check("metering")["in_flight"], 1)
        self.setUp()
        self.post.update(status="cancelled", token_usage=None, response_id=None)
        result = self.check("metering")
        self.assertEqual(result["in_flight"], 0)
        self.assertIn("settlement", result["issues"])
        self.setUp()
        self.post.update(status="unknown")
        self.assertEqual(self.check("settlement")["in_flight"], 1)
        self.setUp()
        self.post.update(response_id=None)
        self.check("metering")
        self.setUp()
        self.events.extend([dict(self.pre, request_id="other"), dict(self.post, request_id="other")])
        self.check("metering")
        self.setUp()
        self.events[0]["attempt_number"] = True
        self.check("evidence")

    def agy(self, n=1):
        self.pin = dict(conversationId="private", modelName="lead")
        self.events = []
        for i in range(n):
            pre = dict(
                self.pin,
                hookEventName="PreInvocation",
                invocationNum=i,
                initialNumSteps=7 + i,
                lastUserInput="private",
                rootConversationId="private",
            )
            self.events.extend([pre, dict(pre, hookEventName="PostInvocation")])
        self.data = dict(side="antigravity", pin=self.pin, events=self.events)

    def test_antigravity_counts_invocations_but_cannot_infer_usage_or_subrequests(self):
        self.agy(4)
        result = self.check("metering")
        self.assertEqual(result["observed"], 4)
        self.assertEqual(result["in_flight"], 0)
        self.assertIsNone(result["usage"])
        self.agy(5)
        self.events.pop()
        result = self.check("limit")
        self.assertEqual(result["observed"], 5)
        self.assertEqual(result["in_flight"], 1)
        self.assertIn("settlement", result["issues"])

    def test_antigravity_requires_contiguous_numbers_and_matching_pairs(self):
        for key in ("conversationId", "rootConversationId", "modelName", "initialNumSteps"):
            self.agy()
            self.events[1][key] = "wrong" if key != "initialNumSteps" else 9
            result = self.check("identity")
            self.assertEqual(result["in_flight"], 1)
        self.agy(2)
        self.events[2]["invocationNum"] = self.events[3]["invocationNum"] = 3
        result = self.check("attempt")
        self.assertEqual(result["observed"], 2)
        self.agy()
        self.events[0]["invocationNum"] = False
        self.check("evidence")
        self.agy()
        self.events.append(self.events[0].copy())
        result = self.check("attempt")
        self.assertEqual(result["in_flight"], 1)

    def test_multiple_compactions_require_unique_responses_and_preserve_cached_input(self):
        self.events.extend(
            [
                dict(self.pre, kind="background_compaction", request_id="private-next"),
                dict(
                    self.post,
                    kind="background_compaction",
                    request_id="private-next",
                    response_id="private-next-response",
                ),
            ]
        )
        report = self.check("unverified")
        self.assertEqual(report["observed"], 2)
        self.assertEqual(
            report["usage"], {"input_tokens": 160, "cached_input_tokens": 30, "output_tokens": 40}
        )
        self.events[-1]["token_usage"] = dict(input_tokens=20, cached_input_tokens=21, output_tokens=20)
        self.assertIsNone(self.check("metering")["usage"])
        self.events.pop()
        self.assertIsNone(self.check("settlement")["usage"])
        self.setUp()
        self.post["error"] = "private"
        self.check("settlement")
        self.setUp()
        self.pre["agent_type"] = "worker"
        self.check("identity")
        self.setUp()
        self.pre["thread_id"] = self.post["thread_id"] = "private-other"
        self.check("identity")

    def test_native_invalid_evidence_is_bounded_and_does_not_echo(self):
        for bad in (
            None,
            [],
            "private",
            [None],
            [{}],
            [dict(self.pre, request_id="")],
            [dict(self.pre, hook_event_name="private")],
        ):
            self.data["events"] = bad
            self.check("evidence")
        self.setUp()
        self.pin["thread_id"] = None
        self.check("evidence")
        self.setUp()
        self.check("evidence", raw=b'{"pin":{"private":"data","private":"data"}}')
        self.agy()
        self.events[1]["initialNumSteps"] = -1
        self.check("evidence")
