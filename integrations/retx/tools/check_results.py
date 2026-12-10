#!/usr/bin/env python3
"""Verify all available retransmission regression XML files explicitly."""
import argparse
from pathlib import Path
import sys

from timing_iteration import verify_xml


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.results:
        print(f"{path}: {verify_xml(path)}", flush=True)


if __name__ == "__main__":
    main()
