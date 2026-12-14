#!/usr/bin/env python3
"""CLI entry point for merge_gate.py (the importable module beside it): may this
run merge its own PR? (issue #128)

Usage: merge-gate.py <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]
Prints one line. Exit 0 `MERGE: ok`; 1 `DRAFT: <reason>`; 2 `UNKNOWN: <reason>`."""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import sys

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

if __name__ == "__main__":
    merge_gate.main()
