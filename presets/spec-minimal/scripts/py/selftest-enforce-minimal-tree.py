#!/usr/bin/env python3
# spec-minimal preset: selftest-enforce-minimal-tree.py
# Self-contained test for enforce-minimal-tree.py. No test framework required.
# Every case asserts exit code AND on-disk state AND plan.md content: this
# script deletes files, so "it exited 0" is not evidence of anything.
#
# Usage: python3 presets/spec-minimal/scripts/py/selftest-enforce-minimal-tree.py

import atexit
import os
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

ENFORCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "enforce-minimal-tree.py")
if not os.path.exists(ENFORCE):
    print(f"error: not found: {ENFORCE}", file=sys.stderr)
    sys.exit(2)

WORK = tempfile.mkdtemp(prefix="selftest-spec-minimal-")


# Cases deliberately create unreadable/unwritable dirs; loosen before deleting.
def _cleanup():
    subprocess.run(["chmod", "-R", "u+rwx", WORK], capture_output=True)
    shutil.rmtree(WORK, ignore_errors=True)


atexit.register(_cleanup)

failures = 0
CASE = ""


def start(name):
    global CASE
    CASE = name


def ok():
    print(f"PASS: {CASE}")


def fail(why):
    global failures
    print(f"FAIL: {CASE} — {why}")
    failures += 1


# Built by concatenation so this file never contains a literal sentinel.
def b_sent(n):
    return "<!-- BEGIN: spec-minimal inlined " + n + " -->"


def e_sent(n):
    return "<!-- END: spec-minimal inlined " + n + " -->"


# Byte-oriented fixed-string checks, like `LC_ALL=C grep -F`.
def _bytes(f):
    try:
        with open(f, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def has(needle, f):
    b = _bytes(f)
    return b is not None and needle.encode("utf-8") in b


# grep -c: number of matching lines
def count(needle, f):
    b = _bytes(f)
    if b is None:
        return 0
    n = needle.encode("utf-8")
    return sum(1 for l in b.split(b"\n") if n in l)


def cat(f):
    with open(f, encoding="utf-8", newline="") as fh:
        return fh.read()


def write(f, text):
    with open(f, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def exists(p):
    return os.path.lexists(p)


def is_link(p):
    return os.path.islink(p)


def is_dir(p):
    return os.path.isdir(p)


def is_file(p):
    return os.path.isfile(p)


def ls(d):
    return "\n".join(sorted(os.listdir(d)))


# Bash glob `*a*b*`: the parts appear in order.
def glob(s, *parts):
    i = 0
    for p in parts:
        j = s.find(p, i)
        if j < 0:
            return False
        i = j + len(p)
    return True


def mkfeature(name):
    d = os.path.join(WORK, name)
    os.makedirs(d, exist_ok=True)
    write(os.path.join(d, "spec.md"), "# Spec\n\nsome spec\n")
    write(os.path.join(d, "plan.md"), "# Plan\n\nsome plan\n")
    write(os.path.join(d, "tasks.md"), "# Tasks\n\n- T001\n")
    return d


RC, OUT, ERR = 0, "", ""


# $(...) strips trailing newlines; keep that so the shape checks match.
def run(d=None, env=None):
    global RC, OUT, ERR
    p = subprocess.run(
        [sys.executable, ENFORCE] + ([] if d is None else [d]),
        capture_output=True,
        env={**os.environ, **(env or {})},
    )
    RC = p.returncode
    OUT = p.stdout.decode("utf-8", "replace").rstrip("\n")
    ERR = p.stderr.decode("utf-8", "replace").rstrip("\n")


J = os.path.join

# ---------------------------------------------------------------- case 1
start("clean tree => exit 0, nothing changed, stderr empty")
d = mkfeature("clean")
before = ls(d)
plan_before = cat(J(d, "plan.md"))
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif ls(d) != before: fail("tree changed")
elif cat(J(d, "plan.md")) != plan_before: fail("plan.md changed")
elif ERR != "": fail(f"expected empty stderr, got: {ERR}")
elif not OUT.startswith("ok:"): fail(f"expected an 'ok:' line, got: {OUT}")
else: ok()

# ---------------------------------------------------------------- case 2
start("data-model.md with content => inlined + removed")
d = mkfeature("data-model")
plan = J(d, "plan.md")
write(J(d, "data-model.md"), "# Data Model\n\nWe picked sqlite because it is boring.\n")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md still on disk")
elif not has(b_sent("data-model.md"), plan): fail("BEGIN sentinel missing from plan.md")
elif not has(e_sent("data-model.md"), plan): fail("END sentinel missing from plan.md")
elif not has("## Inlined from data-model.md", plan): fail("heading missing from plan.md")
elif not has("boring", plan): fail("data-model content missing from plan.md")
elif not has("some plan", plan): fail("original plan.md content lost")
else: ok()

# ---------------------------------------------------------------- case 3
start("contracts/ dir with two nested files => both inlined with ### headings")
d = mkfeature("contracts")
plan = J(d, "plan.md")
os.makedirs(J(d, "contracts/api"), exist_ok=True)
write(J(d, "contracts/api/openapi.yml"), "openapi: 3.0.0\n")
write(J(d, "contracts/events.json"), '{"kind": "event"}\n')
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "contracts")): fail("contracts/ still on disk")
elif not has("### api/openapi.yml", plan): fail("'### api/openapi.yml' heading missing")
elif not has("### events.json", plan): fail("'### events.json' heading missing")
elif not has("openapi: 3.0.0", plan): fail("openapi.yml content missing")
elif not has('"kind": "event"', plan): fail("events.json content missing")
else: ok()

# ---------------------------------------------------------------- case 4
start("idempotence: re-running over the same artifact is byte-identical")
d = mkfeature("idempotent")
plan = J(d, "plan.md")
write(J(d, "data-model.md"), "# Data Model\n\nround one\n")
run(d)
first = cat(plan)
# Same artifact again: the block must be replaced, not duplicated.
write(J(d, "data-model.md"), "# Data Model\n\nround one\n")
run(d)
second = cat(plan)
n = count(b_sent("data-model.md"), plan)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif first != second: fail("plan.md differs between runs")
elif n != 1: fail(f"expected exactly 1 sentinel block, found {n}")
else: ok()

# ---------------------------------------------------------------- case 5
start("unknown entry => exit 0, warning on stderr, entry kept")
d = mkfeature("unknown")
os.mkdir(J(d, "notes"))
write(J(d, "notes/scratch.md"), "- [ ] item\n")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif not is_dir(J(d, "notes")): fail("notes/ was removed")
elif not glob(ERR, "warning:", "notes"): fail(f"expected a warning about notes on stderr, got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 6
start("forbidden artifact + missing plan.md => plan.md created, artifact rehomed, exit 0")
d = mkfeature("noplan")
plan = J(d, "plan.md")
os.remove(plan)
write(J(d, "data-model.md"), "# Data Model\n\nirreplaceable\n")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif not is_file(plan): fail("plan.md was not created")
elif exists(J(d, "data-model.md")): fail("data-model.md still on disk (acceptance: never left behind)")
elif not has("irreplaceable", plan): fail("data-model content was not rehomed into the new plan.md")
elif not has("# Implementation Plan", plan): fail("created plan.md is missing its header")
elif not glob(OUT, "created:", "plan.md"): fail(f"expected a 'created:' line for plan.md, got: {OUT}")
else: ok()

# ---------------------------------------------------------------- case 7
start("missing arg => exit 2")
run()
if RC != 2: fail(f"expected exit 2, got {RC}")
elif not ERR.startswith("error:"): fail(f"expected an 'error:' line on stderr, got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 7b
# Validation the deleted bash wrapper used to do.
start("not a directory => exit 2")
run(J(WORK, "does-not-exist"))
if RC != 2: fail(f"expected exit 2, got {RC}")
elif not ERR.startswith("error: not a directory:"): fail(f"expected 'error: not a directory:', got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 8
start("empty forbidden artifact => removed, no empty section appended")
d = mkfeature("empty")
write(J(d, "data-model.md"), "")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md still on disk")
elif has("spec-minimal inlined data-model.md", J(d, "plan.md")): fail("an empty sentinel block was appended")
elif not glob(OUT, "removed:", "data-model.md"): fail(f"expected a 'removed:' line for data-model.md, got: {OUT}")
else: ok()

# ---------------------------------------------------------------- case 9
start("paths with spaces are handled")
d = mkfeature("feature with spaces")
plan = J(d, "plan.md")
os.makedirs(J(d, "contracts/sub dir"), exist_ok=True)
write(J(d, "contracts/sub dir/a file.yml"), "spaced contract\n")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "contracts")): fail("contracts/ still on disk")
elif not has("### sub dir/a file.yml", plan): fail("'### sub dir/a file.yml' heading missing")
elif not has("spaced contract", plan): fail("content missing")
else: ok()

# ---------------------------------------------------------------- case 10 (C2a)
start("C2a: inlined content quoting a foreign BEGIN sentinel must not truncate plan.md")
d = mkfeature("sentinel-truncate")
plan = J(d, "plan.md")


def mk_c2a():
    write(J(d, "data-model.md"),
          f"# Data Model\n\nQuoting a sentinel, as this preset README does:\n\n{b_sent('contracts')}\n\nDMTAIL\n")
    os.makedirs(J(d, "contracts"), exist_ok=True)
    write(J(d, "contracts/api.yml"), "openapi: 3.0.0\n")


mk_c2a(); run(d)
mk_c2a(); run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")) or exists(J(d, "contracts")): fail("forbidden artifact left on disk")
elif not has("DMTAIL", plan): fail("data-model block was truncated — DMTAIL lost")
elif not has("openapi", plan): fail("contracts content lost")
elif not has("some plan", plan): fail("original plan.md content lost")
elif count(b_sent("data-model.md"), plan) != 1:
    fail(f"expected exactly 1 data-model.md BEGIN, found {count(b_sent('data-model.md'), plan)}")
elif count(e_sent("data-model.md"), plan) != 1: fail("expected exactly 1 data-model.md END")
elif count(b_sent("contracts"), plan) != 1:
    fail(f"expected exactly 1 contracts BEGIN, found {count(b_sent('contracts'), plan)}")
elif count(e_sent("contracts"), plan) != 1: fail("expected exactly 1 contracts END")
else: ok()

# ---------------------------------------------------------------- case 11 (C2b)
start("C2b: inlined content quoting its own END sentinel must not grow plan.md")
d = mkfeature("sentinel-growth")
plan = J(d, "plan.md")


def mk_c2b():
    write(J(d, "data-model.md"), f"# Data Model\n\nbefore\n\n{e_sent('data-model.md')}\n\nafter\n")


mk_c2b(); run(d); r1 = cat(plan)
mk_c2b(); run(d); r2 = cat(plan)
mk_c2b(); run(d); r3 = cat(plan)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif r1 != r2 or r2 != r3: fail("plan.md is not idempotent across runs (grew or shrank)")
elif count(b_sent("data-model.md"), plan) != 1:
    fail(f"expected exactly 1 BEGIN, found {count(b_sent('data-model.md'), plan)}")
elif count(e_sent("data-model.md"), plan) != 1:
    fail(f"expected exactly 1 END, found {count(e_sent('data-model.md'), plan)}")
elif not has("after", plan): fail("content after the quoted sentinel was lost")
elif not has("some plan", plan): fail("original plan.md content lost")
else: ok()

# ---------------------------------------------------------------- case 12 (C3)
start("C3: orphan BEGIN in plan.md => exit 1, nothing written, nothing removed")
d = mkfeature("orphan-begin")
plan = J(d, "plan.md")
dm = J(d, "data-model.md")
write(plan, f"# Plan\n\nsome plan\n\n{b_sent('data-model.md')}\n\nKEEPME\n")
write(dm, "# Data Model\n\nnew round\n")
plan_before = cat(plan)
dm_before = cat(dm)
run(d)
if RC != 1: fail(f"expected exit 1, got {RC}")
elif not is_file(dm): fail("data-model.md was removed despite the hard error")
elif cat(dm) != dm_before: fail("data-model.md was modified")
elif cat(plan) != plan_before: fail("plan.md was modified despite the hard error (KEEPME at risk)")
elif "unbalanced" not in ERR: fail(f"expected stderr to say 'unbalanced', got: {ERR}")
elif "never closed" not in ERR: fail(f"expected stderr to name the unclosed sentinel, got: {ERR}")
elif "line" not in ERR: fail(f"expected stderr to give a line number, got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 13 (C1a)
start("C1a: read-only plan.md => healed atomically, content never lost, mode preserved")
d = mkfeature("readonly-plan")
plan = J(d, "plan.md")
write(J(d, "data-model.md"), "# Data Model\n\nWe picked sqlite because it is boring.\n")
os.chmod(plan, 0o444)
run(d)
mode = os.stat(plan).st_mode & 0o777
os.chmod(plan, 0o644)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md removed without its content being written")
elif not has("boring", plan): fail("data-model content was NOT written to plan.md (data loss)")
elif not has("some plan", plan): fail("original plan.md content lost")
elif mode != 0o444: fail(f"plan.md permission bits not preserved, got: {mode:o}")
else: ok()

# ---------------------------------------------------------------- case 14 (C1b)
start("C1b: non-UTF-8 locale with non-latin1 content => still healed losslessly")
d = mkfeature("nonutf8-locale")
plan = J(d, "plan.md")
write(J(d, "data-model.md"), "# Data Model\n\nJAPANESEMARKER 天気 café\n")
run(d, {"LC_ALL": "en_US.ISO8859-1"})
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md removed but plan.md write failed")
elif not os.stat(plan).st_size > 0: fail("plan.md was truncated to 0 bytes")
elif not has("JAPANESEMARKER", plan): fail("data-model content missing from plan.md")
elif not has("天気", plan): fail("non-latin1 bytes were mangled or dropped")
elif not has("some plan", plan): fail("original plan.md content lost")
else: ok()

# ---------------------------------------------------------------- case 15 (M1)
start("M1: one artifact removable, one not => exit 1, content safe, state reported exactly")
d = mkfeature("partial-removal")
plan = J(d, "plan.md")
locked = J(d, "contracts/locked")
write(J(d, "data-model.md"), "# Data Model\n\nDMBODY\n")
os.makedirs(locked, exist_ok=True)
write(J(locked, "api.yml"), "LOCKEDCONTRACT\n")
os.chmod(locked, 0o500)
run(d)
try:
    os.chmod(locked, 0o700)
except OSError:
    pass
if RC != 1: fail(f"expected exit 1, got {RC} ({OUT})")
elif exists(J(d, "data-model.md")): fail("data-model.md should have been removed (its removal succeeds)")
elif not is_dir(J(d, "contracts")): fail("contracts/ should still be on disk (its removal fails)")
elif not has("DMBODY", plan): fail("data-model content not inlined before removal")
elif not has("LOCKEDCONTRACT", plan): fail("contracts content not inlined — it is about to be reported as unremovable")
elif not has("some plan", plan): fail("original plan.md content lost")
elif "PARTIALLY HEALED" not in ERR: fail(f"expected stderr to say PARTIALLY HEALED, got: {ERR}")
elif "contracts" not in ERR: fail(f"expected stderr to name contracts, got: {ERR}")
elif "HEALING IMPOSSIBLE" in ERR: fail("stderr wrongly claims nothing was written")
else: ok()

# ---------------------------------------------------------------- case 16 (M2)
start("M2: dangling data-model.md symlink => detected and removed, not reported clean")
d = mkfeature("dangling-symlink")
os.symlink(J(WORK, "does-not-exist-ever"), J(d, "data-model.md"))
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif is_link(J(d, "data-model.md")): fail("dangling data-model.md symlink left on disk")
elif not glob(OUT, "symlink:", "data-model.md"): fail(f"expected a 'symlink:' line for data-model.md, got: {OUT}")
elif not glob(OUT, "removed:", "data-model.md"): fail(f"expected a 'removed:' line for data-model.md, got: {OUT}")
elif glob(ERR, "unknown top-level entry", "data-model.md"): fail(f"data-model.md was misreported as an unknown entry: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 17 (M3)
start("M3: contracts symlink to a dir => link removed, target intact, reported truthfully")
d = mkfeature("contracts-symlink")
target = J(WORK, "contracts-target")
os.makedirs(target, exist_ok=True)
write(J(target, "api.yml"), "TARGETCONTRACT\n")
os.symlink(target, J(d, "contracts"))
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "contracts")): fail("contracts symlink left on disk")
elif not is_file(J(target, "api.yml")): fail("symlink target was destroyed")
elif cat(J(target, "api.yml")) != "TARGETCONTRACT\n": fail("symlink target content was modified")
elif not glob(OUT, "symlink:", "contracts"): fail(f"expected a truthful 'symlink:' line, got: {OUT}")
elif glob(OUT, "empty:", "contracts"): fail(f"contracts was falsely reported as empty, got: {OUT}")
elif "undecodable" in ERR: fail(f"spurious 'undecodable file' warning, got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 18 (L1)
start("L1: unreadable feature dir => clean exit 1, no traceback, nothing removed")
d = mkfeature("unreadable-dir")
dm = J(d, "data-model.md")
write(dm, "# Data Model\n\nSTILLHERE\n")
os.chmod(d, 0o300)
run(d)
os.chmod(d, 0o700)
if RC != 1: fail(f"expected exit 1, got {RC} ({OUT})")
elif "Traceback" in ERR: fail(f"raw traceback leaked to stderr: {ERR}")
elif not ERR.startswith("FAIL:"): fail(f"expected a 'FAIL:' line on stderr, got: {ERR}")
elif "HEALING IMPOSSIBLE" not in ERR: fail(f"expected stderr to state HEALING IMPOSSIBLE, got: {ERR}")
elif not is_file(dm): fail("data-model.md was removed")
elif not has("STILLHERE", dm): fail("data-model.md content changed")
else: ok()

# ---------------------------------------------------------------- case 18b
start("research.md is ALLOWED => kept untouched, no warning")
d = mkfeature("research-allowed")
research = J(d, "research.md")
write(research, "# Research\n\nLIBFINDINGS\n")
plan_before = cat(J(d, "plan.md"))
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif not is_file(research): fail("research.md was removed — it is in the allowed set")
elif not has("LIBFINDINGS", research): fail("research.md content changed")
elif cat(J(d, "plan.md")) != plan_before: fail("plan.md changed — research.md must not be inlined")
elif glob(ERR, "warning:", "research.md"): fail(f"research.md was warned about as unknown, got: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 19 (L2)
start("L2: dotfiles are ignored, not warned about")
d = mkfeature("dotfiles")
write(J(d, ".DS_Store"), "junk")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif ERR != "": fail(f"expected empty stderr, got: {ERR}")
elif not is_file(J(d, ".DS_Store")): fail(".DS_Store was removed")
else: ok()

# ---------------------------------------------------------------- case 20 (L3)
start("L3: pre-existing duplicate blocks for one name converge to a single block")
d = mkfeature("duplicate-blocks")
plan = J(d, "plan.md")
B, E = b_sent("data-model.md"), e_sent("data-model.md")
write(plan,
      "# Plan\n\nsome plan\n\n"
      f"{B}\n## Inlined from data-model.md\n\nSTALEONE\n{E}\n\n"
      f"{B}\n## Inlined from data-model.md\n\nSTALETWO\n{E}\n\nPLANTAIL\n")
write(J(d, "data-model.md"), "# Data Model\n\nFRESHCONTENT\n")
run(d)
n_begin, n_end = count(B, plan), count(E, plan)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md still on disk")
elif n_begin != 1: fail(f"expected exactly 1 BEGIN after healing, found {n_begin}")
elif n_end != 1: fail(f"expected exactly 1 END after healing, found {n_end}")
elif has("STALEONE", plan): fail("stale block 1 survived")
elif has("STALETWO", plan): fail("stale duplicate block 2 survived")
elif not has("FRESHCONTENT", plan): fail("fresh content missing")
elif not has("PLANTAIL", plan): fail("content after the duplicate blocks was lost")
elif not has("some plan", plan): fail("original plan.md content lost")
else: ok()

# ---------------------------------------------------------------- case 21
start("C1b: report text itself must be encodable in a non-UTF-8 locale")
d = mkfeature("nonutf8-report")
write(J(d, "data-model.md"), "")
os.mkdir(J(d, "checklists"))
run(d, {"LC_ALL": "en_US.ISO8859-1"})
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif exists(J(d, "data-model.md")): fail("data-model.md still on disk")
elif not glob(OUT, "empty:", "data-model.md"): fail(f"expected the 'empty:' report line to survive the locale, got: {OUT}")
elif not glob(OUT, "removed:", "data-model.md"): fail(f"expected a 'removed:' line, got: {OUT}")
elif "Error" in ERR: fail(f"reporting raised under a non-UTF-8 locale: {ERR}")
else: ok()

# ---------------------------------------------------------------- case 22
start("checklists/ is allowed => exit 0, no warning, dir left in place")
d = mkfeature("checklists-allowed")
os.mkdir(J(d, "checklists"))
write(J(d, "checklists/requirements.md"), "- [ ] item\n")
run(d)
if RC != 0: fail(f"expected exit 0, got {RC} ({ERR})")
elif not is_file(J(d, "checklists/requirements.md")): fail("checklists/ was removed or emptied")
elif ERR != "": fail(f"expected no warning about checklists, got: {ERR}")
elif has("requirements.md", J(d, "plan.md")): fail("checklists content was folded into plan.md")
else: ok()

print("")
if failures == 0:
    print("all cases passed")
    sys.exit(0)
print(f"{failures} case(s) failed")
sys.exit(1)
