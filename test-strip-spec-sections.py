#!/usr/bin/env python3
# Check for spec-minimal's strip-spec-sections.py (issue #58):
#   1. headings carrying the template's trailing parenthetical are stripped;
#   2. the summary line names what was removed and what was absent.

import atexit
import os
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "presets/spec-minimal/scripts/py/strip-spec-sections.py")
TMP = tempfile.mkdtemp(prefix="test-strip-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
fail = 0


def check(name, expected, actual):
    global fail
    if expected == actual:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}")
        print(f"       expected: {expected}")
        print(f"       actual:   {actual}")
        fail = 1


def contains(name, out, needle):
    global fail
    if needle in out:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: {out}")
        fail = 1


spec = os.path.join(TMP, "spec.md")


def lines():
    with open(spec, encoding="utf-8") as fh:
        return fh.read().split("\n")


def headings():
    return "|".join(l for l in lines() if l.startswith("#"))


def run():
    p = subprocess.run([sys.executable, SCRIPT, spec], capture_output=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout.rstrip("\n")


with open(spec, "w", encoding="utf-8") as fh:
    fh.write("""# Feature

## User Scenarios

Some prose.

### Key Entities *(include if feature involves data)*

- **Thing**: a thing

## Success Criteria *(mandatory)*

- SC-001: fast

## Requirements

- FR-001: works
""")

code1, out1 = run()
check("exit 0", "0", str(code1))
check("remaining headings", "# Feature|## User Scenarios|## Requirements", headings())
check("body kept", "- FR-001: works", "\n".join(l for l in lines() if "FR-001" in l))
contains("reports what was stripped", out1, "stripped Key Entities / Success Criteria")
contains("reports what was absent", out1, "not present: Assumptions")

# idempotent: second run removes nothing
code2, out2 = run()
check("idempotent headings", "# Feature|## User Scenarios|## Requirements", headings())
contains("second run reports all absent", out2, "not present: Assumptions / Key Entities / Success Criteria")

sys.exit(fail)
