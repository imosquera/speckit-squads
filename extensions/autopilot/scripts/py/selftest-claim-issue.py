#!/usr/bin/env python3
"""autopilot extension: selftest-claim-issue.py — checks claim-issue.py's race check, no gh calls.
Usage: python3 extensions/autopilot/scripts/py/selftest-claim-issue.py"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import importlib.util
import json
import os

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
_spec = importlib.util.spec_from_file_location(
    "claim_issue", os.path.join(os.path.dirname(os.path.abspath(__file__)), "claim-issue.py"))
_claim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_claim)
claim_to_release, decide, newest_claim, UNREADABLE, verdict_line = (
    _claim.claim_to_release, _claim.decide, _claim.newest_claim, _claim.UNREADABLE, _claim.verdict_line)

failures = 0


def js(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def eq(got, want, name):
    global failures
    ok = js(got) == js(want)
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — got {js(got)}, want {js(want)}'}")
    if not ok:
        failures += 1


T1 = "2026-12-12T10:00:00Z"
T2 = "2026-12-12T11:00:00Z"
a = {"at": T1, "by": "alice"}
b = {"at": T2, "by": "bob"}

# timeline output reader
eq(newest_claim(""), None, "empty output: no event")
eq(newest_claim(f"{T1}\talice\n{T2}\tbob\n"), b, "newest event is the last line, across pages")
eq(newest_claim(f"{T1}\t\n"), {"at": T1, "by": ""}, "missing actor")
eq(newest_claim('{"message":"Not Found","status":"404"}\n'), None, "error body is not an event")
eq(newest_claim('{"message":"Not Found","status":"404"}', 1), UNREADABLE, "failed gh call is unreadable")
eq(newest_claim(f'{T1}\talice\n{{"message":"Server Error","status":"502"}}', 1), UNREADABLE,
   "partial pagination failure is unreadable, not page 1's event")

# decision
eq(decide(None, b), {"claimed": True, "checked": True}, "no prior claim: our add made the event")
eq(decide(a, b), {"claimed": True, "checked": True}, "new event after the edit: no race, ours")
eq(decide(a, {"at": T1, "by": "alice"}), {"claimed": False, "holder": a},
   "race: unchanged event means another run holds it")
eq(decide(None, None), {"claimed": True, "checked": False}, "unreadable timeline both times: proceed")
eq(decide(a, None), {"claimed": True, "checked": False}, "no event after the edit: proceed unchecked")
eq(decide(a, UNREADABLE), {"claimed": True, "checked": False},
   "partial read after the edit: proceed unchecked, not checked")
eq(decide(UNREADABLE, b), {"claimed": True, "checked": False}, "failed read before the edit: proceed unchecked")
eq(decide(UNREADABLE, UNREADABLE), {"claimed": True, "checked": False}, "both reads failed: proceed unchecked")

# output
eq(verdict_line("42", decide(a, b), "r1"), "CLAIMED: #42 (run r1)", "claimed line")
eq(verdict_line("42", decide(None, None)), "CLAIMED: #42 — timeline unreadable, race check skipped",
   "unchecked claim line")
eq(verdict_line("42", decide(a, a)), f"YIELD: #42 was already claimed by another run at {T1} by alice — yielding",
   "yield line names who")

# wrapper exit handler: unclaim only what this run recorded
eq(claim_to_release(None), "", "no claim file: leave the label (yielded, failed, or never claimed)")
eq(claim_to_release(""), "", "empty claim file: leave the label")
eq(claim_to_release("42\n"), "42", "recorded claim: release it")
eq(claim_to_release("garbage"), "", "unreadable record: leave the label")

print(f"claim-issue selftest: {failures} FAILED" if failures else "claim-issue selftest: ok")
sys.exit(1 if failures else 0)
