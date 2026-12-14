#!/usr/bin/env python3
"""autopilot extension: claim-issue.py — claim an issue for this run, or yield (issue #147).

The SINGLE writer of `autopilot:claimed` (Step 1 of speckit.autopilot.run.md).
`gh issue edit --add-label` is not a compare-and-swap: adding a label that is
already there is a silent no-op. GitHub records a `labeled` timeline event only
when the label is actually added, so the newest such event is read before and
after the edit; if it did not change, our add was the no-op and the standing
claim belongs to another run. An unreadable timeline (no network, a token
without the scope) means proceed: the check is an added layer, and losing it is
no worse than the state before it existed.

Usage: claim-issue.py <issue-number> [--run-id <id>]
  --run-id: tags the output line so a log names which run claimed.
Prints one line. Exit 0 `CLAIMED: #N ...` (the claim is ours — remove it on every
exit path); 1 `YIELD: ...` (another run holds it — leave its label alone) or
`FAILED: ...` (the label write failed — stop and leave the label alone); 2 usage.

On CLAIMED, when $SPECKIT_AUTOPILOT_CLAIM_FILE is set (autopilot-run.py sets it),
the issue number is written there: the wrapper's exit handler removes only a
claim this run recorded, never one it merely picked and then yielded on.

Also imported (by file path) by autopilot-run.py and selftest-claim-issue.py.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import re
import shutil
import subprocess

LABEL = "autopilot:claimed"
CLAIM_FILE_ENV = "SPECKIT_AUTOPILOT_CLAIM_FILE"
USAGE = "usage: claim-issue.py <issue-number> [--run-id <id>]"

# A timeline read: the newest event ({"at", "by"}; "by" is "" when unknown), None for none, or UNREADABLE.
UNREADABLE = "unreadable"

# What JS String.prototype.trim() strips (str.strip() also strips \x1c-\x1f and \x85, and not ﻿).
JS_WS = "\t\n\v\f\r                  　﻿"


def js_trim(s):
    return s.strip(JS_WS)


def newest_claim(out, exit_code=0):
    """The newest claim event in `gh api --paginate --jq` output (one
    `<created_at>\\t<login>` line per event, oldest first), or None when there is
    none. A non-zero gh exit is UNREADABLE even with output: a pagination failure
    part-way leaves only older pages. Lines that don't start with a timestamp are
    ignored, so an error body never reads as an event."""
    if exit_code != 0:
        return UNREADABLE
    last = None
    for line in out.split("\n"):
        parts = js_trim(line).split("\t")
        at = parts[0]
        by = parts[1] if len(parts) > 1 else ""
        if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T", at):
            last = {"at": at, "by": by}
    return last


def decide(before, after):
    """Was the add ours? Only an unchanged, readable newest event means it was a
    no-op on somebody else's claim. Either read unreadable, or no event even
    after the edit, proceeds unchecked."""
    if before == UNREADABLE or after == UNREADABLE or not after:
        return {"claimed": True, "checked": False}
    if before and after["at"] == before["at"]:
        return {"claimed": False, "holder": after}
    return {"claimed": True, "checked": True}


def verdict_line(n, v, run_id=""):
    run = f" (run {run_id})" if run_id else ""
    if not v["claimed"]:
        holder = v["holder"]
        by = f" by {holder['by']}" if holder["by"] else ""
        return f"YIELD: #{n} was already claimed by another run at {holder['at']}{by} — yielding{run}"
    return f"CLAIMED: #{n}{run}{'' if v['checked'] else ' — timeline unreadable, race check skipped'}"


def claim_to_release(recorded):
    """The issue autopilot-run.py's exit handler may unclaim, from the claim file's
    contents (None when it was never written): "" unless claim-issue.py recorded a
    CLAIMED there. No record means leave the label — a stale claim costs a human
    one label removal; stripping another run's claim causes a double run."""
    n = js_trim(recorded) if recorded is not None else ""
    return n if re.fullmatch(r"[0-9]+", n) else ""


def _run(argv, **kw):
    try:
        return subprocess.run(argv, **kw)
    except OSError:
        return subprocess.CompletedProcess(argv, 127, "", "")


def main():
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:]
    n = ""
    run_id = ""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--run-id" and i + 1 < len(args):
            i += 1
            # bun decodes argv as UTF-8 with U+FFFD; Python's surrogateescape would print "?".
            run_id = args[i].encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        elif not n and not a.startswith("-"):
            n = a[1:] if a.startswith("#") else a
        else:
            print(USAGE, file=sys.stderr)
            sys.exit(2)
        i += 1
    if not re.fullmatch(r"[0-9]+", n):
        print(USAGE, file=sys.stderr)
        sys.exit(2)

    def fail():
        print(f"FAILED: claim failed on #{n} — stopping rather than risk a collision", flush=True)
        sys.exit(1)

    if not shutil.which("gh"):
        fail()

    def read_claim():
        r = _run(["gh", "api", f"repos/{{owner}}/{{repo}}/issues/{n}/timeline", "--paginate", "--jq",
                  f'.[] | select(.event=="labeled" and .label.name=="{LABEL}") | [.created_at, (.actor.login // "")] | @tsv'],
                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return newest_claim(r.stdout or "", r.returncode)

    _run(["gh", "label", "create", LABEL, "--color", "0075ca",
          "--description", "Autopilot is actively working this issue"],
         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    before = read_claim()
    sys.stderr.flush()
    if _run(["gh", "issue", "edit", n, "--add-label", LABEL], stdout=subprocess.DEVNULL).returncode != 0:
        fail()
    v = decide(before, read_claim())
    print(verdict_line(n, v, run_id), flush=True)
    claim_file = os.environ.get(CLAIM_FILE_ENV)
    if v["claimed"] and claim_file:
        try:
            with open(claim_file, "w", encoding="utf-8") as f:
                f.write(f"{n}\n")
        except OSError:
            print(f"[autopilot] WARNING could not record the claim in {claim_file}; "
                  "the wrapper will leave the label if this session dies", file=sys.stderr)
    sys.exit(0 if v["claimed"] else 1)


if __name__ == "__main__":
    main()
