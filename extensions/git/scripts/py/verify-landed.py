#!/usr/bin/env python3
"""git extension: verify-landed.py
Has <branch>'s work landed on <base>, so deleting the branch loses nothing?
Squash merges break ancestry, so this compares content: every path the branch
touched since its fork point, minus the repo's declared `commit_exclude` (issue #49).

Usage: verify-landed.py <branch> [--base <ref>] [--repo <dir>] [--exclude <path>]...
                        [--no-fetch] [--json]

Contract (clean.py and agents grep it): first stdout line is
`LANDED:` / `NOT-LANDED:` / `UNKNOWN:`; exit 0 LANDED, 1 NOT-LANDED, 2 UNKNOWN.
Only exit 0 authorizes a destructive step. --json replaces the LANDED/NOT-LANDED
text with one JSON line of fixed shape.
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
from git_common import commit_excludes, resolve_base_ref  # noqa: E402

USAGE = "[verify-landed] Usage: verify-landed.py <branch> [--base <ref>] [--repo <dir>] [--exclude <path>]... [--no-fetch] [--json]"


def die_usage(msg: str):
    print(f"[verify-landed] {msg}", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


def unknown(msg: str):
    print(f"UNKNOWN: {msg}", flush=True)
    sys.exit(2)


def git(cwd: str, *args: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return False, ""
    return r.returncode == 0, re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace"))


def lines(s: str) -> list[str]:
    return [line for line in s.split("\n") if line != ""]


def utf16_key(s: str) -> bytes:
    # Array.prototype.sort compares UTF-16 code units.
    return s.encode("utf-16-be", errors="surrogatepass")


def main() -> None:
    branch = ""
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
            excludes.append(nxt("a path"))
        elif a == "--no-fetch":
            do_fetch = False
        elif a == "--json":
            as_json = True
        elif a in ("--help", "-h"):
            print("""Usage: verify-landed.py <branch> [--base <ref>] [--repo <dir>] [--exclude <path>]...
                        [--no-fetch] [--json]

Verdict (first line of stdout):
  LANDED:     the work is on <base> — ancestry proves it, or the trees are identical
  NOT-LANDED: <branch> carries content <base> does not have; the differing paths follow
  UNKNOWN:    the question could not be answered (no such branch, unresolvable base, …)

Exit: 0 = LANDED, 1 = NOT-LANDED, 2 = UNKNOWN. UNKNOWN is a refusal, never a pass.""")
            sys.exit(0)
        elif a.startswith("-"):
            die_usage(f"unknown option: {a}")
        else:
            if branch:
                die_usage("only one branch may be given")
            branch = a
        i += 1
    if not branch:
        die_usage("no branch given")

    if not shutil.which("git"):
        unknown("git not found — cannot verify anything; do not delete")

    if repo:
        repo = os.path.abspath(repo)
        if not os.path.isdir(repo):
            unknown("--repo path does not exist; do not delete")
    else:
        repo = os.getcwd()

    if not git(repo, "rev-parse", "--is-inside-work-tree")[0]:
        unknown(f"{repo} is not a git repository; do not delete")
    ok, top = git(repo, "rev-parse", "--show-toplevel")
    root = top if ok else repo

    def g(*args: str) -> tuple[bool, str]:
        return git(root, *args)

    if not g("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[0] and not g(
        "rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}"
    )[0]:
        unknown(f"no such branch or commit '{branch}' — nothing to verify; do not delete")

    base = base or "main"

    base_ref = resolve_base_ref(root, base, do_fetch).ref
    if base_ref is None:
        unknown(f"base '{base}' does not resolve to a commit here — cannot prove anything; do not delete")

    # --exclude adds to commit_exclude; it never replaces it.
    excludes.extend(commit_excludes(root))
    pathspec = ["--", ".", *(f":(exclude){e}" for e in excludes)]

    branch_sha = g("rev-parse", f"{branch}^{{commit}}")[1]
    base_sha = g("rev-parse", f"{base_ref}^{{commit}}")[1]
    paths_checked = 0

    def emit(verdict: str, via: str, code: int) -> None:
        if as_json:
            landed = "true" if code == 0 else "false"
            print(
                f'{{"landed": {landed}, "verdict": "{verdict}", "branch": "{branch}", "base": "{base_ref}", "via": "{via}", "paths_checked": {paths_checked}}}'
            )

    # 1. Ancestry: a true merge or fast-forward.
    if g("merge-base", "--is-ancestor", branch_sha, base_sha)[0]:
        if not as_json:
            print(f"LANDED: {branch} ({branch_sha[:8]}) is an ancestor of {base_ref} ({base_sha[:8]}) — merged or fast-forwarded")
        emit("LANDED", "ancestry", 0)
        sys.exit(0)

    # 2. Content: every path any branch commit touched (log --name-only, so a path
    # changed then reverted still counts), unioned with the endpoint diff (covers merges).
    mb_ok, merge_base = g("merge-base", base_sha, branch_sha)
    if mb_ok and merge_base:
        rng = f"{merge_base}..{branch_sha}"
        changed = sorted(
            set(lines(g("log", "--format=", "--name-only", rng, *pathspec)[1]))
            | set(lines(g("diff", "--name-only", merge_base, branch_sha, *pathspec)[1])),
            key=utf16_key,
        )
        if not changed:
            if not as_json:
                print(f"LANDED: {branch} ({branch_sha[:8]}) introduces no changes over its fork point — nothing to lose")
            emit("LANDED", "empty", 0)
            sys.exit(0)
        paths_checked = len(changed)
        compare = ["--", *changed]
    else:
        # Unrelated histories: no fork point, so compare the whole tree.
        compare = pathspec
        paths_checked = len(lines(g("ls-tree", "-r", "--name-only", branch_sha, *pathspec)[1]))

    diff_ok, diff_out = g("diff", "--name-only", base_sha, branch_sha, *compare)
    if not diff_ok:
        unknown(f"could not diff {branch} against {base_ref}; do not delete")

    if not diff_out:
        if not as_json:
            print(f"LANDED: {branch} ({branch_sha[:8]}) has no content {base_ref} ({base_sha[:8]}) lacks — squash-merged or rebased")
            excl = f"; excluded: {' '.join(excludes)}" if excludes else ""
            print(f"        {paths_checked} path(s) the branch touched, all identical on the base{excl}")
        emit("LANDED", "content", 0)
        sys.exit(0)

    if as_json:
        emit("NOT-LANDED", "diff", 1)
    else:
        d = diff_out.split("\n")
        print(
            f"NOT-LANDED: {branch} differs from {base_ref} in {len(d)} of {paths_checked} path(s) it touched — the work is NOT on the base; refuse to delete"
        )
        print(f"--- paths whose branch content is not on {base_ref} ---")
        print("\n".join(d[:50]))
    sys.exit(1)


if __name__ == "__main__":
    main()
