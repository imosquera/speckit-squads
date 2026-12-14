#!/usr/bin/env python3
# git extension: label-issue.py
# Apply (creating when missing) the triage labels autopilot's picker reads:
# p0..p3, bug/feature, frontend/backend/integration, plus the mock-first and
# epic markers. Single writer of this vocabulary; keep it in sync with
# PRIORITY_RE / BUG_LABELS in extensions/autopilot/scripts/py/preflight-issues.py.
# Each axis is exclusive: setting one value removes its siblings.
#
# Usage:
#   label-issue.py <issue-number> [--priority p0|p1|p2|p3] [--kind bug|feature]
#                                 [--layer frontend|backend|integration]
#                                 [--mock-first|--no-mock-first] [--epic|--no-epic]
#   label-issue.py <issue-number> --show      print current triage labels, one per line
# No label flags and no --show is a no-op exit 0.
# Exit codes: 0 ok (or nothing to do), 1 usage/`gh` error.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import re
import shutil
import subprocess
import sys

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PRIORITIES = ["p0", "p1", "p2", "p3"]
KINDS = ["bug", "feature"]
LAYERS = ["frontend", "backend", "integration"]
MARKERS = ["mock-first", "epic"]

# Used only when the label does not exist yet; an existing label is never restyled.
STYLE = {
    "p0": ("b60205", "Critical — work this before anything else"),
    "p1": ("d93f0b", "High priority"),
    "p2": ("fbca04", "Normal priority (autopilot's default when unlabelled)"),
    "p3": ("0e8a16", "Low priority — work only when nothing else is pending"),
    "bug": ("d73a4a", "Something is broken"),
    "feature": ("a2eeef", "New capability or enhancement"),
    "frontend": ("1d76db", "UI layer — built against fixtures before the API exists"),
    "backend": ("5319e7", "API/data layer — no UI work"),
    "integration": ("006b75", "Wires the frontend to the real backend, replacing fixtures"),
    "mock-first": ("c5def5", "Build against static fixtures; no network calls"),
    "epic": ("3e4b9e", "Parent of a work breakdown — work the child issues, not this one"),
}

USAGE = """usage: label-issue.py <issue-number> [--priority p0|p1|p2|p3] [--kind bug|feature]
                      [--layer frontend|backend|integration]
                      [--mock-first|--no-mock-first] [--epic|--no-epic]
       label-issue.py <issue-number> --show"""


def die(msg: str):
    print(f"[speckit-git-issue] error: {msg}", file=sys.stderr)
    sys.exit(1)


def lower(s: str) -> str:
    """ASCII-only lowercasing, as the bash `tr A-Z a-z` did."""
    return re.sub(r"[A-Z]", lambda m: m.group(0).lower(), s)


def gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def ensure_label(name: str) -> None:
    # gh label create fails when the label exists (the common case); --force would
    # restyle it, so swallow the failure instead.
    color, desc = STYLE.get(name, ("ededed", ""))
    gh("label", "create", name, "--color", color, "--description", desc)


def main() -> int:
    issue = priority = kind = layer = mock = epic = ""
    show = False
    argv = sys.argv[1:]

    def value(i: int, flag: str, what: str = "a value") -> str:
        v = argv[i + 1] if i + 1 < len(argv) else ""
        if not v:
            die(f"{flag} needs {what}")
        return v

    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--priority":
            priority = lower(value(i, a))
            i += 1
        elif a == "--kind":
            kind = lower(value(i, a))
            i += 1
        elif a == "--layer":
            layer = lower(value(i, a))
            i += 1
        elif a == "--mock-first":
            mock = "on"
        elif a == "--no-mock-first":
            mock = "off"
        elif a == "--epic":
            epic = "on"
        elif a == "--no-epic":
            epic = "off"
        elif a == "--show":
            show = True
        elif a in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            if a.startswith("-"):
                die(f"unknown flag: {a}")
            if issue:
                die(f"unexpected argument: {a}")
            issue = re.sub(r"^#", "", a, count=1)
        i += 1

    if not issue:
        die(
            "usage: label-issue.py <issue-number> [--priority pN] [--kind bug|feature] [--layer frontend|backend|integration] [--mock-first] [--epic] [--show]"
        )
    if not re.fullmatch(r"[0-9]+", issue):
        die(f"issue number must be numeric (got '{issue}')")
    if not shutil.which("gh"):
        die("gh not found — install it or run 'gh auth login'")

    if show:
        known = set(PRIORITIES + KINDS + LAYERS + MARKERS)
        r = gh("issue", "view", issue, "--json", "labels", "--jq", ".labels[].name")
        for line in lower(r.stdout.decode("utf-8", "replace")).split("\n"):
            if line in known:
                print(line)
        return 0

    if not (priority + kind + layer + mock + epic):
        return 0

    add: list[str] = []
    remove: list[str] = []

    def axis(v: str, all_: list[str], flag: str) -> None:
        if not v:
            return
        # Substring test on the space-joined list, exactly as the bash `case` did.
        if f" {v} " not in f" {' '.join(all_)} ":
            die(f"{flag} must be one of: {' '.join(all_)}")
        ensure_label(v)
        add.append(v)
        remove.extend(x for x in all_ if x != v)

    axis(priority, PRIORITIES, "--priority")
    axis(kind, KINDS, "--kind")
    axis(layer, LAYERS, "--layer")

    # Markers are independent of every axis, so they only ever touch themselves.
    if mock == "on":
        ensure_label("mock-first")
        add.append("mock-first")
    if mock == "off":
        remove.append("mock-first")
    if epic == "on":
        ensure_label("epic")
        add.append("epic")
    if epic == "off":
        remove.append("epic")

    if not add and not remove:
        return 0

    add_args = [x for label in add for x in ("--add-label", label)]
    remove_args = [x for label in remove for x in ("--remove-label", label)]
    r = gh("issue", "edit", issue, *add_args, *remove_args)
    if r.returncode != 0:
        # Removing a label the repo has never had is an error; retry with additions only.
        out = re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace"))
        if not add_args or gh("issue", "edit", issue, *add_args).returncode != 0:
            die(f"gh issue edit failed for #{issue}: {out}")

    print(f"[speckit-git-issue] #{issue} labelled: {' '.join(add) or '(removals only)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
