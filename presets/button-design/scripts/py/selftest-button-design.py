#!/usr/bin/env python3
# button-design preset: selftest-button-design.py
# Self-contained test for check-buttons.py. The checker is read-only, so every
# case asserts the exit code AND that spec.md was left byte-identical.
#
# Usage: python3 presets/button-design/scripts/py/selftest-button-design.py

import os
import re
import shutil
import subprocess
import sys
import tempfile

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-buttons.py")
WORK = tempfile.mkdtemp(prefix="selftest-button-design-")
failures = 0


def run(*args):
    p = subprocess.run([sys.executable, CHECK, *args], capture_output=True, text=True, encoding="utf-8")
    return p.returncode, p.stdout + p.stderr


def check(name, want, mode, spec, plan=""):
    global failures
    d = os.path.join(WORK, name)
    os.makedirs(d, exist_ok=True)
    spec_path = os.path.join(d, "spec.md")
    with open(spec_path, "w", encoding="utf-8") as fh:
        fh.write(f"# Feature\n\n{spec}\n")
    with open(os.path.join(d, "plan.md"), "w", encoding="utf-8") as fh:
        fh.write(f"# Plan\n\n{plan}\n")
    with open(spec_path, "rb") as fh:
        before = fh.read()
    rc, out = run(mode, d if mode == "plan" else spec_path)
    with open(spec_path, "rb") as fh:
        after = fh.read()
    if rc != want:
        print(f"FAIL: {name} — want rc={want}, got rc={rc}")
        print(re.sub(r"(?m)^", "    ", out).rstrip())
        failures += 1
    elif after != before:
        print(f"FAIL: {name} — spec.md was modified")
        failures += 1
    else:
        print(f"PASS: {name}")


HEAD = """## Actions & Buttons

| Screen | Label | Kind | Role | Safeguard |
|---|---|---|---|---|"""

GOOD = f"""{HEAD}
| Export | Download Report | button | primary | — |
| Export | Cancel | button | secondary | — |
| Settings | Save Changes | button | primary | — |
| Settings | Delete Account | button | secondary | type-to-confirm |
| Settings | Privacy policy | link | — | — |

## Functional Requirements"""

NONE = """## Actions & Buttons

None — no user-facing UI."""


def main():
    global failures
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        # --- spec mode
        check("spec-good", 0, "spec", GOOD)
        check("spec-none", 0, "spec", NONE)
        check("spec-none-web", 0, "spec", "## Actions & Buttons\n\nNone — no user-facing web UI.")
        check("spec-toolbar-no-primary", 0, "spec", f"{HEAD}\n| Toolbar | Bold | button | tertiary | — |")
        check("spec-missing", 1, "spec", "## User Scenarios")
        check("spec-no-table", 1, "spec", "## Actions & Buttons\n\nSome prose about buttons.")
        check("spec-missing-column", 1, "spec", """## Actions & Buttons

| Screen | Label | Kind |
|---|---|---|
| Export | Download Report | button |""")
        check("spec-two-primaries", 1, "spec", f"""{HEAD}
| Export | Download Report | button | primary | — |
| Export | Email Report | button | primary | — |""")
        check("spec-generic-label", 1, "spec", f"{HEAD}\n| Export | Submit | button | primary | — |")
        check("spec-generic-link", 1, "spec", f"{HEAD}\n| Home | Click here | link | — | — |")
        check("spec-long-label", 1, "spec", f"{HEAD}\n| Export | Download The Quarterly Report | button | primary | — |")
        check("spec-bare-delete", 1, "spec", f"{HEAD}\n| Files | Delete | button | secondary | confirm dialog |")
        check("spec-unguarded-delete", 1, "spec", f"{HEAD}\n| Files | Delete File | button | secondary | — |")
        check("spec-unguarded-cancel", 1, "spec", f"{HEAD}\n| Billing | Cancel Subscription | button | primary | — |")
        check("spec-link-with-role", 1, "spec", f"{HEAD}\n| Home | Pricing | link | primary | — |")
        check("spec-bad-kind", 1, "spec", f"{HEAD}\n| Home | Pricing | chip | — | — |")

        # --- mixed project: the iOS preset's sections are never read as the web one's
        # (it deliberately breaks every web rule, so reading it would fail).
        ios_section = """## iOS Actions & Buttons

| Screen | Label | Control | Style | Role | Placement | Safeguard |
|---|---|---|---|---|---|---|
| Settings | OK | Button | borderedProminent | — | bottom bar | — |
| Settings | Delete | Button | borderedProminent | destructive | inline | — |"""
        ios_plan = """## iOS Button System

**Component:** reuse the app's ButtonStyles.
**Hit targets:** 20×20pt"""
        check("spec-mixed", 0, "spec", f"{ios_section}\n\n{GOOD}")
        check("spec-mixed-web-none", 0, "spec", f"## Actions & Buttons\n\nNone — no user-facing web UI.\n\n{ios_section}")
        check("spec-ios-only", 1, "spec", ios_section)

        # --- plan mode
        plan_good = """## Button System

**Component:** reuse `Button` from `src/ui/Button.tsx`.
**Color roles:**
- **Primary:** brand color
- **Destructive:** danger red
**States:** default, hover, focus-visible, disabled, loading; 4.5:1 text contrast.
**Touch targets:** 44×44 minimum; 8px gaps.
**Placement:** primary at the end of the form."""
        plan_no_placement = plan_good[:plan_good.rindex("**Placement:**")]

        check("plan-good", 0, "plan", GOOD, plan_good)
        check("plan-spec-none", 0, "plan", NONE, "")
        check("plan-spec-legacy", 0, "plan", "## User Scenarios", "")
        check("plan-missing-section", 1, "plan", GOOD, "## Summary")
        check("plan-missing-marker", 1, "plan", GOOD, plan_no_placement)
        check("plan-empty-marker", 1, "plan", GOOD, f"{plan_no_placement}**Placement:**")
        check("plan-small-target", 1, "plan", GOOD, plan_good.replace("44×44", "32x32", 1))
        check("plan-mixed", 0, "plan", f"{GOOD}\n\n{ios_section}", f"{ios_plan}\n\n{plan_good}")
        check("plan-mixed-web-none", 0, "plan",
              f"## Actions & Buttons\n\nNone — no user-facing web UI.\n\n{ios_section}", ios_plan)
        check("plan-mixed-web-missing", 1, "plan", f"{GOOD}\n\n{ios_section}", ios_plan)

        # --- usage
        if run()[0] == 2:
            print("PASS: usage-no-args")
        else:
            print("FAIL: usage-no-args")
            failures += 1
    finally:
        shutil.rmtree(WORK, ignore_errors=True)

    if failures > 0:
        print(f"{failures} failure(s)")
        sys.exit(1)
    print("all button-design checks passed")


if __name__ == "__main__":
    main()
