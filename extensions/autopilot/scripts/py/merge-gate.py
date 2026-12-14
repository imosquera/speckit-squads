#!/usr/bin/env python3
"""CLI entry point for merge_gate.py (the importable module beside it): may this
run merge its own PR? (issue #128)

Usage: merge-gate.py <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]
Prints one line. Exit 0 `MERGE: ok`; 1 `DRAFT: <reason>`; 2 `UNKNOWN: <reason>`."""
import os
import sys

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

if __name__ == "__main__":
    merge_gate.main()
