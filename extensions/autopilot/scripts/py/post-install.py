#!/usr/bin/env python3
"""post-install.py <project-dir>: re-point an existing autopilot launchd job.

A job scheduled before a port (scripts/bash/*.sh, then bun scripts/ts/*.ts) keeps
running a runner that `./install.py --force` just deleted, and fails every tick
in a log nobody reads. When <project-dir> has a job and its ProgramArguments are
not this install's autopilot-run.py, re-run the installed `autopilot-schedule.py
install` with the job's own interval. A project that never opted in has no plist
and is left alone. Adds no wiring of its own, so there is no pre-uninstall.
Idempotent: a current job is not touched."""
import os
import platform
import plistlib
import subprocess
import sys

if sys.version_info < (3, 11):
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

sys.dont_write_bytecode = True
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) != 2:
    sys.exit("usage: post-install.py <project-dir>")
if platform.system() != "Darwin":
    sys.exit(0)

project = os.path.abspath(sys.argv[1])
installed = os.path.join(project, ".specify/extensions/autopilot/scripts/py")
sys.path.insert(0, installed)
import autopilot_schedule as sched  # noqa: E402

root = sched.project_root(project)
plist = sched.plist_for(root)
try:
    with open(plist, "rb") as f:
        job = plistlib.load(f)
except FileNotFoundError:
    sys.exit(0)  # never scheduled
except Exception as e:  # noqa: BLE001
    sys.exit(f"autopilot: cannot read {plist}: {e}")

args = job.get("ProgramArguments") or []
runner = os.path.join(installed, "autopilot-run.py")
if len(args) >= 2 and args[1] == runner and os.path.isfile(args[0]):
    sys.exit(0)  # already current

hours = max(1, int(job.get("StartInterval") or 7200) // 3600)
print(f"  autopilot: launchd job ran {' '.join(args[:2]) or '(nothing)'}; re-pointing at {runner} (every {hours}h)", flush=True)
sys.exit(subprocess.run([sys.executable, os.path.join(installed, "autopilot-schedule.py"),
                         "install", "--interval-hours", str(hours), "--project", root]).returncode)
