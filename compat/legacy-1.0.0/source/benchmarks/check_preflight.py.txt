"""Check one Plan B accounting record from stdin. Never start a host or allow dispatch."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preflight_ledger import LIMITS, TOKENS, aligned, number, reconcile, valid_usage  # noqa: E402
from report import unique_keys, valid_model, valid_ref  # noqa: E402

CHAT = {
    "session",
    "run",
    "model",
    "prompts",
    "billing",
    "start_ms",
    "settled_ms",
    "metered_attempts",
    "attempts",
}
ATTEMPT = {"ref", "session", "model", "effort", "kind", "start_ms", "end_ms", "status", "charge", *TOKENS}


def reject_constant(value):
    raise ValueError("Non-finite number")


def decode(text):
    return json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject_constant)


def read_payload():
    raw = sys.stdin.buffer.read(65537)
    if len(raw) > 65536:
        raise ValueError("Record too long")
    return decode(raw.decode("utf8"))


def read_record(data, *, partial=False):
    if (
        not isinstance(data, dict)
        or data.keys() != {"schema", "source", "elapsed_ms", *LIMITS}
        or type(data["schema"]) is not int
        or data["schema"] != 1
        or data["source"] not in ("synthetic", "recorded")
    ):
        raise ValueError("Invalid record")
    for name in LIMITS:
        chat = data[name]
        if partial and name == "codex" and chat is None:
            continue
        if (
            not isinstance(chat, dict)
            or chat.keys() != CHAT
            or not isinstance(chat["attempts"], list)
            or any(not isinstance(a, dict) or a.keys() != ATTEMPT for a in chat["attempts"])
        ):
            raise ValueError("Invalid chat")
    return data


def check_attempts(item, limit, seen):
    start, end = item["start_ms"], item["settled_ms"]
    attempts = item["attempts"]
    counted = item["metered_attempts"]
    if len(attempts) > limit or (type(counted) is int and counted > limit):
        return "limit"
    if item["billing"] != "subscription_only" or any(row["charge"] != "included" for row in attempts):
        return "billing"
    if type(counted) is not int or not attempts or counted != len(attempts):
        return "metering"
    if sum(row["kind"] == "prompt" for row in attempts) != 1:
        return "attempt"
    cursor = start
    for row in attempts:
        ref = row["ref"]
        if ref in seen or not aligned(item, row):
            return "attempt"
        seen.add(ref)
        if row["status"] != "succeeded" or row["end_ms"] is None:
            return "settlement"
        if (
            not number(row["start_ms"])
            or not number(row["end_ms"])
            or not cursor <= row["start_ms"] < row["end_ms"] <= end
        ):
            return "time"
        cursor = row["end_ms"]
        if not valid_usage(row):
            return "metering"
    return None


def verify(record, *, partial=False):
    elapsed = record["elapsed_ms"]
    if not number(elapsed) or elapsed >= 900_000:
        return "time"
    previous = 0
    seen = set()
    lead, codex = record["antigravity"], record["codex"]
    if not valid_ref(lead["run"]) or (
        codex is not None and (lead["session"] == codex["session"] or codex["run"] is not None)
    ):
        return "identity"
    for side, limit in LIMITS.items():
        item = record[side]
        if item is None:
            return "incomplete"
        if (
            not valid_ref(item["session"])
            or not valid_model(item["model"])
            or type(item["prompts"]) is not int
            or item["prompts"] != 1
        ):
            return "identity"
        start, end = item["start_ms"], item["settled_ms"]
        if (
            partial
            and end is None
            and (side == "codex" or codex is None)
            and number(start)
            and previous <= start <= elapsed < start + 120_000
        ):
            return "settlement"
        if (
            not number(start)
            or not number(end)
            or not previous <= start < end <= elapsed
            or end - start >= 120_000
        ):
            return "time"
        previous = end
        reason = check_attempts(item, limit, seen)
        if reason:
            return reason
    return None


def audit(data, result):
    if not isinstance(data, dict) or data.keys() != {"source", "record", "accounts", "events"}:
        raise ValueError("Invalid reconciliation")
    record = read_record(data["record"], partial=True)
    if record["source"] != data["source"]:
        raise ValueError("Mixed sources")
    counts, issues = reconcile(record, data["accounts"], data["events"])
    result.update(counts)
    result["source"] = record["source"]
    if error := verify(record, partial=True):
        issues.add(error)
    priority = ("limit", "billing", "identity", "metering", "time", "attempt", "settlement", "incomplete")
    result["issues"] = sorted(issues, key=priority.index)
    result["reconciliation"] = "blocked" if issues else "matched"
    return next(iter(result["issues"]), None)


def check(args, result):
    if not args:
        result["reconciliation"] = "not_checked"
        record = read_record(read_payload())
        result["source"] = record["source"]
        result["observed"] = {name: len(record[name]["attempts"]) for name in LIMITS}
        return verify(record)
    if args == ["--reconcile"]:
        return audit(read_payload(), result)
    if args == ["--hooks"]:
        from preflight_hooks import observe

        summary, issues = observe(read_payload())
        result.update(summary)
        priority = ("limit", "identity", "attempt", "metering", "settlement")
        result["issues"] = sorted(issues, key=priority.index)
        return next(iter(result["issues"]), "unverified")
    if len(args) == 3 and args[0] == "--signals":
        import billing_signals

        result["signals"] = billing_signals.inspect(*args[1:], read_payload(), decode)
        return "billing"  # A snapshot cannot establish the final charge.
    raise ValueError("Unsupported arguments")


def main():
    result = dict(schema=1, activation="unverified", dispatch_allowed=False, model_requests_allowed=0)
    try:
        reason = check(sys.argv[1:], result)
    except (ValueError, TypeError, KeyError, RecursionError, OSError):
        reason = "evidence"
    if reason:
        result["reason"] = reason
    result["budget"] = "blocked" if reason else "consistent"
    print(json.dumps(result))
    return int(bool(reason))


if __name__ == "__main__":
    raise SystemExit(main())
