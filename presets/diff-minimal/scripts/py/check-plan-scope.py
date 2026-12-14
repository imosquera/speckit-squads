#!/usr/bin/env python3
# diff-minimal preset: check-plan-scope.py
# Holds the plan to the contract the spec signed: reports every place plan.md /
# tasks.md / quickstart.md / research.md plans work in a path listed under
# spec.md's `MUST NOT touch:`. Reads the artifacts, not a diff (runs at plan
# time). Lines that negate, and sections about scope/non-goals/corrections, are
# ignored: restating the exclusion is the right thing to do.
#
# Usage: check-plan-scope.py <feature-dir>
#        check-plan-scope.py <artifact.md> [<artifact.md> ...]
# An artifact path means its dirname; each feature dir is scanned once.
# Exit:  0 no violation   1 violation (file:line on stderr)
#        2 bad usage (no arg, arg neither dir nor file, or no spec.md)
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import pathlib
import re
import sys
import traceback

# Importing scope_common must not leave __pycache__/ inside .specify/, which
# consumers commit.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scope_common import heading, logical_lines, must_not_paths, path_pattern, read_lines  # noqa: E402

# A line that says "don't touch X" names X on purpose.
NEGATION = re.compile(
    r'must\s+not|do(es)?\s+not\s+(touch|modify|edit|change)|never\s+(touch|modify|edit)'
    r'|out\s+of\s+scope|forbidden|excluded|exclude|no\s+changes?\s+to|not\s+in\s+scope'
    r'|leave\s+(it\s+)?alone|untouched',
    re.I,
)
# A mention a negation introduces earlier on its own line ("No change under
# `infra/**`") restates the exclusion too (issue #141). Only a preceding one
# counts: "edit `infra/main.tf`, behaviour unchanged" is still real work there.
# `untouched`, `must not touch` and `out of scope` already exempt the whole line.
NEGATED_BEFORE = re.compile(r'no\s+changes?|not\s+touched|unchanged', re.I)
# A negation reaches only to the end of its own clause.
CLAUSE_BREAK = re.compile(r';|\.\s')
# Whole sections that exist to restate the exclusions.
EXEMPT_HEADING = re.compile(r'scope|non-goals?|out of scope|corrections|constraints', re.I)


def node_dirname(p):
    """Node's posix path.dirname, which the TS port reports: "x//plan.md" -> "x/"."""
    if not p:
        return "."
    has_root = p[0] == "/"
    end = -1
    matched_slash = True
    for i in range(len(p) - 1, 0, -1):
        if p[i] == "/":
            if not matched_slash:
                end = i
                break
        else:
            matched_slash = False
    if end == -1:
        return "/" if has_root else "."
    if has_root and end == 1:
        return "//"
    return p[:end]


def usage():
    print("usage: check-plan-scope.py <feature-dir>", file=sys.stderr)
    print("       check-plan-scope.py <artifact.md> [<artifact.md> ...]", file=sys.stderr)


def touches(line, pat):
    """True when some mention of `pat` on `line` is not introduced by a negation.

    Every mention must be negated, each within its own clause: "No change under
    `infra/**`; edit `infra/x.tf`" is still real work in infra/. Lazy globs, so
    a greedy `**` cannot swallow the later mention into the first.
    """
    lazy = re.compile(pat.pattern.replace(".*", ".*?").replace("[^/]*", "[^/]*?"), pat.flags)
    for m in lazy.finditer(line):
        clause = CLAUSE_BREAK.split(line[:m.start()])[-1]
        if not NEGATED_BEFORE.search(clause):
            return True
    return False


def check_dir(arg):
    feature = pathlib.Path(arg)
    paths = must_not_paths(read_lines(feature / "spec.md"))
    if not paths:
        print("diff-minimal: spec forbids no paths — nothing to check.")
        return 0

    patterns = [(p, path_pattern(p)) for p in paths]
    violations = []

    for name in ("plan.md", "tasks.md", "quickstart.md", "research.md"):
        path = feature / name
        if not path.is_file():
            continue

        exempt_until = None  # heading level we are exempt beneath, or None
        # Fold wrapped continuations before matching: these artifacts are prose, and
        # a restatement that wraps ("this file MUST NOT be / touched") lost its
        # negation on the physical line carrying the path and was reported as a
        # violation (issue #68). Headings still arrive as their own entries, so the
        # exempt-heading state machine below is unchanged.
        for n, line in logical_lines(read_lines(path)):
            h = heading(line)
            if h:
                level, title = h
                if exempt_until is not None and level <= exempt_until:
                    exempt_until = None
                if EXEMPT_HEADING.search(title):
                    exempt_until = level
                continue
            if exempt_until is not None:
                continue
            if NEGATION.search(line):
                continue
            for listed, pat in patterns:
                if touches(line, pat):
                    # A folded block can be a whole paragraph; keep the report readable.
                    text = line.strip()
                    if len(text) > 200:
                        text = text[:197] + "..."
                    violations.append((name, n, listed, text))
                    break

    if violations:
        print("error: plan artifacts touch paths the spec put out of scope", file=sys.stderr)
        for name, n, listed, text in violations:
            print(f"  {feature}/{name}:{n}: forbidden by `{listed}`", file=sys.stderr)
            print(f"      {text}", file=sys.stderr)
        print(
            "\nEither remove the work from the plan, or — if the path is genuinely required —\n"
            "amend `## Scope discipline` in spec.md and say so on the tracking issue.\n"
            "Never widen the plan quietly.",
            file=sys.stderr,
        )
        return 1

    print(f"diff-minimal: plan artifacts respect all {len(paths)} out-of-scope path(s).")
    return 0


def main(argv):
    args = argv[1:]
    if not args:
        print("error: feature directory or artifact path required", file=sys.stderr)
        usage()
        return 2
    # Dedupe on the physical path, report as the caller spelled it.
    dirs = {}
    for a in args:
        if os.path.isdir(a):
            d = a
        elif os.path.isfile(a):
            d = node_dirname(a)
        else:
            print(f"error: not a directory or file: {a}", file=sys.stderr)
            usage()
            return 2
        if not os.path.isfile(os.path.join(d, "spec.md")):
            print(f"error: no spec.md in {d}", file=sys.stderr)
            return 2
        try:
            canon = os.path.realpath(d, strict=True)
        except OSError:
            print(f"error: cannot resolve: {a}", file=sys.stderr)
            return 2
        dirs.setdefault(canon, d)

    # Last non-zero status wins, as the per-dir bash loop did.
    status = 0
    for d in dirs.values():
        try:
            rc = check_dir(d)
        except Exception:
            traceback.print_exc()
            rc = 1
        if rc != 0:
            status = rc
    return status


if __name__ == "__main__":
    # bun writes UTF-8 whatever the locale; so must we ("—" in every message).
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8", errors="replace")
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # match it, so an echoed argument reads (and is looked up) the same.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    sys.exit(main(sys.argv))
