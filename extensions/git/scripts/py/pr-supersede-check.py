#!/usr/bin/env python3
"""git extension: pr-supersede-check.py
Before merging <base> into a PR that has fallen behind: has <base> already
shipped this work on its own? Two of five "merge in main and repush" runs found
out only after a worktree, an install and a 21-conflict merge (issue #101).
The signal is base commits since the fork point touching files the PR *adds*:
those paths did not exist when the PR forked, so anything on the base under
them was built independently. Needs no worktree and no install.

Usage: pr-supersede-check.py <pr-number | branch | commit> [--base <ref>] [--repo <dir>]
                             [--exclude <path>]... [--no-fetch] [--json]

An all-digit argument is always a PR number; name a branch called `123` as
`refs/heads/123`.

Contract: first stdout line is `CLEAR:` / `SUPERSEDED:` / `UNKNOWN:`; exit 0
CLEAR, 1 SUPERSEDED, 2 UNKNOWN (a usage error included). Only exit 0 says "go
ahead and merge". --json replaces the CLEAR/SUPERSEDED text with one JSON line
of fixed shape.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # importing a local module must not litter __pycache__ (inside .specify/)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_common import commit_excludes, js_parse, js_stringify, resolve_base_ref  # noqa: E402

USAGE = (
    "[pr-supersede-check] Usage: pr-supersede-check.py <pr-number | branch | commit> [--base <ref>] [--repo <dir>] "
    "[--exclude <path>]... [--no-fetch] [--json]"
)


def die_usage(msg: str):
    print(f"UNKNOWN: {msg}", flush=True)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


def unknown(msg: str):
    print(f"UNKNOWN: {msg}", flush=True)
    sys.exit(2)


class G:
    def __init__(self, ok: bool, code: int, out: str):
        self.ok, self.code, self.out = ok, code, out


def git(cwd: str, *args: str) -> G:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return G(False, -1, "")
    code = r.returncode if r.returncode >= 0 else -1  # a signal is exitCode null in Bun
    return G(r.returncode == 0, code, re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace")))


def nul(s: str) -> list[str]:
    return [x for x in s.split("\0") if x != ""]


def utf16_key(s: str) -> bytes:
    # Array.prototype.sort compares UTF-16 code units.
    return s.encode("utf-16-be", errors="surrogatepass")


def main() -> None:
    target = ""
    base = ""
    repo = ""
    do_fetch = True
    as_json = False
    excludes: list[str] = []

    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]

        def nxt(what: str) -> str:
            nonlocal i
            if i + 1 >= len(argv):
                die_usage(f"{a} requires {what}")
            i += 1
            return argv[i]

        if a == "--base":
            base = nxt("a ref")
        elif a == "--repo":
            repo = nxt("a directory")
        elif a == "--exclude":
            e = nxt("a path")
            # An empty exclude is the pathspec for everything: no added files, always CLEAR.
            if not e:
                die_usage("--exclude requires a non-empty path")
            excludes.append(e)
        elif a == "--no-fetch":
            do_fetch = False
        elif a == "--json":
            as_json = True
        elif a in ("--help", "-h"):
            print("""Usage: pr-supersede-check.py <pr-number | branch | commit> [--base <ref>] [--repo <dir>]
                             [--exclude <path>]... [--no-fetch] [--json]

Run BEFORE merging the base into a PR that has fallen behind. An all-digit
argument is always a PR number (head and base are read from gh) — name a branch
called 123 as refs/heads/123. Anything else is a branch or commit; a branch that
also exists on origin is read from origin when the two differ.

Verdict (first line of stdout):
  CLEAR:      the base has not touched any file this PR adds — merge as usual
  SUPERSEDED: the base has commits since the fork point under files this PR adds;
              read them, then close as superseded or file the delta — do not merge first
  UNKNOWN:    the question could not be answered (no such PR or branch, unresolvable base, …)

Exit: 0 = CLEAR, 1 = SUPERSEDED, 2 = UNKNOWN. UNKNOWN is not a pass.""")
            sys.exit(0)
        elif a.startswith("-"):
            die_usage(f"unknown option: {a}")
        else:
            if target:
                die_usage("only one PR number or branch may be given")
            target = a
        i += 1
    if not target:
        die_usage("no PR number or branch given")

    if not shutil.which("git"):
        unknown("git not found")

    if repo:
        repo = os.path.abspath(repo)
        if not os.path.isdir(repo):
            unknown("--repo path does not exist")
    else:
        repo = os.getcwd()

    if not git(repo, "rev-parse", "--is-inside-work-tree").ok:
        unknown(f"{repo} is not a git repository")
    top = git(repo, "rev-parse", "--show-toplevel")
    root = top.out if top.ok else repo

    def g(*args: str) -> G:
        return git(root, *args)

    def is_commit(ref: str) -> bool:
        return g("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").ok

    # The head. A PR number is resolved through gh to a sha, never to a local branch
    # of the same name: a local branch behind the PR answers for a stale copy.
    head_ref = target
    label = target
    pr: float | None = None
    if re.fullmatch(r"[0-9]+", target):
        pr = float(target)
        pr_txt = js_stringify(pr)  # Number.prototype.toString
        if not shutil.which("gh"):
            unknown(f"gh not found — cannot resolve PR #{pr_txt}; pass its branch instead")
        view: dict = {}
        try:
            r = subprocess.run(
                ["gh", "pr", "view", target, "--json", "headRefOid,baseRefName"], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
            if r.returncode == 0:
                parsed = js_parse(r.stdout.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict):
                    view = parsed
        except (OSError, ValueError, RecursionError):
            pass
        head_oid = view.get("headRefOid")
        if not isinstance(head_oid, str) or not head_oid:
            unknown(f"could not read PR #{pr_txt} from gh")
        head_ref = head_oid
        label = f"#{pr_txt}"
        if not base and isinstance(view.get("baseRefName"), str):
            base = view["baseRefName"]
        if not is_commit(head_ref) and do_fetch:
            g("fetch", "--quiet", "origin", f"pull/{pr_txt}/head")
        if not is_commit(head_ref):
            unknown(f"PR #{pr_txt}'s head {head_ref[:8]} is not in this repository — fetch it first")
    else:
        # Remote first, as for the base: the PR is what origin holds, and a local
        # branch left behind it adds fewer files and reads as CLEAR.
        def sha(ref: str) -> str:
            return g("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").out

        local = sha(f"refs/heads/{target}")
        remote = sha(f"refs/remotes/origin/{target}")
        if remote and (not is_commit(target) or (local and local != remote)):
            head_ref = f"refs/remotes/origin/{target}"
            label = f"origin/{target}"
            if local:
                print(
                    f"[pr-supersede-check] local '{target}' ({local[:8]}) differs from origin/{target} ({remote[:8]}) — checking origin's",
                    file=sys.stderr,
                    flush=True,
                )
        elif not is_commit(target):
            unknown(f"no such branch or commit '{target}'")

    base = base or "main"
    resolved = resolve_base_ref(root, base, do_fetch)
    base_ref = resolved.ref
    if base_ref is None:
        unknown(f"base '{base}' does not resolve to a commit here")
    # A base that could not be refreshed is missing exactly the commits being asked about.
    if resolved.fetch_failed:
        bare = re.sub(r"^origin/", "", base)
        unknown(f"could not refresh origin/{bare} — re-run with --no-fetch to accept the local copy")

    head_sha = g("rev-parse", f"{head_ref}^{{commit}}").out
    base_sha = g("rev-parse", f"{base_ref}^{{commit}}").out
    mb = g("merge-base", base_sha, head_sha)
    if not mb.ok or not mb.out:
        unknown(f"{label} and {base_ref} share no history — no fork point to measure from")
    merge_base = mb.out

    behind = g("rev-list", "--count", f"{merge_base}..{base_sha}")
    if not behind.ok:
        unknown(f"could not count commits on {base_ref}")
    commits_behind = int(behind.out) if re.fullmatch(r"[0-9]+", behind.out) else 0

    # Files the PR adds: absent at the fork point, present on the head. --no-renames
    # so a path is judged by where it now lives, whatever diff.renames says.
    # commit_exclude paths are generated churn, not work; --exclude adds to them.
    excludes.extend(commit_excludes(root))
    pathspec = ["--", ".", *(f":(exclude){e}" for e in excludes)]
    added = g("diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", merge_base, head_sha, *pathspec)
    if not added.ok:
        unknown(f"could not diff {label} against its fork point")
    files_added_by_pr = sorted(nul(added.out), key=utf16_key)

    # The deciding evidence: base commits since the fork point under those paths.
    # The added files never go on a command line: as arguments they are pathspecs
    # (`r/[id].ts` is a glob, `:x.ts` is magic) and enough of them overflow argv.
    # Each side is listed whole and intersected here, by literal path.
    added_set = set(files_added_by_pr)
    main_commits: list[dict] = []
    touched: list[str] = []
    add_add: list[str] = []
    if files_added_by_pr and commits_behind > 0:
        log = g("log", "--format=%x01%h%x09%s%x02", "--name-only", "--no-renames", "-z", f"{merge_base}..{base_sha}")
        if not log.ok:
            unknown(f"could not read {base_ref}'s history since the fork point")
        hit: set[str] = set()
        for rec in log.out.split("\x01")[1:]:
            end = rec.find("\x02")
            names = [n for n in (re.sub(r"^\n+", "", n) for n in nul(rec[end + 1 :])) if n in added_set]
            if not names:
                continue
            hit.update(names)
            head = rec[:end] if end >= 0 else rec[:-1]
            t = head.find("\t")
            main_commits.append({"sha": head[:t] if t >= 0 else head[:-1], "subject": head[t + 1 :]})
        touched = [f for f in files_added_by_pr if f in hit]

        # add/add = absent at the fork point, present on both sides, different content.
        # Read off the two trees rather than parsed out of a merge's prose.
        def blobs(rev: str) -> dict[str, str]:
            r = g("ls-tree", "-r", "-z", rev)
            if not r.ok:
                unknown(f"could not list the tree of {rev[:8]}")
            m: dict[str, str] = {}
            for e in nul(r.out):
                t = e.find("\t")
                path = e[t + 1 :]
                if path in added_set:
                    m[path] = e[:t] if t >= 0 else e[:-1]
            return m

        on_base = blobs(base_sha)
        on_head = blobs(head_sha)
        add_add = [f for f in files_added_by_pr if f in on_base and on_base.get(f) != on_head.get(f)]

    # Size of the merge being avoided, as a dry run in the object database (git >= 2.38).
    # None when this git cannot say; the verdict never depends on it.
    conflicted_files: int | None = None
    mt = g("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", base_sha, head_sha)
    if mt.code == 0:
        conflicted_files = 0
    elif mt.code == 1:
        conflicted_files = max(0, len(nul(mt.out)) - 1)

    superseded = len(main_commits) > 0
    verdict = "SUPERSEDED" if superseded else "CLEAR"

    def short(s: str) -> str:
        return g("rev-parse", "--short", s).out or s[:8]

    if as_json:
        print(
            js_stringify(
                {
                    "verdict": verdict,
                    "superseded": superseded,
                    "pr": pr,
                    "head": head_sha,
                    "base": base_ref,
                    "mergeBase": short(merge_base),
                    "commitsBehind": commits_behind,
                    "filesAddedByPr": files_added_by_pr,
                    "mainCommitsTouchingThoseFiles": main_commits,
                    "addAddConflicts": len(add_add),
                    "conflictedFiles": conflicted_files,
                }
            )
        )
        sys.exit(1 if superseded else 0)

    where = f"{label} ({head_sha[:8]}) forked at {short(merge_base)}, {commits_behind} commit(s) behind {base_ref}"
    if not superseded:
        print(f"CLEAR: {base_ref} has not touched any of the {len(files_added_by_pr)} file(s) {label} adds — merge as usual")
        expect = "" if conflicted_files is None else f"; {conflicted_files} conflicted file(s) expected"
        print(f"       {where}{expect}")
        sys.exit(0)

    print(
        f"SUPERSEDED: {base_ref} has {len(main_commits)} commit(s) since the fork point under {len(touched)} of the "
        f"{len(files_added_by_pr)} file(s) {label} adds — read them before merging; close as superseded, or file the delta"
    )
    in_all = "" if conflicted_files is None else f", {conflicted_files} conflicted file(s) in all"
    print(f"            {where}; {len(add_add)} add/add conflict(s){in_all}")
    print(f"--- {base_ref} commits touching files {label} adds ---")
    print("\n".join(f"{c['sha']} {c['subject']}" for c in main_commits[:50]))
    print(f"--- files {label} adds that {base_ref} has touched ---")
    print("\n".join(f"{f}  (add/add)" if f in add_add else f for f in touched[:50]))
    sys.exit(1)


if __name__ == "__main__":
    main()
