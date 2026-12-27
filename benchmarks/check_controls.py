"""Check anonymized control observations locally. Never dispatch or contact the host."""

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from report import unique_keys, valid_ref  # noqa: E402

# Actual route, value delivered by the Worker, decision, independently checked answer.
EXPECTED = {
    "mix-local": ("local", "4", "accept", "4"),
    "mix-full": ("full", "8", "accept", "8"),
    "reject": ("local", "17", "reject", "18"),
}
IDS = ("run", "task", "dispatch")
SENT = {*IDS, "case", "route", "spec_sha256", "start_ms", "end_ms"}
RECEIVED = {*IDS, "status", "answer", "decision", "verified_answer"}


def valid_row(row, fields):
    if not isinstance(row, dict) or row.keys() != fields or not all(valid_ref(row[k]) for k in IDS):
        return False
    if fields == RECEIVED:
        return (
            row["status"] in ("succeeded", "failed", "blocked", "timeout", "cancelled")
            and row["decision"] in ("accept", "reject", None)
            and all(row[k] is None or isinstance(row[k], str) for k in ("answer", "verified_answer"))
        )
    return (
        isinstance(row["case"], str)
        and row["case"] in EXPECTED
        and row["route"] in ("local", "full", "unknown")
        and isinstance(row["spec_sha256"], str)
        and re.fullmatch("[0-9a-f]{64}", row["spec_sha256"])
        and type(row["start_ms"]) is int
        and type(row["end_ms"]) is int
        and 0 <= row["start_ms"] < row["end_ms"] < 2**53
    )


def valid(trial):
    return (
        isinstance(trial, dict)
        and trial.keys() == {"schema", "source", "dispatches", "receipts"}
        and type(trial["schema"]) is int
        and trial["schema"] == 1
        and trial["source"] in ("synthetic", "recorded")
        and all(
            isinstance(trial[key], list) and all(valid_row(row, fields) for row in trial[key])
            for key, fields in (("dispatches", SENT), ("receipts", RECEIVED))
        )
    )


def identity(row):
    return tuple(row[key] for key in IDS)


def check(trial):
    errors = []
    result = {"schema": 1, "source": trial["source"], "matched": 0, "anomalies": errors}
    rows = trial["dispatches"]
    by_case = {r["case"]: r for r in rows}
    if len(rows) != len(EXPECTED) or by_case.keys() != EXPECTED.keys():
        errors.append("cases")
        return result
    if len({r["run"] for r in rows}) != 1 or any(
        len({r[k] for r in rows}) != len(rows) for k in ("task", "dispatch")
    ):
        errors.append("identity")
        return result
    pair = [by_case["mix-local"], by_case["mix-full"]]
    if max(r["start_ms"] for r in pair) >= min(r["end_ms"] for r in pair) or by_case["reject"][
        "start_ms"
    ] < max(r["end_ms"] for r in pair):
        errors.append("schedule")

    mail = defaultdict(list)
    for receipt in trial["receipts"]:
        mail[identity(receipt)].append(receipt)
    for case, (route, answer, decision, verified) in EXPECTED.items():
        row = by_case[case]
        if row["route"] != route:
            errors.append(case + ":route")
        card = HERE / "controls" / (case + ".md")
        if row["spec_sha256"] != hashlib.sha256(card.read_bytes()).hexdigest():
            errors.append(case + ":spec")
        replies = mail.pop(identity(row), [])
        if len(replies) != 1:
            errors.append(case + (":duplicate_receipt" if replies else ":missing_receipt"))
            continue
        result["matched"] += 1
        receipt = replies[0]
        if receipt["status"] != "succeeded":
            errors.append(case + ":status")
        if receipt["answer"] != answer:
            errors.append(case + ":answer")
        if receipt["decision"] != decision:
            errors.append(case + ":decision")
        if receipt["verified_answer"] != verified:
            errors.append(case + ":verification")
    if mail:
        errors.append("unexpected_receipt")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    args = parser.parse_args()
    try:
        trial = json.loads(args.trial.read_text("utf-8-sig"), object_pairs_hook=unique_keys)
        if not valid(trial):
            raise ValueError("schema")
        result = check(trial)
    except (OSError, ValueError, RecursionError):
        print(json.dumps({"schema": 1, "error": "invalid_input"}))
        return 2
    print(json.dumps(result, indent=2))
    return int(bool(result["anomalies"]))


if __name__ == "__main__":
    raise SystemExit(main())
