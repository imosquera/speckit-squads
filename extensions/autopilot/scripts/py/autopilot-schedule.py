#!/usr/bin/env python3
"""CLI entry point for autopilot_schedule.py (the importable module beside it):
manage the per-repo launchd agent that runs one autopilot pass on an interval.
`autopilot-schedule.py --help` prints the usage."""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import sys

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autopilot_schedule  # noqa: E402

if __name__ == "__main__":
    autopilot_schedule.main()
