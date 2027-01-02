"""python -m scorecard: rate finished runs and compare models and tool sets."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .compare import compare
from .page import page
from .runs import find_runs
from .text import report


def main() -> int:
    parser = argparse.ArgumentParser(prog="scorecard", description=__doc__)
    parser.add_argument(
        "paths", nargs="*", type=Path, default=[Path.home() / "llm-civ-runs"],
        help="run folders, a folder of runs, or game_*.jsonl logs (default: %(default)s)",
    )
    parser.add_argument("--html", type=Path, help="also write a page with charts to this file")
    parser.add_argument("--every", type=int, default=25, help="turns between two checkpoints (default: 25)")
    args = parser.parse_args()
    if missing := [p for p in args.paths if not p.exists()]:
        parser.error(f"{missing[0]} does not exist")
    runs = find_runs(args.paths)
    if not runs:
        print("There are no runs here.", file=sys.stderr)
        return 1
    comparisons = compare(runs)
    sys.stdout.reconfigure(encoding="utf-8")  # the Windows console's own encoding has no dashes
    print(report(comparisons, args.every))
    if args.html:
        args.html.write_text(page(comparisons, args.every), encoding="utf-8")
        print(f"\nPage: {args.html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
