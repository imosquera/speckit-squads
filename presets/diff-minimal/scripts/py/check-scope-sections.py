#!/usr/bin/env python3
# diff-minimal preset: check-scope-sections.py
# Asserts spec.md carries the two sections the minimum-diff mandate adds, and
# that they say something: `## Corrections to the issue as filed` (non-empty or
# "None.") and `## Scope discipline` (a `MUST NOT touch:` list or "None.").
# Read-only.
#
# Usage: check-scope-sections.py <spec.md>
# Exit:  0 both populated   1 a section missing or empty   2 bad usage
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import pathlib
import sys

# Importing scope_common must not leave __pycache__/ inside .specify/, which
# consumers commit.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scope_common import (  # noqa: E402
    CORRECTIONS_TITLE,
    MUST_NOT_MARKER,
    NONE_ANSWER,
    SCOPE_TITLE,
    has_content,
    must_not_paths,
    read_lines,
    section,
)


def main(argv):
    arg = argv[1] if len(argv) > 1 else ""
    if not arg:
        print("error: spec.md path required", file=sys.stderr)
        print("usage: check-scope-sections.py <spec.md>", file=sys.stderr)
        return 2
    if not os.path.isfile(arg):
        print(f"error: not a file: {arg}", file=sys.stderr)
        return 2

    spec = pathlib.Path(arg)
    lines = read_lines(spec)
    problems = []

    corrections = section(lines, CORRECTIONS_TITLE)
    if corrections is None:
        problems.append(
            "missing section: `## Corrections to the issue as filed`\n"
            "  Every file and precondition the issue asserts is a hypothesis. Record\n"
            "  which ones you re-derived against main and dropped, and why — or write\n"
            "  `None.` if the issue was right in every particular."
        )
    elif not has_content(corrections):
        problems.append(
            "empty section: `## Corrections to the issue as filed`\n"
            "  Write the corrections, or `None.` if there were none."
        )

    scope = section(lines, SCOPE_TITLE)
    if scope is None:
        problems.append(
            "missing section: `## Scope discipline`\n"
            "  This section is the contract /speckit-plan and the review passes are\n"
            "  held to. Expected shape:\n"
            "\n"
            "    ## Scope discipline\n"
            "\n"
            "    **MUST NOT touch:**\n"
            "\n"
            "    - `infra/**` — no Terraform apply behind this change\n"
            "    - `firestore.rules` — the read runs on the Admin SDK, which never consults rules\n"
        )
    elif not has_content(scope):
        problems.append(
            "empty section: `## Scope discipline`\n"
            "  List what MUST NOT be touched, or state `None.` explicitly."
        )
    else:
        text = "\n".join(scope)
        declared_none = any(NONE_ANSWER.match(line) for line in scope if line.strip())
        if not MUST_NOT_MARKER.search(text) and not declared_none:
            problems.append(
                "`## Scope discipline` has no `MUST NOT touch:` list\n"
                "  The list is the machine-checkable half — without it nothing downstream\n"
                "  can be held to this section. Add the list, or state `None.`"
            )
        elif MUST_NOT_MARKER.search(text) and not must_not_paths(lines) and not declared_none:
            problems.append(
                "`## Scope discipline` declares `MUST NOT touch:` but lists no paths\n"
                "  Each entry must be a bullet naming a path or glob in backticks,\n"
                "  e.g. ``- `infra/**` — no Terraform apply behind this change``."
            )

    if problems:
        print(f"error: {spec} does not satisfy the minimum-diff mandate", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    paths = must_not_paths(lines)
    if paths:
        print(f"diff-minimal: scope sections present; {len(paths)} path(s) held out of scope:")
        for p in paths:
            print(f"  - {p}")
    else:
        print("diff-minimal: scope sections present (nothing held out of scope).")
    return 0


if __name__ == "__main__":
    # bun writes UTF-8 whatever the locale; so must we ("—" in every message).
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8", errors="replace")
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # match it, so an echoed argument reads (and is looked up) the same.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    sys.exit(main(sys.argv))
