"""Print two explicit options without opening an account or dispatching any work."""

import argparse
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge_rules import EFFORT, select_model


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("tier", choices=EFFORT)
    parser.add_argument("--local-title", action="store_true", help="Generate a fresh local dispatch title")
    parser.add_argument("--model", action="append", help="Model ID approved for this task")
    args = parser.parse_args()
    if args.model and len(args.model) != 1:
        parser.error("Specify --model only once.")
    try:
        model = select_model(args.tier, args.model[0] if args.model else None)
    except (OSError, ValueError, RecursionError):
        parser.error("Check config.toml (schema_version = 1), model ID and tier mapping.")
    title = f" --task-title bridge-{uuid.uuid4().hex}" if args.local_title else ""
    print(f"--model {model} --effort {EFFORT[args.tier]}{title}")


if __name__ == "__main__":
    main()
