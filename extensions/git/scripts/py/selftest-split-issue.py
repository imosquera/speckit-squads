#!/usr/bin/env python3
# git extension: selftest-split-issue.py
# Self-contained test for split-issue.py's registry parser (child_of), driven
# through the real script's `--show` path with a stubbed `gh` on PATH.
#
# Usage: python3 extensions/git/scripts/py/selftest-split-issue.py

import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SPLIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "split-issue.py")
if not os.path.exists(SPLIT):
    print(f"error: not found: {SPLIT}", file=sys.stderr)
    sys.exit(2)

WORK = tempfile.mkdtemp(prefix="selftest-split-issue-")
atexit.register(shutil.rmtree, WORK, True)

# `gh issue view <n> --json body --jq .body` — prints whatever the case wrote.
os.mkdir(os.path.join(WORK, "bin"))
GH = os.path.join(WORK, "bin/gh")
with open(GH, "w", encoding="utf-8") as f:
    f.write(f"""#!{sys.executable}
import os, sys
with open(os.environ["GH_STUB_BODY"], "rb") as f:
    sys.stdout.buffer.write(f.read())
""")
os.chmod(GH, 0o755)
BODY = os.path.join(WORK, "body.md")
ENV = {**os.environ, "PATH": f"{os.path.join(WORK, 'bin')}:{os.environ.get('PATH', '')}", "GH_STUB_BODY": BODY}

failures = 0


def check(name: str, want: str, body: str) -> None:
    global failures
    with open(BODY, "w", encoding="utf-8") as f:
        f.write(f"{body}\n")
    r = subprocess.run([sys.executable, SPLIT, "1", "--show"], env=ENV, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    got = re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", "replace"))
    if got == want:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} — want [{want}] got [{got}]")
        failures += 1


BEGIN = "<!-- speckit:work-breakdown -->"
END = "<!-- /speckit:work-breakdown -->"

check(
    "unwrapped bullets (the generator's own output)",
    "frontend 11\nbackend 12\nintegration 13",
    f"""{BEGIN}
## Work breakdown

- [ ] frontend — mock first, fixtures only: #11
- [ ] backend — no UI: #12
- [ ] integration — wire-up, blocked by the two above: #13
{END}""",
)

check(
    "wrapped bullet carries its #N on a continuation line",
    "frontend 11\nbackend 12\nintegration 61",
    f"""{BEGIN}
- [ ] frontend — mock first, fixtures only: #11
- [ ] backend — no UI: #12
- [ ] integration — wire the saved-search UI to the real endpoint and retire
      the fixtures (#61)
{END}""",
)

check(
    "a passing reference ahead of the child number does not win",
    "backend 12",
    f"""{BEGIN}
- [ ] backend — supersedes #99, see #98: #12
{END}""",
)

check(
    "no block at all — nothing is split yet",
    "",
    """Some issue body with a stray bullet:

- [ ] frontend — not in any registry: #11""",
)

check(
    "text outside the block cannot be folded into a bullet",
    "frontend 11",
    f"""{BEGIN}
- [ ] frontend — mock first: #11

Unindented prose mentioning #77 ends the bullet.
{END}""",
)

if failures == 0:
    print("all cases passed")
else:
    print(f"{failures} case(s) failed", file=sys.stderr)
sys.exit(1 if failures > 0 else 0)
