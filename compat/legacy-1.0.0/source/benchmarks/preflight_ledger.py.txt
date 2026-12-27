"""Reconcile a host record with a separately collected meter. No live host access."""

from collections import Counter

from report import valid_ref

LIMITS = {"antigravity": 4, "codex": 2}
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens")
KINDS = ("prompt", "tool", "discovery", "title", "background")
FIELDS = {
    "start": {"ref", "account", "model", "effort", "kind"},
    "final": {
        "ref",
        "account",
        "receipt",
        "status",
        "charge",
        "fee_micros",
        "paid_credits",
        "reloaded",
        *TOKENS,
    },
    "cancel": {"ref"},
    "close": {"attempts", "pending"},
}


def number(value):
    return type(value) is int and 0 <= value < 2**53


def valid_usage(item):
    return all(number(item[k]) for k in TOKENS) and item["cached_input_tokens"] <= item["input_tokens"]


def aligned(chat, row):
    return (
        valid_ref(row["ref"])
        and valid_ref(row["session"])
        and row["session"] == chat["session"]
        and row["kind"] in KINDS
        and row["model"] == chat["model"]
        and row["effort"] == "medium"
    )


def included(event):
    return (
        event["charge"] == "included"
        and event["reloaded"] is False
        and all(type(event[key]) is int and event[key] == 0 for key in ("fee_micros", "paid_credits"))
    )


def index_events(events, sides, record, issues):
    if not isinstance(events, list):
        raise ValueError("Expected meter events")
    index = {side: {kind: {} for kind in FIELDS} for side in LIMITS}
    receipts, disputed = {}, set()
    previous = 0
    for event in events:
        if not isinstance(event, dict) or event.get("event") not in FIELDS:
            raise ValueError("Unsupported meter event")
        kind = event["event"]
        if event.keys() != {"event", "at_ms", "session", *FIELDS[kind]}:
            raise ValueError("Invalid meter fields")
        if kind == "cancel":
            issues.add("settlement")
        if kind == "final":
            if not included(event):
                issues.add("billing")
            receipt = event["receipt"]
            if not valid_ref(receipt) or receipt in receipts:
                issues.add("metering")
                disputed.update((event["ref"], receipts.get(receipt)))
            receipts[receipt] = event["ref"]
        session = event["session"]
        if not valid_ref(session) or session not in sides:
            issues.add("identity")
            continue
        key = event.get("ref", session)
        side = sides[session]
        chat = record[side]
        at = event["at_ms"]
        end = chat["settled_ms"] if chat["settled_ms"] is not None else record["elapsed_ms"]
        if (
            not all(number(n) for n in (at, chat["start_ms"], end, record["elapsed_ms"]))
            or not chat["start_ms"] <= at <= end <= record["elapsed_ms"]
            or at < previous
            or index[side]["close"]
            or (kind == "start" and key in index[side]["final"])
        ):
            issues.add("time")
            if kind != "close":
                disputed.add(key)
        if number(at):
            previous = at
        group = index[side][kind]
        if not valid_ref(key) or key in group:
            issues.add("metering")
            if kind != "close":
                disputed.add(key)
            continue
        group[key] = event
    return index, disputed


def terminal(row, elapsed):
    return (
        row["status"] in ("succeeded", "failed", "cancelled")
        and number(row["start_ms"])
        and number(row["end_ms"])
        and number(elapsed)
        and row["start_ms"] < row["end_ms"] <= elapsed
    )


def matches(row, start, final, pin, issues):
    if start and any(row[k] != start[k] for k in ("model", "effort", "kind")):
        issues.add("identity")
        return False
    if start and number(row["start_ms"]) and number(start["at_ms"]) and start["at_ms"] < row["start_ms"]:
        issues.add("time")
        return False
    if not final:
        issues.add("settlement")
        return False
    if number(row["end_ms"]) and number(final["at_ms"]) and final["at_ms"] < row["end_ms"]:
        issues.add("time")
        return False
    if not valid_usage(final) or not valid_usage(row) or any(row[k] != final[k] for k in (*TOKENS, "status")):
        issues.add("metering")
        return False
    return (
        start is not None
        and start["account"] == final["account"] == pin
        and row["charge"] == "included"
        and included(final)
        and valid_ref(final["receipt"])
    )


def reconcile(record, accounts, events):
    if not isinstance(accounts, dict) or accounts.keys() != LIMITS.keys():
        raise ValueError("Invalid account pins")
    issues = set()
    sides = {record[name]["session"]: name for name in LIMITS if record[name] is not None}
    index, disputed = index_events(events, sides, record, issues)
    multiplicity = Counter(
        row["ref"] for side in LIMITS if record[side] is not None for row in record[side]["attempts"]
    )
    if any(n > 1 for n in multiplicity.values()):
        issues.add("metering")
        disputed.update(ref for ref, n in multiplicity.items() if n > 1)
    observed, in_flight, unreconciled = {}, {}, {}
    meter_pending = dict.fromkeys(LIMITS)
    for side in LIMITS:
        if record[side] is None:
            observed[side] = in_flight[side] = unreconciled[side] = None
            issues.add("incomplete")
            continue
        rows = record[side]["attempts"]
        if record[side]["billing"] != "subscription_only" or any(
            row["charge"] not in ("included", None) for row in rows
        ):
            issues.add("billing")
        refs = {row["ref"] for row in rows}
        starts, finals = index[side]["start"], index[side]["final"]
        if len(refs) != len(rows) or refs != starts.keys() or finals.keys() - refs:
            issues.add("metering")
        pin = accounts[side]
        if not valid_ref(pin) or any(
            not valid_ref(item["account"]) or item["account"] != pin
            for item in (*starts.values(), *finals.values())
        ):
            issues.add("identity")
        ended, matched = set(), set()
        for row in rows:
            ref = row["ref"]
            if terminal(row, record["elapsed_ms"]):
                ended.add(ref)
            if not aligned(record[side], row):
                issues.add("attempt")
            elif matches(row, starts.get(ref), finals.get(ref), pin, issues) and ref in ended:
                matched.add(ref)
        cancellations = index[side]["cancel"].keys()
        if cancellations - refs:
            issues.add("metering")
        known = refs | starts.keys() | finals.keys() | cancellations
        observed[side] = len(known)
        in_flight[side] = len(known - ended)
        unreconciled[side] = len(known - (matched - disputed))
        close = index[side]["close"].get(record[side]["session"])
        if close and number(close["pending"]):
            meter_pending[side] = close["pending"]
        if meter_pending[side] != 0:
            issues.add("settlement")
        counts = [observed[side], record[side]["metered_attempts"]]
        if close:
            counts.append(close["attempts"])
        if any(not number(n) or n != observed[side] for n in counts):
            issues.add("metering")
        if any(type(n) is int and n > LIMITS[side] for n in counts):
            issues.add("limit")
    return dict(
        observed=observed, in_flight=in_flight, unreconciled=unreconciled, meter_pending=meter_pending
    ), issues
