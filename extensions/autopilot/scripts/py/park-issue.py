#!/usr/bin/env python3
# Durably park a GitHub issue so autopilot stops re-picking it.
# Usage: park-issue.py <issue-number> <one-line reason> [--title <comment title>]
# The SINGLE writer of the park (skill body and autopilot-run.py both call it);
# preflight-issues.py reads the label and the AUTOPILOT-BLOCKED: sentinel back.
# Parking is not closing: closing stays a human's call.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import re
import shutil
import subprocess
import sys

# bun writes UTF-8 whatever the locale; never crash on an unencodable character.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

LABEL = "autopilot:blocked"
SENTINEL = "AUTOPILOT-BLOCKED:"
USAGE = "[autopilot] Usage: park-issue.py <issue-number> <reason> [--title <t>]"


def fail(*lines):
    for line in lines:
        sys.stderr.write(f"{line}\n")
    sys.exit(1)


n = ""
reason = ""
title = "🚫 **Autopilot hard blocker**"
args = sys.argv[1:]
i = 0
while i < len(args):
    a = args[i]
    if a == "--title":
        if i + 1 >= len(args):
            fail("[autopilot] Error: --title needs a value")
        i += 1
        title = args[i]
    elif a.startswith("-"):
        fail(f"[autopilot] Error: unknown option: {a}", USAGE)
    elif not n:
        n = a[1:] if a.startswith("#") else a
    else:
        reason = f"{reason} {a}" if reason else a
    i += 1

if not n or not reason:
    fail(USAGE)
if not re.fullmatch(r"[0-9]+", n):
    fail(f"[autopilot] Error: bad issue number: {n}")
if not shutil.which("gh"):
    fail(f"[autopilot] Error: gh CLI not found; cannot park #{n}")

# ONE line: preflight replays everything after the sentinel out of context.
reason = reason.replace("\n", " ")

# Already parked → no duplicate comment (the common case on a timer).
labels = subprocess.run(["gh", "issue", "view", n, "--json", "labels", "-q", ".labels[].name"],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        encoding="utf-8", errors="replace")
if LABEL in labels.stdout.split("\n"):
    sys.stderr.write(f"[autopilot] #{n} already parked ({LABEL}); leaving the existing reason in place\n")
    sys.exit(0)

subprocess.run(["gh", "label", "create", LABEL, "--color", "b60205",
                "--description", "Autopilot hit a hard blocker; do not re-pick until resolved"],
               stderr=subprocess.DEVNULL)

body = (f"{title} — parking this issue; autopilot will not re-pick it until a human clears "
        f"the `{LABEL}` label.\n\n{SENTINEL} {reason}")
for argv in (["gh", "issue", "comment", n, "--body", body], ["gh", "issue", "edit", n, "--add-label", LABEL]):
    code = subprocess.run(argv, stdout=subprocess.DEVNULL).returncode
    if code != 0:
        sys.exit(code if code > 0 else 1)

sys.stderr.write(f"[OK] parked #{n} — {reason}\n")
