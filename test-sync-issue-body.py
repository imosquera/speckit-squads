#!/usr/bin/env python3
# Check the git extension's spec->issue body render: what it renders, what it
# preserves, and that a re-sync is byte-stable (issues #61, #63).
#
# Usage: python3 test-sync-issue-body.py

import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
SYNC = os.path.join(HERE, "extensions/git/scripts/py/sync-issue-body.py")
TMP = tempfile.mkdtemp(prefix="test-sync-issue-body-")
atexit.register(shutil.rmtree, TMP, True)
fail = 0

ORIG_BEGIN = "<!-- speckit:original-report -->"
ORIG_END = "<!-- /speckit:original-report -->"
WB_BEGIN = "<!-- speckit:work-breakdown -->"
WB_END = "<!-- /speckit:work-breakdown -->"


def say(msg: str) -> None:
    print(msg, flush=True)


def err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def contains(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        say(f"  ok: {what} contains '{needle}'")
    else:
        err(f"  FAIL: {what} does not contain '{needle}'")
        err("\n".join(f"        {line}" for line in hay.split("\n")))
        fail = 1


def lacks(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        err(f"  FAIL: {what} unexpectedly contains '{needle}'")
        fail = 1
    else:
        say(f"  ok: {what} omits '{needle}'")


def check(what: str, desc: str, want, got) -> None:
    global fail
    if want == got:
        say(f"  ok: {what} {desc}")
    else:
        err(f"  FAIL: {what} {desc} — expected '{want}', got '{got}'")
        fail = 1


def sync(args: list[str], env: dict | None = None, merge_stderr: bool = False):
    """Runs the script; `out` is a `$(…)` capture (trailing newlines stripped)."""
    r = subprocess.run([sys.executable, SYNC, *args], env={**os.environ, **(env or {})}, capture_output=True)
    out = r.stdout.decode("utf-8", "replace") + (r.stderr.decode("utf-8", "replace") if merge_stderr else "")
    return r.returncode, re.sub(r"\n+\Z", "", out)


def write(path: str, text: str, mode: str = "w") -> None:
    with open(path, mode, encoding="utf-8", newline="") as f:
        f.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


SPEC = os.path.join(TMP, "spec.md")
write(SPEC, """# Feature Specification: Saved Searches

Users can save a search and re-run it later.

## User Scenarios

- A user saves a search from the results page.

## Functional Requirements

- FR-001: the list persists across sessions.

## Success Criteria

- SC-001: 95% of saves complete in under 200ms.

## Clarifications

### Session 2026-09-10

- Q: How many saved searches? -> A: 20.
""")

REPORT = os.path.join(TMP, "report.md")
write(REPORT, """The saved-search list disappears after a reload.

Steps: save a search, reload, list is empty.
Expected: the search is still there.
""")

say("1. render: spec sections in, H1 and Success Criteria out")
rc1, out = sync(["41", SPEC, "--current-body", REPORT, "--dry-run"])
check("render", "exit code", 0, rc1)
contains("render", f"Spec path: {SPEC}", out)
contains("render", "## Functional Requirements", out)
contains("render", "FR-001: the list persists across sessions.", out)
contains("render", "## Clarifications", out)
contains("render", "Generated/updated by /speckit-git-issue", out)
lacks("render", "# Feature Specification: Saved Searches", out)
lacks("render", "## Success Criteria", out)
lacks("render", "SC-001", out)

say("2. first sync preserves the human report below the sentinel")
contains("preserve", ORIG_BEGIN, out)
contains("preserve", ORIG_END, out)
contains("preserve", "The saved-search list disappears after a reload.", out)
contains("preserve", "Expected: the search is still there.", out)
# --include puts a default-omitted section back.
inc = sync(["41", SPEC, "--current-body", REPORT, "--include", "Success Criteria", "--dry-run"])[1]
contains("--include", "SC-001", inc)

say("3. re-sync is byte-stable — the preserved region is not re-wrapped")
SYNCED = os.path.join(TMP, "synced.md")
write(SYNCED, f"{out}\n")
again = sync(["41", SPEC, "--current-body", SYNCED, "--dry-run"])[1]
check("re-sync", "is idempotent", out, again)
check("re-sync", "has exactly one begin sentinel", 1, sum(1 for line in again.split("\n") if ORIG_BEGIN in line))

say("4. an edited spec rewrites only the region above the sentinel")
write(SPEC, read(SPEC).replace("FR-001: the list persists across sessions.", "FR-001: the list syncs across devices.", 1))
edited = sync(["41", SPEC, "--current-body", SYNCED, "--dry-run"])[1]
contains("edited", "FR-001: the list syncs across devices.", edited)
lacks("edited", "FR-001: the list persists across sessions.", edited)
contains("edited", "The saved-search list disappears after a reload.", edited)

STUB_TEXT = "Tracking issue for feature: saved searches\n\nStub created by `/speckit-git-feature`. The full spec body will be filled in by `/speckit-specify`.\n"

say("5. a /speckit-git-feature stub is not preserved as a report")
write(os.path.join(TMP, "stub.md"), STUB_TEXT)
stub = sync(["41", SPEC, "--current-body", os.path.join(TMP, "stub.md"), "--dry-run"])[1]
lacks("stub", ORIG_BEGIN, stub)
lacks("stub", "Stub created by", stub)
contains("stub", "## Functional Requirements", stub)

say("5b. a reporter's edit to a stub survives the first sync")
write(os.path.join(TMP, "stub-edited.md"), f"""{STUB_TEXT}
Repro: save a search, reload the page, the list is empty.
Expected: the saved search is still listed.
""")
rc5b, se = sync(["41", SPEC, "--current-body", os.path.join(TMP, "stub-edited.md"), "--dry-run"])
check("edited stub", "exit code", 0, rc5b)
contains("edited stub", ORIG_BEGIN, se)
contains("edited stub", "Repro: save a search, reload the page, the list is empty.", se)
contains("edited stub", "Expected: the saved search is still listed.", se)
lacks("edited stub", "Stub created by", se)
lacks("edited stub", "Tracking issue for feature:", se)

say("6. the work-breakdown registry survives a body sync, and lands last")
write(
    os.path.join(TMP, "split.md"),
    f"{read(SYNCED)}\n{WB_BEGIN}\n## Work breakdown\n\n- [ ] frontend — mock first, fixtures only: #42\n{WB_END}\n",
)
wb = sync(["41", SPEC, "--current-body", os.path.join(TMP, "split.md"), "--dry-run"])[1]
contains("work-breakdown", "- [ ] frontend — mock first, fixtures only: #42", wb)
check("work-breakdown", "block is last", WB_END, [line for line in wb.split("\n") if line != ""][-1])
wb_lines = wb.split("\n")
end_idx = next((k for k, line in enumerate(wb_lines) if ORIG_END in line), -1)
lacks("work-breakdown", "#42", "\n".join(wb_lines[: end_idx + 1]))

say("7. --body-file supplies the rendered region; preservation is unchanged")
write(os.path.join(TMP, "pre.md"), "A body the caller rendered itself.\n")
pre = sync(["41", "--body-file", os.path.join(TMP, "pre.md"), "--current-body", REPORT, "--dry-run"])[1]
contains("--body-file", "A body the caller rendered itself.", pre)
contains("--body-file", "The saved-search list disappears after a reload.", pre)

say("8. it edits the real issue through gh --body-file, and prints the URL")
os.mkdir(os.path.join(TMP, "bin"))
# gh issue view N --json body|url --jq ... | gh issue edit N --body-file F
GH = os.path.join(TMP, "bin/gh")
write(GH, f"""#!{sys.executable}
import os, shutil, sys
a = sys.argv[1:]
if len(a) > 1 and a[1] == "view":
    if "--json url" in " ".join(a):
        print("https://github.com/o/r/issues/41")
    else:
        with open(os.environ["GH_STUB_BODY"], "rb") as f:
            sys.stdout.buffer.write(f.read())
    sys.exit(0)
if len(a) > 1 and a[1] == "edit":
    if "--body-file" in a:
        shutil.copyfile(a[a.index("--body-file") + 1], os.environ["GH_STUB_EDITED"])
    sys.exit(0)
sys.exit(1)
""")
os.chmod(GH, 0o755)
EDITED = os.path.join(TMP, "edited.md")
rc8, out8 = sync(
    ["41", SPEC],
    env={"PATH": f"{os.path.join(TMP, 'bin')}:{os.environ.get('PATH', '')}", "GH_STUB_BODY": REPORT, "GH_STUB_EDITED": EDITED},
    merge_stderr=True,
)
check("gh", "exit code", 0, rc8)
contains("gh", "https://github.com/o/r/issues/41", out8)
try:
    edited_body = read(EDITED)
except OSError:
    edited_body = ""
contains("gh", "The saved-search list disappears after a reload.", edited_body)

say("9. --render-only is the create path: no issue number, no gh, no sentinel")
# A PATH holding python3 and nothing else beyond the base system, so a stray `gh`
# call cannot succeed by accident.
os.mkdir(os.path.join(TMP, "pyonly"))
os.symlink(sys.executable, os.path.join(TMP, "pyonly/python3"))
rc9, ro = sync(["--render-only", SPEC], env={"PATH": f"{os.path.join(TMP, 'pyonly')}:/usr/bin:/bin"})
check("--render-only", "exit code", 0, rc9)
contains("--render-only", "## Functional Requirements", ro)
lacks("--render-only", ORIG_BEGIN, ro)

say("10. usage errors are refusals, not partial writes")
check("missing spec", "exit code", 1, sync(["41", os.path.join(TMP, "nope.md"), "--current-body", REPORT, "--dry-run"])[0])
check("non-numeric issue", "exit code", 1, sync(["notanumber", SPEC, "--dry-run"])[0])

say("11. an unclosed report sentinel is a refusal, not a silent truncation")
UNCLOSED = os.path.join(TMP, "unclosed.md")
write(
    UNCLOSED,
    f"Rendered region from an earlier sync.\n\n## Original report (as filed)\n\n{ORIG_BEGIN}\nThe saved-search list disappears after a reload.\nExpected: the search is still there.\n",
)
rc11, unc = sync(["41", SPEC, "--current-body", UNCLOSED, "--dry-run"], merge_stderr=True)
check("unclosed sentinel", "exit code", 2, rc11)
contains("unclosed sentinel", "nothing written", unc)
lacks("unclosed sentinel", "## Functional Requirements", unc)
# The same body with its closing sentinel back is synced normally, last line and all.
write(UNCLOSED, f"{ORIG_END}\n", "a")
rc_c, closed = sync(["41", SPEC, "--current-body", UNCLOSED, "--dry-run"])
check("closed sentinel", "exit code", 0, rc_c)
contains("closed sentinel", "Expected: the search is still there.", closed)

say("12. a leading BOM does not hide the H1 (TextDecoder drops it)")
BOM_SPEC = os.path.join(TMP, "bom-spec.md")
with open(BOM_SPEC, "wb") as f:
    f.write(b"\xef\xbb\xbf# Feature Specification: BOM\n\n## Functional Requirements\n\n- FR-001: x\n")
rc12, bom = sync(["--render-only", BOM_SPEC])
check("bom", "exit code", 0, rc12)
lacks("bom", "Feature Specification: BOM", bom)
lacks("bom", "\ufeff", bom)
contains("bom", "FR-001: x", bom)

if fail == 0:
    say("all cases passed")
else:
    err("FAILURES")
sys.exit(fail)
