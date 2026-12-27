"""Summarize one offline full/local trial. No host, model or network calls."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

ANSWERS = {"ledger": "10", "order": "B,D,A", "overlap": "2", "trace": "7", "boundary": "0"}
GROUPS = ("full", "local")
COSTS = ("input_tokens", "cached_input_tokens", "output_tokens", "worker_ms")
TIMES = ("start_ms", "end_ms")
METRICS = ("total_tokens", "worker_ms", "elapsed_ms")


EFFORTS = ("low", "medium", "high", "xhigh")
FIELDS = {"case", "group", "route", "ref", "model", "effort", "spec_sha256", "receipt", *COSTS, *TIMES}


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def valid_model(value):
    # A public identifier or an opaque trial alias, never a path or raw request.
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", value)


def valid_trial(t):
    return (
        isinstance(t, dict)
        and t.keys() == {"schema", "source", "model", "effort", "samples"}
        and type(t["schema"]) is int
        and t["schema"] == 1
        and t["source"] in ("synthetic", "recorded")
        and valid_model(t["model"])
        and t["effort"] in EFFORTS
        and isinstance(t["samples"], list)
    )


def valid_ref(value):
    return type(value) is int and value > 0


def valid_receipt(receipt):
    return receipt is None or (
        isinstance(receipt, dict)
        and receipt.keys() == {"ref", "status", "answer"}
        and valid_ref(receipt["ref"])
        and receipt["status"] in ("succeeded", "failed", "timeout", "cancelled", "blocked")
        and (isinstance(receipt["answer"], str) or receipt["answer"] is None)
    )


def valid_sample(r):
    if not isinstance(r, dict) or r.keys() != FIELDS:
        return False
    for k in COSTS + TIMES:
        value = r[k]
        if value is not None and (type(value) is not int or not 0 <= value < 2**53):
            return False
    if r["input_tokens"] is not None and (r["cached_input_tokens"] or 0) > r["input_tokens"]:
        return False
    start, end = r["start_ms"], r["end_ms"]
    if start is not None and end is not None and (r["worker_ms"] or 0) > end - start:
        return False
    sha = r["spec_sha256"]
    return (
        isinstance(r["case"], str)
        and r["case"] in ANSWERS
        and r["group"] in GROUPS
        and r["route"] in (*GROUPS, "unknown")
        and valid_ref(r["ref"])
        and (r["model"] is None or valid_model(r["model"]))
        and (r["effort"] is None or r["effort"] in EFFORTS)
        and (sha is None or isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha))
        and valid_receipt(r["receipt"])
    )


def percent(value, base):
    return round(100 * value / base, 2) if base else None


def costs(rows, complete):
    def known(*fields):
        return complete and all(r[k] is not None for r in rows for k in fields)

    totals = {k: sum(r[k] for r in rows) if known(k) else None for k in COSTS}
    totals["total_tokens"] = (
        totals["input_tokens"] + totals["output_tokens"] if known("input_tokens", "output_tokens") else None
    )
    totals["elapsed_ms"] = (
        max(r["end_ms"] for r in rows) - min(r["start_ms"] for r in rows) if known(*TIMES) else None
    )
    return totals


def expected_schedule(rows):
    first = next(r for r in rows if r["case"] == "ledger")
    batch = [r for r in rows if r["case"] != "ledger"]
    return first["end_ms"] <= min(r["start_ms"] for r in batch) and max(r["start_ms"] for r in batch) < min(
        r["end_ms"] for r in batch
    )


def summarize(group, trial, specs, refs, anomalies):
    samples = trial["samples"]
    rows = [(i, r) for i, r in enumerate(samples, 1) if r["group"] == group]
    counts = Counter(r["case"] for _, r in rows)
    eligible = []
    received = matched = succeeded = correct = 0

    def flag(index, case, reason):
        anomalies.append({"group": group, "case": case, "row": index, "reason": reason})

    for case in ANSWERS:
        if not counts[case]:
            flag(None, case, "missing_case")
    for index, r in rows:
        case = r["case"]
        if counts[case] > 1:
            flag(index, case, "duplicate_case")
        if refs[r["ref"]] > 1:
            flag(index, case, "duplicate_ref")
        unique = counts[case] == refs[r["ref"]] == 1
        if unique:
            eligible.append(r)
        for key in ("model", "effort"):
            if r[key] != trial[key]:
                flag(index, case, key + "_mismatch")
        if r["route"] != group:
            flag(index, case, "route_mismatch")
        same_spec = r["spec_sha256"] == specs[case]
        if not same_spec:
            flag(index, case, "spec_mismatch")
        if any(r[k] is None for k in COSTS + TIMES):
            flag(index, case, "missing_metrics")
        receipt = r["receipt"]
        if receipt is None:
            flag(index, case, "missing_receipt")
            continue
        received += unique
        if receipt["ref"] != r["ref"]:
            flag(index, case, "wrong_receipt")
            continue
        matched += unique
        if receipt["status"] != "succeeded":
            flag(index, case, receipt["status"])
            continue
        succeeded += unique
        if same_spec and receipt["answer"] != ANSWERS[case]:
            flag(index, case, "wrong_answer")
        elif same_spec and unique:
            correct += 1

    planned = len(ANSWERS)
    totals = costs(eligible, len(eligible) == planned)
    if totals["elapsed_ms"] is not None and not expected_schedule(eligible):
        flag(None, None, "schedule_mismatch")
    return {
        "planned": planned,
        "observed": len(rows),
        "received": received,
        "matched": matched,
        "succeeded": succeeded,
        "correct": correct,
        "receipt_pct": percent(matched, planned),
        "accuracy_pct": percent(correct, planned),
        **totals,
    }


def report(trial):
    samples = trial["samples"]
    anomalies = []
    refs = Counter(r["ref"] for r in samples)
    cases = Path(__file__).resolve().parent / "cases"
    specs = {case: hashlib.sha256((cases / f"{case}.md").read_bytes()).hexdigest() for case in ANSWERS}
    groups = {group: summarize(group, trial, specs, refs, anomalies) for group in GROUPS}
    full, local = groups["full"], groups["local"]
    return {
        "schema": 1,
        "source": trial["source"],
        "model": trial["model"],
        "effort": trial["effort"],
        "spec_sha256": specs,
        "groups": groups,
        "anomalies": anomalies,
        "savings_pct": None if anomalies else {k: percent(full[k] - local[k], full[k]) for k in METRICS},
    }


def performance(result, limits):
    minimum = dict(zip(METRICS, limits, strict=True))
    full = result["groups"]["full"]
    local = result["groups"]["local"]
    if result["anomalies"] or any(full[key] == 0 for key in METRICS):
        return {"minimum_pct": minimum, "met": None, "passed": None}
    met = {key: 100 * (full[key] - local[key]) >= target * full[key] for key, target in minimum.items()}
    return {"minimum_pct": minimum, "met": met, "passed": all(met.values())}


def error(reason, row=None):
    print(json.dumps({"schema": 1, "error": reason, "row": row}))
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("trial", type=Path)
    parser.add_argument(
        "--minimum-savings",
        action="append",
        nargs=3,
        metavar=("TOKENS", "WORKER", "ELAPSED"),
        help="Minimum savings in whole percent, checked against unrounded totals.",
    )
    args = parser.parse_args()
    limits = args.minimum_savings
    if limits is not None:
        if len(limits) != 1 or not all(re.fullmatch(r"[0-9]{1,2}|100", v) for v in limits[0]):
            return error("invalid_threshold")
        limits = tuple(map(int, limits[0]))
    try:
        trial = json.loads(args.trial.read_text("utf-8-sig"), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        return error("invalid_input")
    except OSError:
        return error("unreadable_input")
    if not valid_trial(trial):
        return error("invalid_input")
    for index, sample in enumerate(trial["samples"], 1):
        if not valid_sample(sample):
            return error("invalid_input", index)
    try:
        result = report(trial)
    except OSError:
        return error("unreadable_spec")
    failed = bool(result["anomalies"])
    if limits is not None:
        result["performance"] = performance(result, limits)
        failed = failed or not result["performance"]["passed"]
    print(json.dumps(result, indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
