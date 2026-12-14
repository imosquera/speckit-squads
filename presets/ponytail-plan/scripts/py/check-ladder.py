#!/usr/bin/env python3
# ponytail-plan preset: check-ladder.py
# Mechanical gate for plan.md's `## Ladder` section: present outside fences;
# a `None — …` line or a table with Kind and Rung columns and >=1 row; Kind in
# file/abstraction/dependency/config; Rung a single integer 1-7; a rung-7
# dependency needs a populated `**Dependency justification:**` line in the
# section. Whether a rung was honestly climbed is the prompt's job, not ours.
#
# Usage: check-ladder.py <plan.md | feature-dir>
# Exit:  0 pass   1 violations (file:line on stderr)   2 bad usage or no plan.md
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import re
import sys

JUST = "**Dependency justification:**"


def trim(s: str) -> str:
    """Space/tab only, as the awk original trimmed."""
    return s.strip(" \t")


def bare(s: str) -> str:
    return trim(re.sub(r"[*`]", "", trim(s))).lower()


def cells_of(line: str) -> list[str]:
    inner = re.sub(r"\|$", "", re.sub(r"^\|", "", trim(line)))
    return [] if inner == "" else [trim(c) for c in inner.split("|")]


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: check-ladder.py <plan.md | feature-dir>", file=sys.stderr)
        return 2
    plan = sys.argv[1]
    if os.path.isdir(plan):
        plan = re.sub(r"/$", "", plan) + "/plan.md"
    if not os.path.isfile(plan):
        print(f"error: no such file: {plan}", file=sys.stderr)
        return 2

    bad = False

    def err(n: int, msg: str) -> None:
        nonlocal bad
        print(f"{plan}:{n}: {msg}", file=sys.stderr)
        bad = True

    found = insec = infence = none = hdr = just = want_cont = False
    rows = kcol = rcol = depline = secline = 0

    with open(plan, encoding="utf-8", errors="replace", newline="") as f:
        lines = f.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for i, line in enumerate(lines):
        nr = i + 1
        if re.match(r"[ \t]*(```|~~~)", line):
            infence = not infence
            continue
        if infence:
            continue
        h = re.match(r"(#+)[ \t]", line)
        if h:
            level = len(h.group(1))
            title = bare(line[h.end():])
            if insec and level <= 2:
                insec = False
            if not found and level == 2 and re.match(r"ladder([^a-z]|\Z)", title):
                found = True
                insec = True
                secline = nr
            want_cont = False
            continue
        if not insec:
            continue

        t = trim(line)
        if want_cont:
            if t != "" and not t.startswith("|") and not t.startswith("**") and not re.fullmatch(r"<[^>]*>", t):
                just = True
            if t != "":
                want_cont = False
        if re.match(r"None[ \t]*(—|--?)[ \t]*[^ \t]", t):
            none = True
            continue
        if t.startswith(JUST):
            rest = trim(t[len(JUST):])
            if rest != "" and not re.fullmatch(r"<[^>]*>", rest):
                just = True
            else:
                want_cont = True
            continue
        if not t.startswith("|"):
            continue

        c = cells_of(t)
        if not hdr:
            hdr = True
            for j, cell in enumerate(c):
                if bare(cell) == "kind":
                    kcol = j + 1
                if bare(cell) == "rung":
                    rcol = j + 1
            if not kcol or not rcol:
                err(nr, "## Ladder table header needs `Kind` and `Rung` columns")
            continue
        if re.fullmatch(r"\|[ \t:|-]+", t):  # separator row
            continue
        rows += 1
        if not kcol or not rcol:
            continue
        kind_cell = c[kcol - 1] if kcol - 1 < len(c) else ""
        rung_cell = c[rcol - 1] if rcol - 1 < len(c) else ""
        kind, rung = bare(kind_cell), bare(rung_cell)
        if not re.fullmatch(r"file|abstraction|dependency|config", kind):
            err(nr, f"Kind must be file, abstraction, dependency, or config (got `{kind_cell}`)")
        if not re.fullmatch(r"[1-7]", rung):
            err(nr, f"Rung must be a single integer 1-7 (got `{rung_cell}`)")
        elif kind == "dependency" and rung == "7" and not depline:
            depline = nr

    if not found:
        err(1, "missing `## Ladder` section")
    elif rows == 0 and not none:
        err(secline, "## Ladder has no table rows and no `None — extends existing code only.` line")
    if depline and not just:
        err(depline, "new dependency (rung 7) without a populated `**Dependency justification:**` line in ## Ladder")
    if bad:
        print("ponytail-plan: fix plan.md and re-run.", file=sys.stderr)
        return 1
    if none and rows == 0:
        print("ponytail-plan: ## Ladder declares no additions.")
    else:
        print(f"ponytail-plan: ## Ladder ok ({rows} item(s)).")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # Python's surrogate escapes crashed every message that echoes an argument.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    sys.exit(main())
