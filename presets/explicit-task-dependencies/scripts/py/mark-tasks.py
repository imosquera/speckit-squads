#!/usr/bin/env python3
# explicit-task-dependencies preset: mark-tasks.py
# Tick task checkboxes in tasks.md by id. /speckit-implement used to tick them by
# hand with sed/sd, where a pattern starting `- ` is parsed as a flag and one
# replacement in a batch can silently miss (issue #137).
#
# Usage: mark-tasks.py <tasks.md> <ids>
#   ids: comma/space separated, each `T001` or a range `T001..T011` (every task in
#   the file numbered within it; both ends must exist).
# Exit 0 ticked (prints the count), 1 unknown id (nothing written), 2 usage/IO error.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import errno
import os
import re
import sys

USAGE = "usage: mark-tasks.py <tasks.md> <T001,T002|T001..T011>"

# JavaScript's \s (WhiteSpace + LineTerminator), so tokens split as they did in the TS.
JS_WS = "\t\n\v\f\r    -     　﻿"

# Only checkbox lines are tasks; the Execution Wave DAG block mentions ids too.
# `\b` after the digits is JavaScript's ASCII word boundary.
TASK = re.compile(r"^([" + JS_WS + r"]*[-*][" + JS_WS + r"]+\[)([ xX])(\][" + JS_WS + r"]+)(T([0-9]+))(?![A-Za-z0-9_])")


def node_error(e: OSError, path: str) -> str:
    """The message Node/Bun's readFileSync gives, so stderr reads as before."""
    if e.errno == errno.ENOENT:
        return f"ENOENT: no such file or directory, open '{path}'"
    if e.errno == errno.EISDIR:
        return "EISDIR: illegal operation on a directory, read"
    if e.errno == errno.EACCES:
        return f"EACCES: permission denied, open '{path}'"
    return f"{errno.errorcode.get(e.errno or 0, 'EIO')}: {e.strerror}, open '{path}'"


def main() -> int:
    argv = sys.argv[1:]
    file = argv[0] if argv else ""
    rest = argv[1:]
    tokens = [t for t in re.split("[" + JS_WS + ",]+", ",".join(rest)) if t]
    if not file or not tokens:
        print(USAGE, file=sys.stderr)
        return 2

    try:
        with open(file, encoding="utf-8", errors="replace", newline="") as f:
            text = f.read()
    except OSError as e:
        print(f"mark-tasks: cannot read {file}: {node_error(e, file)}", file=sys.stderr)
        return 2

    lines = text.split("\n")
    by_id: dict[str, list[int]] = {}
    num: dict[str, int] = {}
    for i, line in enumerate(lines):
        m = TASK.match(line)
        if not m:
            continue
        tid = m.group(4)
        by_id.setdefault(tid, []).append(i)
        num[tid] = int(m.group(5))

    wanted: dict[str, None] = {}  # insertion-ordered set
    unknown: list[str] = []

    def need(tid: str) -> bool:
        if tid in by_id:
            return True
        unknown.append(tid)
        return False

    for raw in tokens:
        t = raw.upper()
        rng = re.fullmatch(r"(T[0-9]+)\.\.(T[0-9]+)", t)
        if rng:
            lo, hi = rng.group(1), rng.group(2)
            if not all([need(lo), need(hi)]):  # report both ends
                continue
            if num[lo] > num[hi]:
                print(f"mark-tasks: reversed range: {raw}", file=sys.stderr)
                return 2
            for tid, n in num.items():
                if num[lo] <= n <= num[hi]:
                    wanted[tid] = None
        elif re.fullmatch(r"T[0-9]+", t):
            if need(t):
                wanted[t] = None
        else:
            print(f"mark-tasks: not a task id or range: {raw}\n{USAGE}", file=sys.stderr)
            return 2
    if unknown:
        print(f"mark-tasks: no such task in {file}: {', '.join(unknown)} — nothing written", file=sys.stderr)
        return 1

    ticked: list[str] = []
    already = 0
    for tid in wanted:
        for i in by_id[tid]:
            m = TASK.match(lines[i])
            if not m or m.group(2) != " ":
                already += 1
                continue
            lines[i] = m.group(1) + "x" + m.group(3) + m.group(4) + lines[i][m.end():]
            ticked.append(tid)
    if ticked:
        with open(file, "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(lines))
    out = f"ticked {len(ticked)}"
    if already:
        out += f" ({already} already done)"
    if ticked:
        out += f": {' '.join(ticked)}"
    print(out)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # Python's surrogate escapes crashed every message that echoes an argument.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    sys.exit(main())
