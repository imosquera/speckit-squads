#!/usr/bin/env python3
# button-design preset: check-buttons.py
# Deterministic half of the button-design rules.
# Read-only: never edits a file.
#
#   spec <spec.md>       `## Actions & Buttons` exists and is either `None.` or a
#                        table where: kind is button|link; links take no role;
#                        each screen has at most one primary; button labels are
#                        1–3 words and not generic; destructive labels name
#                        their object and carry a confirm/type/undo safeguard.
#   plan <feature-dir>   when the spec declares actions, plan.md has a
#                        `## Button System` with all five markers populated and
#                        no touch target under 44×44.
#
# Prose rules (jargon, "match the moment", placement quality) stay in the
# command prompts. A checker that guesses at those cries wolf, and one that
# cries wolf gets disabled.
#
# Usage: check-buttons.py spec <spec.md>
#        check-buttons.py plan <feature-dir>
# Exit:  0 pass   1 rule violation (stderr says which)   2 bad usage
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import errno
import os
import pathlib
import re
import sys

# Matched exactly (anchored, whole heading), so the iOS preset's
# `## iOS Actions & Buttons` / `## iOS Button System` are never read as ours.
SPEC_TITLE = "Actions & Buttons"
PLAN_TITLE = "Button System"
PLAN_MARKERS = ("Component", "Color roles", "States", "Touch targets", "Placement")
GENERIC = {"ok", "okay", "yes", "no", "submit", "confirm", "click", "click here", "here", "go", "press"}
# First word that makes a button destructive. `cancel` only counts with an
# object (`Cancel Subscription`): a bare `Cancel` is the ordinary dismiss button.
DESTRUCTIVE = {"delete", "remove", "erase", "destroy", "discard", "revoke", "purge", "wipe", "terminate"}
SAFEGUARD = re.compile(r"confirm|undo|type", re.I)
TARGET_SIZE = re.compile(r"(\d+)\s*(?:px|pt|dp)?\s*[x×]\s*(\d+)")
MIN_TARGET = 44
DASH = {"", "-", "—", "–", "n/a"}
MARKER = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*]+?):\*\*\s*([^\n]*)$")

SPEC_SHAPE = """  Expected shape (or `None — no user-facing UI.` under the heading):

    ## Actions & Buttons

    | Screen | Label | Kind | Role | Safeguard |
    |---|---|---|---|---|
    | Export dialog | Download Report | button | primary | — |
    | Export dialog | Cancel | button | secondary | — |
    | Settings | Delete Account | button | secondary | type-to-confirm |
    | Settings | Privacy policy | link | — | — |"""

PLAN_SHAPE = "  Expected markers, each populated:\n" + "\n".join(
    f"    **{m}:** ..." for m in PLAN_MARKERS)


# libuv's wording where it differs from the C library's strerror().
NODE_REASONS = {"EISDIR": "illegal operation on a directory"}


def read_lines(path):
    # Strict UTF-8 (an undecodable file is an error, not a guess), universal
    # newlines, then every str.splitlines() boundary.
    with open(path, encoding="utf-8", errors="strict") as fh:
        return fh.read().splitlines()


def section(lines, title):
    """Body lines of `## <title>` up to the next `## ` heading, or None."""
    head = re.compile(r"^##\s+" + re.escape(title) + r"\s*$", re.I)
    for i, line in enumerate(lines):
        if head.match(line):
            body = []
            for nxt in lines[i + 1:]:
                if re.match(r"^##\s", nxt):
                    break
                body.append(nxt)
            return body
    return None


def declared_none(body):
    first = next((l for l in body if l.strip()), "")
    return bool(re.match(r"^\s*None\b", first, re.I))


def table(body):
    rows = [[c.strip() for c in l.strip().strip("|").split("|")]
            for l in body if l.lstrip().startswith("|")]
    if len(rows) < 2:
        return None, []
    data = [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r if c)]
    return [h.lower() for h in rows[0]], data


def check_spec(spec):
    body = section(read_lines(spec), SPEC_TITLE)
    if body is None:
        return [f"missing section: `## {SPEC_TITLE}`\n{SPEC_SHAPE}"], []
    if declared_none(body):
        return [], ["spec declares no user-facing actions"]
    header, rows = table(body)
    if header is None or not rows:
        return [f"`## {SPEC_TITLE}` has no action table\n{SPEC_SHAPE}"], []
    idx = {w: next((i for i, h in enumerate(header) if w in h), None)
           for w in ("screen", "label", "kind", "role", "safeguard")}
    missing = [w for w, i in idx.items() if i is None]
    if missing:
        return [f"action table lacks column(s): {', '.join(missing)}\n{SPEC_SHAPE}"], []

    problems, notes = [], []
    primaries, button_screens = {}, []
    for n, r in enumerate(rows, 1):
        def get(w):
            return r[idx[w]].strip() if idx[w] < len(r) else ""
        screen = get("screen")
        label = get("label").strip("`*\"' ")
        kind = get("kind").strip("`").lower()
        role = get("role").strip("`").lower()
        words = label.split()
        where = f"row {n} ({screen or '?'} / {label or '?'})"

        if kind not in ("button", "link"):
            problems.append(f"{where}: kind must be `button` or `link`, got `{kind}`")
            continue
        if label.lower().rstrip(".!") in GENERIC:
            problems.append(f"{where}: generic label; say what happens next "
                            "(`Download Report`, not `Submit`)")
        if kind == "link":
            if role not in DASH:
                problems.append(f"{where}: links navigate and take no button role; "
                                "use `—`, or make it a button")
            continue
        if role not in ("primary", "secondary", "tertiary"):
            problems.append(f"{where}: button role must be primary|secondary|tertiary, got `{role}`")
            continue
        button_screens.append(screen)
        if role == "primary":
            primaries[screen] = primaries.get(screen, 0) + 1
        if not 1 <= len(words) <= 3:
            problems.append(f"{where}: button labels are 1–3 words, got {len(words)}")
        verb = words[0].lower() if words else ""
        if verb in DESTRUCTIVE or (verb == "cancel" and len(words) > 1):
            if len(words) < 2:
                problems.append(f"{where}: destructive label must name what it destroys "
                                "(`Delete Account`, not `Delete`)")
            if not SAFEGUARD.search(get("safeguard")):
                problems.append(f"{where}: destructive action needs a safeguard: "
                                "`confirm dialog`, `type-to-confirm`, or `undo`")

    for screen, count in primaries.items():
        if count > 1:
            problems.append(f"screen `{screen}`: {count} primary buttons; exactly one "
                            "action is the next step, demote the rest to secondary")
    for screen in dict.fromkeys(button_screens):
        if screen not in primaries:
            notes.append(f"screen `{screen}` has buttons but no primary; "
                         "fine for a toolbar, suspicious for a task")
    return problems, notes


def marker(body, name):
    """Text after `**<name>:**` up to the next plan marker or heading, or None."""
    for i, line in enumerate(body):
        m = MARKER.match(line)
        if m and m.group(1).strip().lower() == name.lower():
            parts = [m.group(2)]
            for nxt in body[i + 1:]:
                nm = MARKER.match(nxt)
                # Only the five plan markers end a block; a nested `**Primary:**`
                # bullet under Color roles is content, not a boundary.
                if (nm and nm.group(1).strip() in PLAN_MARKERS) or re.match(r"^#{1,6}\s", nxt):
                    break
                parts.append(nxt)
            return "\n".join(parts)
    return None


def check_plan(fdir):
    spec = fdir / "spec.md"
    body = section(read_lines(spec), SPEC_TITLE) if spec.is_file() else None
    if body is None:
        return [], [f"spec has no `## {SPEC_TITLE}` section (written without this "
                    "preset's specify layer); nothing to hold the plan to"]
    if declared_none(body):
        return [], ["spec declares no user-facing actions; no button system required"]
    plan = section(read_lines(fdir / "plan.md"), PLAN_TITLE)
    if plan is None:
        return [f"missing section in plan.md: `## {PLAN_TITLE}`\n{PLAN_SHAPE}"], []
    problems = []
    for name in PLAN_MARKERS:
        content = marker(plan, name)
        if content is None:
            problems.append(f"`## {PLAN_TITLE}` lacks `**{name}:**`")
        elif not content.strip():
            problems.append(f"`**{name}:**` is empty")
        elif name == "Touch targets":
            for a, b in TARGET_SIZE.findall(content):
                if min(int(a), int(b)) < MIN_TARGET:
                    problems.append(f"touch target {a}×{b} is under {MIN_TARGET}×{MIN_TARGET}")
    return problems, []


def error_text(e):
    """The reason text the checker has always printed (Node's wording)."""
    if isinstance(e, UnicodeDecodeError):
        return "The encoded data was not valid for encoding utf-8"
    code = errno.errorcode.get(e.errno or 0, "")
    if code and e.filename is not None:
        reason = NODE_REASONS.get(code, (e.strerror or "").lower())
        return f"{code}: {reason}, open '{e.filename}'"
    return str(e)


def usage():
    print("usage: check-buttons.py spec <spec.md> | plan <feature-dir>", file=sys.stderr)
    sys.exit(2)


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    # A digit run of any length is a number, never a crash.
    sys.set_int_max_str_digits(0)
    # Arguments are read as UTF-8 with U+FFFD for undecodable bytes, as they
    # always were, and that string is the path checked from then on.
    argv = [os.fsencode(a).decode("utf-8", errors="replace") for a in sys.argv]
    mode = argv[1] if len(argv) > 1 else ""
    target_arg = argv[2] if len(argv) > 2 else ""
    if mode == "spec":
        if not os.path.isfile(target_arg):
            print(f"error: not a file: {target_arg}", file=sys.stderr)
            usage()
    elif mode == "plan":
        if not os.path.isfile(f"{target_arg}/plan.md"):
            print(f"error: no plan.md in: {target_arg}", file=sys.stderr)
            usage()
    else:
        usage()
    target = pathlib.Path(target_arg)

    try:
        problems, notes = (check_spec if mode == "spec" else check_plan)(target)
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: cannot check {target} ({error_text(e)})", file=sys.stderr)
        sys.exit(1)
    if problems:
        print(f"error: {target} breaks the button-design rules", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        sys.exit(1)
    for note in notes:
        print(f"button-design: note: {note}")
    print(f"button-design: {mode} check passed.")


if __name__ == "__main__":
    main()
