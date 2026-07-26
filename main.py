"""silver_layer entrypoint — run a bronze->silver pipeline by name.

Usage:
    python main.py address          # run the address pipeline
    python main.py --list           # list available pipelines
"""
from __future__ import annotations

import argparse
import sys

from pipelines import PIPELINES
from utils import get_logger

log = get_logger("main")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a silver-layer ETL pipeline.")
    parser.add_argument("pipeline", nargs="?", help="pipeline name, e.g. 'address'")
    parser.add_argument("--list", action="store_true", help="list available pipelines")
    args = parser.parse_args()

    if args.list or not args.pipeline:
        print("Available pipelines:")
        for name in PIPELINES:
            print(f"  - {name}")
        return 0

    pipeline_cls = PIPELINES.get(args.pipeline)
    if pipeline_cls is None:
        log.error("Unknown pipeline '%s'. Available: %s", args.pipeline, ", ".join(PIPELINES))
        return 1

    pipeline_cls().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
