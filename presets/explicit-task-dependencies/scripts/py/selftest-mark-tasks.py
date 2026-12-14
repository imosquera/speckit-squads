#!/usr/bin/env python3
# explicit-task-dependencies preset: selftest-mark-tasks.py — checks mark-tasks.py.
# Usage: python3 presets/explicit-task-dependencies/scripts/py/selftest-mark-tasks.py
import os
import re
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

MARK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mark-tasks.py")
WORK = tempfile.mkdtemp(prefix="selftest-mark-tasks-")
F = os.path.join(WORK, "tasks.md")
BASE = "\n".join([
    "## Phase 1",
    "- [ ] T001 Create structure",
    "- [X] T002 Init project (depends on T001)",
    "- [ ] T003 [P] Lint (depends on T001)",
    "- [ ] T005 [P] Auth (depends on T002, T003)",
    "- [ ] T011 Polish",
    "",
    "## Execution Wave DAG",
    "```text",
    "Wave 1:",
    "  T001  Create structure",
    "  T004  Mentioned only in the DAG",
    "```",
    "",
])

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — {detail}'}")
    if not ok:
        failures += 1


def write(text: str) -> None:
    with open(F, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def run(*ids: str) -> tuple[int, str, str]:
    p = subprocess.run([sys.executable, MARK, F, *ids], capture_output=True, encoding="utf-8", errors="replace")
    with open(F, encoding="utf-8", newline="") as f:
        return p.returncode, p.stdout + p.stderr, f.read()


def ticks(s: str) -> str:
    return ",".join(line.split(" ")[2] for line in s.split("\n") if re.match(r"- \[x\]", line))


try:
    write(BASE)
    rc, out, file = run("T001,T003")
    check("list ticks exactly those ids", rc == 0 and ticks(file) == "T001,T003", f"{rc} {ticks(file)}")
    check("list prints the count", out.startswith("ticked 2"), out)
    check("DAG block untouched", "  T001  Create structure" in file, file)

    write(BASE)
    rc, out, file = run("T001..T011")
    check("range ticks every task in it, skipping gaps", rc == 0 and ticks(file) == "T001,T003,T005,T011", f"{rc} {ticks(file)}")
    check("range reports already-done tasks", "(1 already done)" in out, out)
    check("[X] left as written", "- [X] T002" in file, file)

    write(BASE)
    rc, out, file = run("t005", "T001")
    check("lowercase ids and separate args accepted", rc == 0 and ticks(file) == "T001,T005", f"{rc} {ticks(file)}")

    write(BASE)
    rc, out, file = run("T001,T004")
    check("unknown id (DAG-only) exits 1", rc == 1 and "T004" in out, f"{rc} {out}")
    check("unknown id writes nothing", file == BASE)
    rc, out, file = run("T001..T009")
    check("range with missing end exits 1", rc == 1 and file == BASE, f"{rc} {out}")

    rc, out, file = run("T005..T001")
    check("reversed range is a usage error", rc == 2 and file == BASE, f"{rc} {out}")
    rc, out, file = run("- [ ] T001")
    check("non-id token is a usage error", rc == 2 and file == BASE, f"{rc} {out}")
    rc, out, file = run()
    check("no ids is a usage error", rc == 2, f"{rc}")
finally:
    shutil.rmtree(WORK, ignore_errors=True)
print(f"mark-tasks selftest: {failures} FAILED" if failures else "mark-tasks selftest: ok")
sys.exit(1 if failures else 0)
