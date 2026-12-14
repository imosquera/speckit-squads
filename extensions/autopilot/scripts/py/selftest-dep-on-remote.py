#!/usr/bin/env python3
"""autopilot extension: selftest-dep-on-remote.py — checks dep-on-remote.py's decision and parsers.
No real git or gh: the lookups are stand-ins.
Usage: python3 extensions/autopilot/scripts/py/selftest-dep-on-remote.py"""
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
    "dep_on_remote", os.path.join(os.path.dirname(os.path.abspath(__file__)), "dep-on-remote.py"))
dep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dep)
branch_matches, check, decide, parse_links, parse_ls_remote, Io = (
    dep.branch_matches, dep.check, dep.decide, dep.parse_links, dep.parse_ls_remote, dep.Io)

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


def pr(**o):
    return {"number": 9, "state": "OPEN", "headRefName": "143-dep", "baseRefName": "main",
            "isCrossRepository": False, **o}


def links(prs, truncated=False):
    return {"defaultBranch": "main", "prs": prs, "truncated": truncated}


# branch matching: anchored to a `/` segment, zero-padded form included
eq(branch_matches(143, "143-park-on-unpushed"), True, "D-slug")
eq(branch_matches(82, "082-signup"), True, "zero-padded DDD-slug")
eq(branch_matches(143, "feat/143-x"), True, "prefixed segment")
eq(branch_matches(143, "1143-x"), False, "longer number is another issue")
eq(branch_matches(143, "v2.143-x"), False, "number mid-segment")
eq(branch_matches(143, "143"), False, "bare number is not a feature branch")

# decision: only work merged into the base lets the run go on
starts(decide(143, links([pr(number=7, state="MERGED")]), ["main"]), "MERGED: #143 PR #7 merged into main", "linked PR merged")
starts(decide(143, links([pr(state="CLOSED", headRefName="143-a"), pr(number=8, state="MERGED")]), []), "MERGED: #143 PR #8", "merged wins over closed")
starts(decide(143, links([pr(number=7)]), ["main", "143-dep"]), "PENDING: #143 waiting on #143's PR #7 to merge", "linked PR open")
starts(decide(143, links([pr(number=7)]), None), "PENDING: #143 waiting on #143's PR #7", "open PR needs no ls-remote")
starts(decide(143, links([pr(state="MERGED", baseRefName="142-other")]), []), "PENDING: #143 #143's PR #9 merged into 142-other, not main", "merged into a non-default branch is not on the base")
starts(decide(143, links([]), ["main", "feat/143-dep"]), "PENDING: #143 #143's branch feat/143-dep pushed, no PR", "pushed branch, no PR")
starts(decide(143, links([]), ["main"]), "NOT_ON_REMOTE: #143 blocked on #143: not on the remote", "nothing on the remote")
starts(decide(143, links([pr(state="CLOSED", headRefName="143-dead")]), ["main", "143-dead"]), "NOT_ON_REMOTE: #143", "branch of a closed, unmerged PR does not count")
starts(decide(143, links([pr(state="CLOSED", headRefName="143-dep", isCrossRepository=True)]), ["main", "143-dep"]), "PENDING: #143 #143's branch 143-dep", "fork PR's head name says nothing about our branch")
# A PR that only mentions #143 is not linked, so it never reaches `links` at all: the
# lookup is GitHub's linkage, not a text search. The same remote with no link stays NOT_ON_REMOTE.
starts(decide(143, links([]), ["main", "151-mentions-see-143"]), "NOT_ON_REMOTE: #143", "open PR whose body says `see #143` does not count")
starts(decide(143, None, ["143-dep"]), "UNKNOWN: #143 could not read the PRs linked", "graphql failed is never MERGED")
starts(decide(143, links([]), None), "UNKNOWN: #143 no merged or open PR is linked to #143, and git ls-remote", "ls-remote failed")
starts(decide(143, links([pr(state="CLOSED")], True), []), "UNKNOWN: #143 more than 50 PRs", "truncated linkage proves nothing")
starts(decide(143, links([pr(state="MERGED")], True), []), "MERGED: #143", "a merged PR on a full page still counts")


# parsers
def gql(nodes, **extra):
    return js({"data": {"repository": {
        "defaultBranchRef": {"name": "main"},
        "issue": {"closedByPullRequestsReferences": {"pageInfo": {"hasNextPage": False}, "nodes": nodes, **extra}},
    }}})


eq(parse_links((0, gql([pr(number=3)]))), links([pr(number=3)]), "linkage payload")
eq((parse_links((0, gql([], pageInfo={"hasNextPage": True}))) or {}).get("truncated"), True, "hasNextPage is truncated")
eq(parse_links((1, gql([]))), None, "gh failure")
eq(parse_links((0, js({"data": {"repository": {"defaultBranchRef": {"name": "main"}, "issue": None}}}))), None, "missing issue")
eq(parse_links((0, js({"errors": [{"message": "Could not resolve"}]}))), None, "error payload")
eq(parse_links((0, gql([{"number": 1}]))), None, "malformed node")
eq(parse_links((0, "not json")), None, "unparseable")
eq(parse_ls_remote((0, "abc\trefs/heads/main\ndef\trefs/heads/feat/143-x\nghi\trefs/tags/v1\n")), ["main", "feat/143-x"], "ls-remote heads only")
eq(parse_ls_remote((128, "")), None, "ls-remote failure")
eq(parse_ls_remote((0, "")), [], "empty remote")


# end to end through the io seam
def io(l, ls):
    return Io(links=lambda d: l, ls_remote=lambda: ls)


starts(check(143, io((0, gql([])), (0, "a\trefs/heads/main\n"))), "NOT_ON_REMOTE: #143", "check: unpushed, no PR")
starts(check(143, io((0, gql([])), (0, "a\trefs/heads/143-dep\n"))), "PENDING: #143 #143's branch 143-dep", "check: pushed branch")
starts(check(143, io((0, gql([pr(state="MERGED")])), (1, ""))), "MERGED: #143", "check: merged, ls-remote down")
starts(check(143, io((1, ""), (0, "a\trefs/heads/143-dep\n"))), "UNKNOWN: #143", "check: gh down")

print(f"dep-on-remote selftest: {failures} FAILED" if failures else "dep-on-remote selftest: ok")
sys.exit(1 if failures else 0)
