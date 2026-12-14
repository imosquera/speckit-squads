#!/usr/bin/env python3
# button-design-ios preset: check-buttons.py
# Deterministic half of the iOS button-design rules.
# Read-only: never edits a file.
#
# This layer owns `## iOS Actions & Buttons` (spec) and `## iOS Button System`
# (plan) and nothing else, so it coexists with the web `button-design` preset,
# which owns `## Actions & Buttons` and `## Button System`. Headings match
# exactly, so neither checker reads the other's section.
#
# Migration: a spec/plan written by button-design-ios <= 1.1.0 used the web
# headings. When the iOS heading is absent AND the web preset is not installed
# (no `.specify/presets/button-design/` in the nearest ancestor `.specify/`),
# the old heading is checked as the iOS section, with a note to rename it.
# With the web preset installed the old heading is the web layer's, never ours.
#
#   spec <spec.md>       `## iOS Actions & Buttons` exists and is either `None.` or a
#                        SwiftUI action table where: control is Button |
#                        NavigationLink | Link; a Button has a style
#                        (borderedProminent|bordered|borderless|plain|automatic);
#                        role is — | destructive | cancel, and links take none;
#                        each screen has at most one `.borderedProminent`;
#                        placement is filled in, and toolbar confirmation /
#                        cancellation slots don't hold the wrong role; labels
#                        are 1–3 words and not generic; destructive actions use
#                        `role: .destructive`, name their object, and carry a
#                        confirmationDialog/alert/undo/type-to-confirm safeguard.
#   plan <feature-dir>   when the spec declares actions, plan.md has a
#                        `## iOS Button System` with all six markers populated, no
#                        hit target under 44×44pt, and Accessibility covering
#                        Dynamic Type. A `hover` state is a note (iPad pointer
#                        only), never a failure.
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

# The whitespace set of the `\s` these two patterns were first written with
# (ECMAScript's, not Python's): kept so `dynamic<sep>type` and `role:<sep>`
# accept exactly what they always did.
JS_WS = "\t\n\v\f\r    -     　﻿"

SPEC_TITLE = "iOS Actions & Buttons"
PLAN_TITLE = "iOS Button System"
# Headings button-design-ios <= 1.1.0 wrote; now the web preset's.
LEGACY_SPEC_TITLE = "Actions & Buttons"
LEGACY_PLAN_TITLE = "Button System"
PLAN_MARKERS = ("Component", "Styles & tint", "States & feedback", "Hit targets", "Accessibility", "Placement")
GENERIC = {"ok", "okay", "yes", "no", "submit", "confirm", "click", "click here", "here", "go", "press"}
# First word that makes a button destructive. `cancel` only counts with an
# object (`Cancel Subscription`): a bare `Cancel` is the ordinary dismiss button.
DESTRUCTIVE = {"delete", "remove", "erase", "destroy", "discard", "revoke", "purge", "wipe", "terminate"}
SAFEGUARD = re.compile(r"confirm|alert|undo|type", re.I)
CONTROLS = {"button", "navigationlink", "link"}
LINKS = {"navigationlink", "link"}
STYLES = {"borderedprominent", "bordered", "borderless", "plain", "automatic"}
PROMINENT = "borderedprominent"
ROLES = {"destructive", "cancel"}
DYNAMIC_TYPE = re.compile(f"dynamic[{JS_WS}-]*type", re.I)
ROLE_PREFIX = re.compile(f"^role:[{JS_WS}.]*")
HOVER = re.compile(r"hover", re.I)
# Placements where the system, not `.borderedProminent`, carries the emphasis.
SYSTEM_SLOT = re.compile(r"toolbar|action|dialog|alert|swipe|context|menu", re.I)
TARGET_SIZE = re.compile(r"(\d+)\s*(?:px|pt|dp)?\s*[x×]\s*(\d+)")
MIN_TARGET = 44
DASH = {"", "-", "—", "–", "n/a"}
MARKER = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*]+?):\*\*\s*([^\n]*)$")

SPEC_SHAPE = """  Expected shape (or `None — no user-facing iOS UI.` under the heading):

    ## iOS Actions & Buttons

    | Screen | Label | Control | Style | Role | Placement | Safeguard |
    |---|---|---|---|---|---|---|
    | Export sheet | Export | Button | automatic | — | toolbar .confirmationAction | — |
    | Export sheet | Cancel | Button | automatic | cancel | toolbar .cancellationAction | — |
    | Settings | Save Changes | Button | borderedProminent | — | bottom bar | — |
    | Settings | Delete Account | Button | bordered | destructive | inline | confirmationDialog |
    | Settings | Privacy Policy | Link | — | — | inline | — |"""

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


def web_preset_installed(start):
    """True when the nearest ancestor `.specify/` has the web preset installed.
    No `.specify/` at all reads as "not installed"."""
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, ".specify")):
            return os.path.exists(os.path.join(d, ".specify", "presets", "button-design"))
        up = os.path.dirname(d)
        if up == d:
            return False
        d = up


def own_section(lines, title, legacy_title, d):
    """The iOS section's body, falling back to the pre-1.2 heading only when the
    web preset can't own it. `legacy` is set when the fallback was used."""
    body = section(lines, title)
    if body is not None or web_preset_installed(d):
        return body, False
    old = section(lines, legacy_title)
    return old, old is not None


def legacy_note(file, legacy_title, title):
    return (f"{file} uses the pre-1.2 heading `## {legacy_title}`; rename it to `## {title}` "
            "(accepted because the web button-design preset is not installed)")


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


COLUMNS = ("screen", "label", "control", "style", "role", "placement", "safeguard")


def norm(v):
    # `.borderedProminent` / `role: .destructive` / `Button` all normalise to a
    # bare lowercase word, so authors can write the SwiftUI spelling or not.
    return v.strip("`").strip(".").lower()


def check_spec(spec):
    body, legacy = own_section(read_lines(spec), SPEC_TITLE, LEGACY_SPEC_TITLE,
                               os.path.dirname(str(spec)))
    if body is None:
        return [f"missing section: `## {SPEC_TITLE}`\n{SPEC_SHAPE}"], []
    lead = [legacy_note("spec.md", LEGACY_SPEC_TITLE, SPEC_TITLE)] if legacy else []
    if declared_none(body):
        return [], [*lead, "spec declares no user-facing iOS actions"]
    header, rows = table(body)
    if header is None or not rows:
        return [f"`## {SPEC_TITLE}` has no action table\n{SPEC_SHAPE}"], []
    idx = {w: next((i for i, h in enumerate(header) if w in h), None) for w in COLUMNS}
    missing = [w for w, i in idx.items() if i is None]
    if missing:
        return [f"action table lacks column(s): {', '.join(missing)}\n{SPEC_SHAPE}"], []

    problems, notes = [], list(lead)
    primaries, button_screens = {}, []
    for n, r in enumerate(rows, 1):
        def get(w):
            return r[idx[w]].strip() if idx[w] < len(r) else ""
        screen = get("screen")
        label = get("label").strip("`*\"' ")
        control = norm(get("control"))
        style = norm(get("style"))
        role_raw = ROLE_PREFIX.sub("", norm(get("role")), count=1)
        role = "" if role_raw in DASH else role_raw
        placement = get("placement")
        words = label.split()
        where = f"row {n} ({screen or '?'} / {label or '?'})"

        if control not in CONTROLS:
            problems.append(f"{where}: control must be `Button`, `NavigationLink`, or `Link`, "
                            f"got `{get('control')}`")
            continue
        if label.lower().rstrip(".!") in GENERIC:
            problems.append(f"{where}: generic label; say what happens next (`Export Report`, not `OK`)")
        if placement.lower() in DASH:
            problems.append(f"{where}: placement is empty; name the toolbar slot (`.primaryAction`, "
                            "`.confirmationAction`, `.cancellationAction`), `bottom bar`, `inline`, "
                            "`dialog`, or `swipe action`")
        if control in LINKS:
            if role != "":
                problems.append(f"{where}: links navigate and take no button role; use `—`, "
                                "or make it a `Button`")
            if style == PROMINENT:
                problems.append(f"{where}: `.borderedProminent` marks the screen's one primary action; "
                                "a link navigates, make it a `Button` or restyle it")
            continue
        if style not in STYLES:
            problems.append(f"{where}: Button style must be borderedProminent|bordered|borderless|plain|"
                            f"automatic, got `{get('style')}`")
            continue
        if role != "" and role not in ROLES:
            problems.append(f"{where}: role must be `—`, `destructive`, or `cancel`, got `{get('role')}`")
            continue
        if not SYSTEM_SLOT.search(placement):
            button_screens.append(screen)
        if style == PROMINENT:
            primaries[screen] = primaries.get(screen, 0) + 1
        if not 1 <= len(words) <= 3:
            problems.append(f"{where}: button labels are 1–3 words, got {len(words)}")
        slot = placement.lower()
        if "confirmationaction" in slot and role != "":
            problems.append(f"{where}: `.confirmationAction` holds the affirmative step; "
                            f"a `{role}` role belongs elsewhere")
        if "cancellationaction" in slot and role == "destructive":
            problems.append(f"{where}: `.cancellationAction` dismisses without side effects; "
                            "move the destructive action out of it")
        verb = words[0].lower() if words else ""
        destructive_label = verb in DESTRUCTIVE or (verb == "cancel" and len(words) > 1)
        if destructive_label and role != "destructive":
            problems.append(f"{where}: destructive label needs `role: .destructive` "
                            "(system red, VoiceOver announces it)")
        if destructive_label or role == "destructive":
            if len(words) < 2:
                problems.append(f"{where}: destructive label must name what it destroys "
                                "(`Delete Account`, not `Delete`)")
            if not SAFEGUARD.search(get("safeguard")):
                problems.append(f"{where}: destructive action needs a safeguard: `confirmationDialog`, "
                                "`alert`, `type-to-confirm`, or `undo` (e.g. swipe-to-delete + undo)")

    for screen, count in primaries.items():
        if count > 1:
            problems.append(f"screen `{screen}`: {count} `.borderedProminent` buttons; exactly one "
                            "action is the next step, demote the rest to `.bordered` or `.borderless`")
    for screen in dict.fromkeys(button_screens):
        if screen not in primaries:
            notes.append(f"screen `{screen}` has in-content buttons but no `.borderedProminent`; "
                         "fine for a secondary panel, suspicious for a task")
    return problems, notes


def marker(body, name):
    """Text after `**<name>:**` up to the next plan marker or heading, or None."""
    for i, line in enumerate(body):
        m = MARKER.match(line)
        if m and m.group(1).strip().lower() == name.lower():
            parts = [m.group(2)]
            for nxt in body[i + 1:]:
                nm = MARKER.match(nxt)
                # Only the six plan markers end a block; a nested `**Primary:**`
                # bullet under Styles & tint is content, not a boundary.
                if (nm and nm.group(1).strip() in PLAN_MARKERS) or re.match(r"^#{1,6}\s", nxt):
                    break
                parts.append(nxt)
            return "\n".join(parts)
    return None


def check_plan(fdir):
    spec = fdir / "spec.md"
    if spec.is_file():
        body, legacy = own_section(read_lines(spec), SPEC_TITLE, LEGACY_SPEC_TITLE, str(fdir))
    else:
        body, legacy = None, False
    if body is None:
        return [], [f"spec has no `## {SPEC_TITLE}` section (written without this "
                    "preset's specify layer); nothing to hold the plan to"]
    notes = [legacy_note("spec.md", LEGACY_SPEC_TITLE, SPEC_TITLE)] if legacy else []
    if declared_none(body):
        return [], [*notes, "spec declares no user-facing iOS actions; no iOS button system required"]
    plan, plan_legacy = own_section(read_lines(fdir / "plan.md"), PLAN_TITLE, LEGACY_PLAN_TITLE, str(fdir))
    if plan is None:
        return [f"missing section in plan.md: `## {PLAN_TITLE}`\n{PLAN_SHAPE}"], []
    if plan_legacy:
        notes.append(legacy_note("plan.md", LEGACY_PLAN_TITLE, PLAN_TITLE))
    problems = []
    for name in PLAN_MARKERS:
        content = marker(plan, name)
        if content is None:
            problems.append(f"`## {PLAN_TITLE}` lacks `**{name}:**`")
        elif not content.strip():
            problems.append(f"`**{name}:**` is empty")
        elif name == "Accessibility" and not DYNAMIC_TYPE.search(content):
            problems.append("`**Accessibility:**` must say how buttons scale with Dynamic Type")
        elif name == "States & feedback" and HOVER.search(content):
            notes.append("`**States & feedback:**` mentions hover; iPhone has no hover, "
                         "keep it only for iPad pointer support")
        elif name == "Hit targets":
            for a, b in TARGET_SIZE.findall(content):
                if min(int(a), int(b)) < MIN_TARGET:
                    problems.append(f"hit target {a}×{b} is under {MIN_TARGET}×{MIN_TARGET}pt")
    return problems, notes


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
        print(f"error: {target} breaks the button-design-ios rules", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        sys.exit(1)
    for note in notes:
        print(f"button-design-ios: note: {note}")
    print(f"button-design-ios: {mode} check passed.")


if __name__ == "__main__":
    main()
