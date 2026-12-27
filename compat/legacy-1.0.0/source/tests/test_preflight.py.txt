"""Exercise the preflight accounting CLI on synthetic, de-identified evidence only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmarks"
CLI = ROOT / "check_preflight.py"


class Preflight(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "preflight.example.json").read_bytes())
        self.lead = self.data["antigravity"]
        self.codex = self.data["codex"]

    def check(self, reason=None, *, data=None, args=()):
        if data is None:
            data = json.dumps(self.data).encode()
        p = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", CLI, *args],
            input=data,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(p.stderr, b"")
        report = json.loads(p.stdout)
        self.assertEqual(report.get("reason"), reason)
        self.assertEqual(p.returncode, int(reason is not None))
        self.assertEqual(report["budget"], "blocked" if reason else "consistent")
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["activation"], "unverified")
        self.assertIs(report["dispatch_allowed"], False)
        self.assertEqual(report["model_requests_allowed"], 0)
        self.assertIs(type(report["model_requests_allowed"]), int)
        return report

    def test_two_subscriptions_without_dispatch_authority(self):
        result = self.check()
        self.assertEqual(result["source"], "synthetic")
        self.assertEqual(result["observed"], {"antigravity": 1, "codex": 1})

    def test_login_or_quota_does_not_prove_subscription_only(self):
        for billing in (None, "chatgpt", "quota", "api", "credits", "unknown"):
            with self.subTest(billing=billing):
                self.codex["billing"] = billing
                self.check("billing")
        self.codex["billing"] = "subscription_only"
        self.lead["attempts"][0]["charge"] = "credits"
        self.check("billing")

    def test_an_independent_meter_is_required(self):
        for count in (None, True, 0, 2):
            with self.subTest(count=count):
                self.lead["metered_attempts"] = count
                self.check("metering")

    def extra(self, side, kind, **values):
        previous = side["attempts"][-1]
        row = dict(
            previous,
            ref=previous["ref"] + 2,
            kind=kind,
            start_ms=previous["end_ms"],
            end_ms=previous["end_ms"] + 100,
        )
        row.update(values)
        side["attempts"].append(row)
        side["metered_attempts"] += 1

    def test_limits_include_discovery_title_tools_and_late_unsettled_rows(self):
        for kind in ("tool", "discovery", "title"):
            self.extra(self.lead, kind)
        self.extra(self.codex, "background")
        self.assertEqual(self.check()["observed"], {"antigravity": 4, "codex": 2})
        self.extra(self.lead, "background", status="pending", end_ms=None, charge=None)
        self.assertEqual(self.check("limit")["observed"]["antigravity"], 5)

    def test_unused_attempts_cannot_be_borrowed(self):
        for name, count in (("antigravity", 5), ("codex", 3)):
            with self.subTest(count=count):
                self.setUp()
                for _ in range(count - 1):
                    self.extra(self.data[name], "tool")
                self.check("limit")

    def test_extra_prompt_retry_or_duplicate_is_not_a_new_allowance(self):
        for change in ({"kind": "prompt"}, {"kind": "retry"}, {"kind": "tool", "ref": 1}):
            with self.subTest(change=change):
                self.setUp()
                self.extra(self.lead, **change)
                self.check("attempt")

    def test_one_new_chat_per_side_only_one_coordinator_run(self):
        for role, field, value in (
            ("antigravity", "run", None),
            ("antigravity", "run", True),
            ("codex", "run", 7),
            ("codex", "session", 1),
            ("codex", "session", False),
            ("antigravity", "prompts", 2),
            ("codex", "prompts", True),
            ("codex", "prompts", 0),
        ):
            with self.subTest(role=role, field=field, value=value):
                self.setUp()
                self.data[role][field] = value
                self.check("identity")

    def test_unbound_attempt_wrong_model_effort_and_missing_prompt(self):
        for field, value in (
            ("ref", 1),
            ("session", 1),
            ("model", "other"),
            ("effort", "low"),
            ("kind", "worker"),
            ("kind", "title"),
        ):
            with self.subTest(field=field):
                self.setUp()
                self.codex["attempts"][0][field] = value
                self.check("attempt")

    def test_deadlines_include_initialization_and_stop_at_equality(self):
        for elapsed in (899999, 900000, 900001):
            with self.subTest(elapsed=elapsed):
                self.data["elapsed_ms"] = elapsed
                self.check(None if elapsed < 900000 else "time")
        for duration in (119999, 120000, 120001):
            with self.subTest(duration=duration):
                self.codex["settled_ms"] = 12000 + duration
                self.data["elapsed_ms"] = 200000
                self.check(None if duration < 120000 else "time")

    def test_settlement_must_precede_next_launch_and_end_of_trial(self):
        for item, key, value in (
            (self.codex, "start_ms", 11999),
            (self.codex, "start_ms", 10),
            (self.lead, "settled_ms", None),
            (self.codex, "settled_ms", 14001),
            (self.data, "elapsed_ms", True),
            (self.lead, "start_ms", -10),
            (self.lead, "start_ms", False),
            (self.lead, "settled_ms", 10000),
        ):
            with self.subTest(key=key, value=value):
                old = item[key]
                item[key] = value
                self.check("time")
                item[key] = old

    def test_attempts_are_serial_and_within_their_chat(self):
        for override in (
            {"start_ms": 10599},
            {"start_ms": 9999},
            {"end_ms": 12001},
            {"end_ms": 10600},
            {"start_ms": True},
            {"end_ms": 10700.0},
        ):
            with self.subTest(change=override):
                self.setUp()
                self.extra(self.lead, "tool", **override)
                self.check("time")

    def test_unsettled_and_failed_attempts_count_and_stop(self):
        for status in ("pending", "timeout", "failed", "cancelled", "unknown"):
            with self.subTest(status=status):
                self.setUp()
                self.extra(self.codex, "tool", status=status, end_ms=None)
                self.assertEqual(self.check("settlement")["observed"]["codex"], 2)
        self.setUp()
        self.lead["attempts"][0]["status"] = "failed"
        self.check("settlement")

    def test_missing_usage_is_not_zero_and_cache_cannot_exceed_input(self):
        for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
            for value in (None, -1, True, 1.0, 2**53):
                with self.subTest(field=field, value=value):
                    self.setUp()
                    self.codex["attempts"][0][field] = value
                    self.check("metering")
        self.setUp()
        self.lead["attempts"][0]["cached_input_tokens"] = 121
        self.check("metering")

    def test_no_untrusted_values_are_printed(self):
        self.data["source"] = "private-account-name"
        report = self.check("evidence")
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("source", report)
        self.setUp()
        self.data["source"] = "recorded"
        self.codex["model"] = self.codex["attempts"][0]["model"] = "private-model-tag"
        result = self.check()
        self.assertEqual(result["source"], "recorded")
        self.assertNotIn("private", json.dumps(result))

    def test_fail_closed_on_extra_fields_partial_rows_and_invalid_types(self):
        row = self.lead["attempts"][0]
        for target in (self.data, self.lead, row):
            target["secret"] = "private"
            self.check("evidence")
            del target["secret"]
        for key, value in (
            ("schema", True),
            ("schema", 1.0),
            ("schema", 2),
            ("antigravity", None),
            ("codex", []),
        ):
            with self.subTest(key=key):
                self.setUp()
                self.data[key] = value
                self.check("evidence")
        for invalid in (None, {}, "", [None], [1], [{"ref": 3}]):
            self.setUp()
            self.lead["attempts"] = invalid
            self.check("evidence")
        self.setUp()
        self.codex["attempts"] = []
        self.codex["metered_attempts"] = 0
        self.check("metering")

    def test_reject_duplicates_non_utf8_non_finite_oversize_and_arguments(self):
        raw = json.dumps(self.data)
        for bad in (
            b"not_json",
            b"[]",
            raw.encode("utf-16"),
            raw.replace('"schema": 1', '"schema": 1, "schema": 1').encode(),
            raw.replace('"ref": 1', '"ref": 0, "ref": 1').encode(),
            raw.replace('"input_tokens": 80', '"input_tokens": NaN').encode(),
            b"[" * 1500,
            raw.encode() + b" " * 65536,
        ):
            with self.subTest(size=len(bad)):
                self.check("evidence", data=bad)
        self.check("evidence", args=("--private-value",))

    def signals(self, *, agy=None, config="", usage=None, limits=None, reason="billing", raw=None):
        with tempfile.TemporaryDirectory() as directory:
            settings, profile = (Path(directory) / f for f in ("settings.json", "config.toml"))
            settings.write_text(json.dumps(agy or {}), encoding="utf8")
            profile.write_text(config, encoding="utf8")
            data = json.dumps({"agy_usage": usage, "codex_limits": limits}).encode()
            result = self.check(
                reason, data=data if raw is None else raw, args=("--signals", settings, profile)
            )
            self.assertNotIn("private", json.dumps(result))
            self.assertNotIn(directory, json.dumps(result))
            return result.get("signals")

    def test_signals_distinguish_credit_toggle_route_override_and_unknown(self):
        signals = self.signals(
            agy={"useAiCredits": False},
            config='model_provider="openai"\nopenai_base_url="https://private.invalid"',
        )
        self.assertEqual(signals["antigravity"]["credit_overages"], "unknown")
        self.assertEqual(signals["codex"]["route"], "override")
        for toggle, expected in ((True, "on"), (False, "off"), (0, "unknown"), ("false", "unknown")):
            with self.subTest(toggle=toggle):
                signals = self.signals(agy={"useG1Credits": toggle}, config='model_provider="private"')
                self.assertEqual(signals["antigravity"]["credit_overages"], expected)
                self.assertEqual(signals["codex"]["route"], "custom_provider")
        self.assertEqual(self.signals(config='profile="private"')["codex"]["route"], "profile")
        self.assertEqual(self.signals(config='chatgpt_base_url="private"')["codex"]["route"], "override")
        self.assertEqual(self.signals()["codex"]["route"], "no_override_seen")

    def test_signals_read_quota_only_for_a_successful_zero_turn_usage_command(self):
        bucket = {"remaining_fraction": 0.8}
        buckets = [bucket]
        usage = dict(
            status="SUCCESS",
            num_turns=0,
            conversation_id="private",
            usage=dict(
                input_tokens=0, output_tokens=0, thinking_tokens=0, cache_read_tokens=0, total_tokens=0
            ),
            command=dict(name="usage", data={"groups": [{"name": "private", "buckets": buckets}]}),
        )

        def quota():
            return self.signals(usage=usage)["antigravity"].get("quota_groups")

        self.assertEqual(quota(), "positive")
        buckets.append({"remaining_fraction": 0})
        self.assertEqual(quota(), "exhausted")
        buckets.pop()
        for bad in (True, -0.1, 1.1, "1", None):
            bucket["remaining_fraction"] = bad
            self.assertEqual(quota(), "unknown")
        bucket["remaining_fraction"] = 1
        for target, key, value in (
            (usage, "num_turns", 1),
            (usage, "status", "ERROR"),
            (usage["usage"], "total_tokens", 1),
            (usage["command"], "name", "private"),
            (usage["command"]["data"], "groups", []),
        ):
            previous = target[key]
            target[key] = value
            self.assertEqual(quota(), "unknown")
            target[key] = previous
        buckets.clear()
        self.assertEqual(quota(), "unknown")

    def test_signals_never_infer_included_permission_from_percentages_or_credits(self):
        credits = dict(hasCredits=False, unlimited=False, balance="0.00")
        limits = dict(accountId="private", rateLimits=dict(primary={"usedPercent": 1}, credits=credits))

        def codex():
            return self.signals(limits=limits)["codex"]

        self.assertEqual(codex().get("included_permission"), "unknown")
        self.assertEqual(codex()["snapshot_credits"], "reported_empty")
        for flag, state in ((True, "yes"), (False, "no"), (None, "unknown"), (1, "unknown")):
            limits["ordinaryUsageAllowed"] = flag
            self.assertEqual(codex()["included_permission"], state)
        limits["ordinaryUsageAllowed"] = True
        for key, value, state in (
            ("hasCredits", True, "available"),
            ("unlimited", True, "available"),
            ("balance", "1.20", "available"),
            ("balance", None, "unknown"),
            ("balance", "0e999", "unknown"),
            ("balance", False, "unknown"),
            ("hasCredits", 0, "unknown"),
            ("unlimited", None, "unknown"),
        ):
            previous = credits[key]
            credits[key] = value
            self.assertEqual(codex()["snapshot_credits"], state)
            credits[key] = previous
        limits["rateLimits"]["credits"] = None
        self.assertEqual(codex()["snapshot_credits"], "unknown")

    def test_signals_bad_input_is_private_and_never_looks_like_a_valid_snapshot(self):
        for raw in (
            b'{"agy_usage":null,"codex_limits":null,"private":true}',
            b'{"agy_usage":null,"codex_limits":null,"codex_limits":{}}',
            b'{"agy_usage":null,"codex_limits":{"accountId":"private","credits":NaN}}',
            b'{"agy_usage":null,"codex_limits":true}',
            b'{"agy_usage":[],"codex_limits":null}',
            b" " * 65537,
        ):
            with self.subTest(size=len(raw)):
                self.assertIsNone(self.signals(raw=raw, reason="evidence"))
        for config in ('private="', "private=1\nprivate=2", "#" * 1_048_577):
            self.assertIsNone(self.signals(config=config, reason="evidence"))
        self.assertIsNone(self.signals(agy=["private"], reason="evidence"))
        self.assertNotIn("private", json.dumps(self.check("evidence", args=("--signals", "private", "x"))))

    def test_summary_does_not_claim_independent_reconciliation(self):
        for source in ("synthetic", "recorded"):
            self.data["source"] = source
            self.assertEqual(self.check().get("reconciliation"), "not_checked")
