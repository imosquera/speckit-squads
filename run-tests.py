#!/usr/bin/env python3
"""Run every test-*.py, every selftest-*.py, sim-destination.py --selftest and preflight-issues.py --selftest; stop at the first failure."""
import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
runs = [[f] for f in sorted(ROOT.glob("test-*.py"))]
runs += [[f] for d in ("scripts", "extensions", "presets") for f in sorted((ROOT / d).rglob("selftest-*.py"))]
sim = ROOT / "extensions/autopilot/scripts/py/sim-destination.py"
if sim.is_file():
    runs.append([sim, "--selftest"])
runs.append([ROOT / "extensions/autopilot/scripts/py/preflight-issues.py", "--selftest"])

for run in runs:
    label = " ".join([str(run[0].relative_to(ROOT)), *run[1:]])
    print(f"==> {label}", flush=True)
    if subprocess.run([sys.executable, *map(str, run)], cwd=ROOT).returncode != 0:
        sys.exit(f"FAILED: {label}")
