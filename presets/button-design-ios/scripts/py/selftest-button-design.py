#!/usr/bin/env python3
# button-design-ios preset: selftest-button-design.py
# Self-contained test for check-buttons.py. The checker is read-only, so every
# case asserts the exit code AND that spec.md was left byte-identical.
#
# Usage: python3 presets/button-design-ios/scripts/py/selftest-button-design.py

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


def check(name, want, mode, spec, plan="", web=False):
    """`web` simulates a project that also installs the web button-design preset:
    the nearest `.specify/` carries `presets/button-design/`."""
    global failures
    root = os.path.join(WORK, name)
    d = os.path.join(root, "specs", "001-feature")
    os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(root, ".specify", "presets", "button-design" if web else "button-design-ios"),
                exist_ok=True)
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


HEAD = """## iOS Actions & Buttons

| Screen | Label | Control | Style | Role | Placement | Safeguard |
|---|---|---|---|---|---|---|"""

GOOD = f"""{HEAD}
| Export sheet | Export Report | Button | automatic | — | toolbar .confirmationAction | — |
| Export sheet | Cancel | Button | automatic | cancel | toolbar .cancellationAction | — |
| Settings | Save Changes | Button | `.borderedProminent` | — | bottom bar | — |
| Settings | Delete Account | Button | .bordered | role: .destructive | inline | confirmationDialog |
| Settings | Privacy Policy | Link | — | — | inline | — |
| Settings | Notifications | NavigationLink | — | — | list row | — |
| Inbox | Delete Message | Button | automatic | destructive | swipe action | undo |

## Functional Requirements"""

NONE = """## iOS Actions & Buttons

None — no user-facing iOS UI."""
NONE_OLD_WORDING = """## iOS Actions & Buttons

None — no user-facing UI."""


def to_legacy(t):
    """What button-design-ios <= 1.1.0 wrote: the web preset's headings."""
    return (t.replace("## iOS Actions & Buttons", "## Actions & Buttons", 1)
            .replace("## iOS Button System", "## Button System", 1))


# The web preset's own section, as the web layer writes it in a mixed project.
WEB_SECTION = """## Actions & Buttons

| Screen | Label | Kind | Role | Safeguard |
|---|---|---|---|---|
| Export | Submit | button | primary | — |
| Export | Email | button | primary | — |"""
WEB_PLAN = """## Button System

**Component:** reuse `Button` from `src/ui/Button.tsx`.
**Touch targets:** 20×20"""


def row(r):
    return f"{HEAD}\n{r}"


PLAN_GOOD = """## iOS Button System

**Component:** reuse `PrimaryButtonStyle` from `Sources/DesignSystem/Buttons.swift`.
**Styles & tint:**
- **Primary:** `.borderedProminent` with the app `.tint`
- **Destructive:** `role: .destructive`, system red
**States & feedback:** pressed via `configuration.isPressed`, `.disabled`, loading ProgressView; `.sensoryFeedback(.success, trigger:)` on save.
**Hit targets:** 44×44pt minimum via `.frame(minWidth: 44, minHeight: 44)` and `.contentShape(Rectangle())`.
**Accessibility:** labels scale with Dynamic Type up to AX5; icon-only buttons get `.accessibilityLabel`.
**Placement:** Save in the bottom bar within thumb reach; Cancel in `.cancellationAction`."""
PLAN_NO_PLACEMENT = PLAN_GOOD[:PLAN_GOOD.rindex("**Placement:**")]


def main():
    global failures
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        # --- spec mode
        check("spec-good", 0, "spec", GOOD)
        check("spec-none", 0, "spec", NONE)
        check("spec-none-old-wording", 0, "spec", NONE_OLD_WORDING)
        check("spec-toolbar-no-primary", 0, "spec", row("| Editor | Bold | Button | plain | — | toolbar .primaryAction | — |"))
        check("spec-alert-safeguard", 0, "spec", row("| Files | Remove File | Button | bordered | destructive | inline | alert |"))
        check("spec-missing", 1, "spec", "## User Scenarios")
        check("spec-no-table", 1, "spec", "## iOS Actions & Buttons\n\nSome prose about buttons.")
        check("spec-web-columns", 1, "spec", """## iOS Actions & Buttons

| Screen | Label | Kind | Role | Safeguard |
|---|---|---|---|---|
| Export | Download Report | button | primary | — |""")
        check("spec-two-prominent", 1, "spec", f"""{HEAD}
| Export | Download Report | Button | borderedProminent | — | inline | — |
| Export | Email Report | Button | borderedProminent | — | inline | — |""")
        check("spec-generic-label", 1, "spec", row("| Export | Submit | Button | borderedProminent | — | inline | — |"))
        check("spec-generic-link", 1, "spec", row("| Home | Click here | Link | — | — | inline | — |"))
        check("spec-long-label", 1, "spec", row("| Export | Download The Quarterly Report | Button | borderedProminent | — | inline | — |"))
        check("spec-bare-delete", 1, "spec", row("| Files | Delete | Button | bordered | destructive | inline | confirmationDialog |"))
        check("spec-unguarded-delete", 1, "spec", row("| Files | Delete File | Button | bordered | destructive | inline | — |"))
        check("spec-delete-no-role", 1, "spec", row("| Files | Delete File | Button | bordered | — | inline | confirmationDialog |"))
        check("spec-unguarded-cancel", 1, "spec", row("| Billing | Cancel Subscription | Button | bordered | destructive | inline | — |"))
        check("spec-link-with-role", 1, "spec", row("| Home | Pricing | NavigationLink | — | destructive | inline | — |"))
        check("spec-link-prominent", 1, "spec", row("| Home | Pricing | NavigationLink | borderedProminent | — | inline | — |"))
        check("spec-bad-control", 1, "spec", row("| Home | Pricing | chip | — | — | inline | — |"))
        check("spec-bad-style", 1, "spec", row("| Home | Save Draft | Button | outlined | — | inline | — |"))
        check("spec-bad-role", 1, "spec", row("| Home | Save Draft | Button | bordered | primary | inline | — |"))
        check("spec-no-placement", 1, "spec", row("| Home | Save Draft | Button | bordered | — | — | — |"))
        check("spec-cancel-in-confirm", 1, "spec", row("| Sheet | Cancel | Button | automatic | cancel | toolbar .confirmationAction | — |"))
        check("spec-destructive-in-cancel", 1, "spec", row("| Sheet | Discard Draft | Button | automatic | destructive | toolbar .cancellationAction | confirmationDialog |"))

        # --- migration: pre-1.2 heading, accepted only without the web preset
        check("spec-legacy-ios-only", 0, "spec", to_legacy(GOOD))
        check("spec-legacy-ios-only-bad", 1, "spec", to_legacy(row("| Export | Submit | Button | borderedProminent | — | inline | — |")))
        check("spec-legacy-with-web", 1, "spec", to_legacy(GOOD), "", True)

        # --- mixed project: both sections, each checker reads only its own
        check("spec-mixed", 0, "spec", f"{WEB_SECTION}\n\n{GOOD}", "", True)
        check("spec-mixed-ios-none", 0, "spec", f"{WEB_SECTION}\n\n## iOS Actions & Buttons\n\nNone — no user-facing iOS UI.", "", True)
        check("spec-mixed-web-only", 1, "spec", WEB_SECTION, "", True)

        # --- plan mode
        check("plan-good", 0, "plan", GOOD, PLAN_GOOD)
        check("plan-hover-note", 0, "plan", GOOD, PLAN_GOOD.replace("pressed via", "hover (iPad pointer), pressed via", 1))
        check("plan-spec-none", 0, "plan", NONE, "")
        check("plan-spec-legacy", 0, "plan", "## User Scenarios", "")
        check("plan-missing-section", 1, "plan", GOOD, "## Summary")
        check("plan-missing-marker", 1, "plan", GOOD, PLAN_NO_PLACEMENT)
        check("plan-empty-marker", 1, "plan", GOOD, f"{PLAN_NO_PLACEMENT}**Placement:**")
        check("plan-small-target", 1, "plan", GOOD, PLAN_GOOD.replace("44×44pt", "32x32pt", 1))
        check("plan-no-dynamic-type", 1, "plan", GOOD, PLAN_GOOD.replace("Dynamic Type", "the system font", 1))
        check("plan-web-markers", 1, "plan", GOOD, PLAN_GOOD.replace("**Hit targets:**", "**Touch targets:**", 1))
        check("plan-legacy-ios-only", 0, "plan", to_legacy(GOOD), to_legacy(PLAN_GOOD))
        check("plan-legacy-plan-only", 0, "plan", GOOD, to_legacy(PLAN_GOOD))
        check("plan-legacy-with-web", 1, "plan", GOOD, to_legacy(PLAN_GOOD), True)
        check("plan-legacy-spec-with-web", 0, "plan", to_legacy(GOOD), "", True)
        check("plan-mixed", 0, "plan", f"{WEB_SECTION}\n\n{GOOD}", f"{WEB_PLAN}\n\n{PLAN_GOOD}", True)
        check("plan-mixed-ios-none", 0, "plan", f"{WEB_SECTION}\n\n{NONE}", WEB_PLAN, True)
        check("plan-mixed-ios-missing", 1, "plan", f"{WEB_SECTION}\n\n{GOOD}", WEB_PLAN, True)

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
    print("all button-design-ios checks passed")


if __name__ == "__main__":
    main()
