#!/usr/bin/env python3
"""autopilot extension: selftest-merge-gate.py — checks merge_gate.py's decision and config reader.
Usage: python3 extensions/autopilot/scripts/py/selftest-merge-gate.py"""
import json
import os
import sys

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_gate import decide, list_key  # noqa: E402

failures = 0


def js(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def eq(got, want, name):
    global failures
    ok = js(got) == js(want)
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — got {js(got)}, want {js(want)}'}")
    if not ok:
        failures += 1


def starts(got, want, name):
    eq(got.startswith(want), True, f"{name} ({got})")


# config reader
eq(list_key("merge_on_green_labels: [chore, 'docs']\n", "merge_on_green_labels"), ["chore", "docs"], "inline list")
eq(list_key("merge_on_green_labels: []\n", "merge_on_green_labels"), [], "empty inline list")
eq(list_key("merge_on_green_labels:\n  - chore # small\n  # c\n  - docs\nother: 1\n", "merge_on_green_labels"), ["chore", "docs"], "block list")
eq(list_key("other: [x]\n", "merge_on_green_labels"), [], "absent key")
eq(list_key("# merge_on_green_labels: [chore]\n", "merge_on_green_labels"), [], "commented-out key is off")
eq(list_key("merge_on_green_never_paths:\n- infra/**\n- .github/**\n", "merge_on_green_never_paths"), ["infra/**", ".github/**"], "flush-left block list")
eq(list_key("merge_on_green_never_paths: \"infra/**\"\n", "merge_on_green_never_paths"), ["infra/**"], "single scalar")
eq(list_key("merge_on_green_never_paths: [\"{infra,ops}/**\", x]\n", "merge_on_green_never_paths"), ["{infra,ops}/**", "x"], "brace group kept whole")
eq(list_key("merge_on_green_never_paths: [\n  infra/**,\n]\n", "merge_on_green_never_paths"), None, "multi-line bracket list is refused, not empty")
eq(list_key("merge_on_green_labels:\nother: 1\n", "merge_on_green_labels"), [], "empty key is off")
eq(list_key("merge_on_green_never_paths:\r\n  - infra/**\r\n", "merge_on_green_never_paths"), ["infra/**"], "CRLF block list")
eq(list_key("merge_on_green_never_paths:\n  [ \"infra/**\" ]\n", "merge_on_green_never_paths"), None, "next-line bracket list is refused")
eq(list_key("merge_on_green_never_paths: >\n  infra/**\n", "merge_on_green_never_paths"), None, "block scalar is refused")
eq(list_key("merge_on_green_never_paths: []\nmerge_on_green_never_paths: [infra/**]\n", "merge_on_green_never_paths"), None, "duplicate key is refused")

# decision
on = {"labels": ["chore"], "never_paths": ["infra/**", ".github/**"]}
green = [{"state": "SUCCESS"}, {"state": "SKIPPED"}]
starts(decide({"labels": [], "never_paths": []}, ["chore"], ["a.ts"], green), "DRAFT: merge-on-green is off", "off by default")
eq(decide(on, ["Chore", "p3"], ["src/a.ts"], green), "MERGE: ok", "labelled chore, clean paths, green")
starts(decide(on, ["chore", "epic"], ["src/a.ts"], green), "DRAFT: issue is labelled epic", "epic never merges")
starts(decide(on, ["chore", "on-hold"], ["src/a.ts"], green), "DRAFT: issue is labelled on-hold", "on-hold never merges")
starts(decide(on, ["feature"], ["src/a.ts"], green), "DRAFT: issue carries none of chore", "unlisted label")
starts(decide(on, ["chore"], ["src/a.ts", "infra/main.tf"], green), "DRAFT: infra/main.tf matches", "infrastructure path")
starts(decide(on, ["chore"], ["src/a.ts"], []), "DRAFT: no CI check succeeded", "no checks is not green")
starts(decide(on, ["chore"], ["src/a.ts"], [{"state": "SKIPPED"}, {"state": "NEUTRAL"}]), "DRAFT: no CI check succeeded", "skipped-only is not green")
starts(decide(on, ["chore"], ["a/b/infra/x"], green), "MERGE: ok", "infra/** is anchored at the root")
starts(decide(on, ["chore"], ["src/a.ts"], [{"state": "SUCCESS"}, {"state": "IN_PROGRESS"}]), "DRAFT: 1 check(s) not green", "pending check")
starts(decide(on, ["chore"], ["src/a.ts"], [{"state": "FAILURE"}]), "DRAFT: 1 check(s) not green (FAILURE)", "failed check")
T = "2026-12-12T12:00:00Z"
starts(decide(on, ["chore"], ["src/a.ts"], [{"state": "SUCCESS", "completedAt": "2026-12-12T11:59:00Z"}, {"state": "SKIPPED", "completedAt": "2026-12-12T11:58:00Z"}], T), "DRAFT: 1 check(s) skipped before the PR was ready", "draft-time SKIPPED is a leftover")
eq(decide(on, ["chore"], ["src/a.ts"], [{"state": "SUCCESS", "completedAt": "2026-12-12T12:03:00Z"}, {"state": "SKIPPED", "completedAt": "2026-12-12T12:01:00Z"}], T), "MERGE: ok", "ready-time SKIPPED counts")

print(f"merge-gate selftest: {failures} FAILED" if failures else "merge-gate selftest: ok")
sys.exit(1 if failures else 0)
