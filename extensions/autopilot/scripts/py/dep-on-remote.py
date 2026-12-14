#!/usr/bin/env python3
"""autopilot extension: dep-on-remote.py — is another issue's work on the base branch? (issue #143)

A plan that builds on a sibling issue's work may only start once that work is
merged into the base. Work that exists only in another session's worktree is no
base: one run polled for an hour, then copied the sibling's uncommitted files into
its own branch, and the sibling needed a rebase to drop them after both merged.
Work that is pushed but unmerged is no base either: building on it carries the
sibling's unreviewed commits into this PR, and the sibling's squash or force-push
re-creates the same duplicate mess.

Usage: dep-on-remote.py <D>   (D = the issue whose work this run builds on)
Prints one line:
  exit 0  MERGED: #D PR #P merged into <base>          — go on, from a fresh origin/<base>
  exit 1  PENDING: #D waiting on #D's PR #P to merge   — park
          PENDING: #D #D's branch <b> pushed, no PR     — park
          NOT_ON_REMOTE: #D blocked on #D: not on the remote … — park
  exit 2  UNKNOWN: #D <why>   — a lookup failed; never read as MERGED
  exit 64 usage error

Read-only. The park, if any, belongs to the caller via `park-issue.py`.

A PR is #D's work only when GitHub links it to the issue
(`closedByPullRequestsReferences`: a closing keyword or a manual link). A PR
that merely mentions `#D` is not, so no free-text search is involved. A branch
is #D's when a `/`-delimited segment of its name starts with `D-` or the
zero-padded `DDD-` (preflight-issues.py `locate()`'s rule, restated here rather
than imported: items keep their scripts independent, and that file is a CLI).
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import json
import math
import re
import subprocess
from decimal import Decimal

# How many linked PRs one query reads; a full page with nothing merged or open is UNKNOWN.
LINK_CAP = 50

# JS String.prototype.trim()'s whitespace set.
JS_WS = "\t\n\v\f\r   " + "".join(chr(c) for c in range(0x2000, 0x200B)) + "    　﻿"


def js_trim(s):
    return s.strip(JS_WS)


def js_number(s):
    """Number(s) / a JSON number as JS holds it: a double, kept as int when exactly integral."""
    f = float(s)
    return int(f) if f.is_integer() and abs(f) < 2 ** 53 else f


def js_str(x):
    """String(x) for a JS number (Number::toString)."""
    if isinstance(x, int):
        return str(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign, digits, exp = Decimal(repr(x)).normalize().as_tuple()
    s = "".join(map(str, digits))
    k = len(s)
    n = exp + k
    if k <= n <= 21:
        out = s + "0" * (n - k)
    elif 0 < n <= 21:
        out = s[:n] + "." + s[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * -n + s
    else:
        e = n - 1
        out = s[0] + ("." + s[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return ("-" if sign else "") + out


def branch_matches(d, name):
    """Does branch `name` (`refs/heads/` already stripped) belong to issue `d`?"""
    num = js_str(d)
    pad = num.rjust(3, "0")
    return re.search(f"(?:^|/)(?:{num}|{pad})-", name) is not None


def decide(d, links, branches):
    """The whole decision, pure so the selftest can drive it.
    `links`: the issue's linked PRs, or None when the GraphQL lookup failed.
    `branches`: origin's head names, or None when `git ls-remote` failed."""
    n = js_str(d)
    if links is None:
        return f"UNKNOWN: #{n} could not read the PRs linked to #{n} (gh api graphql failed)"

    def st(p):
        return p["state"].upper()

    default = links["defaultBranch"]
    prs = links["prs"]
    merged = next((p for p in prs if st(p) == "MERGED" and p["baseRefName"] == default), None)
    if merged:
        return f"MERGED: #{n} PR #{js_str(merged['number'])} merged into {default}"
    open_ = next((p for p in prs if st(p) == "OPEN"), None)
    if open_:
        return f"PENDING: #{n} waiting on #{n}'s PR #{js_str(open_['number'])} to merge"
    elsewhere = next((p for p in prs if st(p) == "MERGED"), None)
    if elsewhere:
        return (f"PENDING: #{n} #{n}'s PR #{js_str(elsewhere['number'])} merged into "
                f"{elsewhere['baseRefName']}, not {default}")
    if links["truncated"]:
        return (f"UNKNOWN: #{n} more than {LINK_CAP} PRs are linked to #{n} and none of the "
                f"first {LINK_CAP} is merged or open")
    if branches is None:
        return f"UNKNOWN: #{n} no merged or open PR is linked to #{n}, and git ls-remote origin failed"
    # A branch left behind by a closed, unmerged PR is abandoned work, not pending work.
    # A fork PR's head name lives in another repository, so it says nothing about ours.
    abandoned = {p["headRefName"] for p in prs if st(p) == "CLOSED" and not p["isCrossRepository"]}
    branch = next((b for b in branches if branch_matches(d, b) and b not in abandoned), None)
    if branch:
        return f"PENDING: #{n} #{n}'s branch {branch} pushed, no PR"
    return f"NOT_ON_REMOTE: #{n} blocked on #{n}: not on the remote (no pushed branch, no open or merged PR)"


def _get(o, k):
    return o.get(k) if isinstance(o, dict) else None


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ok(q):
    return (isinstance(q, dict) and _is_num(q.get("number")) and isinstance(q.get("state"), str)
            and isinstance(q.get("headRefName"), str) and isinstance(q.get("baseRefName"), str)
            and isinstance(q.get("isCrossRepository"), bool))


def _reject_constant(name):
    raise ValueError(f"not JSON: {name}")


def parse_links(result):
    """The GraphQL answer as Links; None on a failed call, an error payload, or a missing issue."""
    rc, out = result
    if rc != 0:
        return None
    try:
        doc = json.loads(out, parse_int=js_number, parse_float=js_number, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None
    repo = _get(_get(doc, "data"), "repository")
    refs = _get(_get(repo, "issue"), "closedByPullRequestsReferences")
    default = _get(_get(repo, "defaultBranchRef"), "name")
    nodes = _get(refs, "nodes")
    if not isinstance(default, str) or not isinstance(nodes, list):
        return None
    if not all(_ok(p) for p in nodes):
        return None
    return {"defaultBranch": default, "prs": nodes,
            "truncated": _get(_get(refs, "pageInfo"), "hasNextPage") is True}


def parse_ls_remote(result):
    """Remote head names from `git ls-remote --heads` output; None on a failed call."""
    rc, out = result
    if rc != 0:
        return None
    heads = []
    for line in out.split("\n"):
        parts = line.split("\t")
        ref = js_trim(parts[1]) if len(parts) > 1 else ""
        if ref.startswith("refs/heads/"):
            heads.append(ref[len("refs/heads/"):])
    return heads


class Io:
    def __init__(self, links, ls_remote):
        self.links = links
        self.ls_remote = ls_remote


def check(d, io):
    return decide(d, parse_links(io.links(d)), parse_ls_remote(io.ls_remote()))


def run(argv):
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True)
    except (OSError, ValueError):
        return 1, ""
    return (r.returncode if r.returncode >= 0 else 1), r.stdout.decode("utf-8", errors="replace")


QUERY = f"""query($owner:String!,$repo:String!,$d:Int!){{repository(owner:$owner,name:$repo){{
  defaultBranchRef{{name}}
  issue(number:$d){{closedByPullRequestsReferences(first:{LINK_CAP},includeClosedPrs:true){{
    pageInfo{{hasNextPage}} nodes{{number state headRefName baseRefName isCrossRepository}}}}}}}}}}"""

REAL_IO = Io(
    links=lambda d: run(["gh", "api", "graphql", "-F", "owner={owner}", "-F", "repo={repo}",
                         "-F", f"d={js_str(d)}", "-f", f"query={QUERY}"]),
    ls_remote=lambda: run(["git", "ls-remote", "--heads", "origin"]),
)


def main():
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg.startswith("#"):
        arg = arg[1:]
    if not re.fullmatch(r"[0-9]+", arg) or len(sys.argv) > 2:
        sys.stderr.write("usage: dep-on-remote.py <issue-number>\n")
        sys.exit(64)
    verdict = check(js_number(arg), REAL_IO)
    print(verdict)
    sys.stdout.flush()
    sys.exit(0 if verdict.startswith("MERGED:") else 2 if verdict.startswith("UNKNOWN:") else 1)


if __name__ == "__main__":
    main()
