#!/usr/bin/env python3
# spec-minimal preset: strip-spec-sections.py
# Removes the Assumptions, Key Entities, and Success Criteria sections from a
# spec.md, in place. Idempotent. Exit 2 on bad usage.
#
# Section boundary rule: a section starts at its heading line and ends at the
# next heading of the same-or-shallower level, or EOF.
#
# Heading matching tolerates the template's trailing parentheticals, e.g.
# `## Success Criteria *(mandatory)*` — anchoring at `$` silently stripped
# nothing while still reporting success (issue #58).
#
# Usage: strip-spec-sections.py <spec.md>
"""Strip the Assumptions / Key Entities / Success Criteria sections of a spec.md."""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import pathlib
import re
import sys

# (heading_level, name, heading_text_regex) — `.*` absorbs the template's
# `*(mandatory)*` / `*(include if ...)*` suffixes.
TARGETS = [
    (2, "Assumptions", re.compile(r"^##\s+Assumptions\b.*$")),
    (3, "Key Entities", re.compile(r"^###\s+Key Entities\b.*$")),
    (2, "Success Criteria", re.compile(r"^##\s+Success Criteria\b.*$")),
]


def heading_level(line):
    m = re.match(r"^(#{1,6})\s+\S", line)
    return len(m.group(1)) if m else None


def main():
    # Report paths as UTF-8 whatever the locale, so a non-ASCII path can never
    # crash the summary line after the file was already rewritten.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, OSError):
            pass
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # match it, so an echoed argument reads (and is looked up) the same.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if not arg:
        print("error: spec.md path required", file=sys.stderr)
        return 2
    if not os.path.isfile(arg):
        print(f"error: not a file: {arg}", file=sys.stderr)
        return 2
    path = pathlib.Path(arg)

    # Always UTF-8, never the caller's locale; universal-newline read.
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path} as UTF-8 ({exc})", file=sys.stderr)
        return 1
    lines = text.splitlines(keepends=True)

    removed = []
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        for level, name, pat in TARGETS:
            if pat.match(line):
                j = i + 1
                while j < len(lines):
                    lvl = heading_level(lines[j])
                    if lvl is not None and lvl <= level:
                        break
                    j += 1
                i = j
                removed.append(name)
                break
        else:
            out.append(line)
            i += 1

    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(out))

    absent = [name for _, name, _ in TARGETS if name not in removed]
    parts = []
    if removed:
        parts.append("stripped " + " / ".join(removed))
    if absent:
        parts.append("not present: " + " / ".join(absent))
    print("ok: " + "; ".join(parts) + " (%s)" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
