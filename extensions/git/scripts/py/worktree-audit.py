#!/usr/bin/env python3
"""git extension: worktree-audit.py
One JSON record per worktree of this repo, each with a verdict saying whether
the worktree is safe to clean. `clean.py --all` consumes it (issue #100).

Usage: worktree-audit.py [--base <ref>] [--repo <dir>] [--no-fetch]

stdout: one JSON object per line, keys in this order:
  {path, branch, pr, prState, mergedAt, landedOnBase, dirty, ahead, behind, unpushed, verdict, reason}
Exit 0 when the audit ran (whatever the verdicts), 2 when it could not.

Only `landed` is safe to clean. The first rule that matches decides:
  main-worktree              the primary checkout
  current-worktree           where this command (or this script) is running from
  base-branch                the worktree has the base branch itself checked out
  unknown                    detached HEAD, locked, missing directory, unreadable status
  dirty                      uncommitted or untracked work outside commit_exclude
  in-use-by-another-session  touched inside the live window, or activity unreadable
  unknown                    gh could not list PRs (never read as "no PR")
  open-pr                    an open PR has this head branch
  unknown                    verify-landed.py answered UNKNOWN or could not run
  no-work                    no commits past the base and no merged PR — nothing was ever done here
  landed                     verify-landed.py proved the content is on the base
  closed-unmerged            PR closed without merging, content not on the base
  no-pr-unpushed             no PR, commits exist only locally
  unlanded                   pushed or merged, yet the branch holds content the base lacks

`landedOnBase` is verify-landed.py's answer and nothing else: this script never
re-derives the content check. Read-only: no index refresh, one fetch in the primary.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass

sys.dont_write_bytecode = True  # importing a local module must not litter __pycache__ (inside .specify/)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from git_common import commit_excludes, js_stringify, js_trim, resolve_base_ref  # noqa: E402

USAGE = "Usage: worktree-audit.py [--base <ref>] [--repo <dir>] [--no-fetch]"
PR_LIMIT = 1000

# JavaScript's `\s`, as regex-class syntax (for the left-right count regex); trim is js_trim.
_WS_CHARS = "\t\n\v\f\r    -     　﻿"


def die(msg: str):
    print(f"[worktree-audit] {msg}", file=sys.stderr)
    sys.exit(2)


def git(cwd: str, *args: str) -> tuple[bool, str]:
    # --no-optional-locks: a status that refreshed the index would itself count as activity.
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", cwd, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return False, ""
    return r.returncode == 0, re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace"))


@dataclass
class Worktree:
    path: str
    branch: str
    blocked: str  # why this entry cannot be judged at all, or ""


@dataclass
class Pr:
    number: float
    head: str
    state: str
    merged_at: str | None


def _js_parse(text: str):
    # JSON.parse: every number a double, NaN/Infinity rejected.
    def reject(name: str):
        raise ValueError(name)

    return json.loads(text, parse_int=float, parse_float=float, parse_constant=reject)


def parse_prs(text: str) -> list[Pr] | None:
    try:
        raw = _js_parse(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(raw, list):
        return None
    out: list[Pr] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        num, head, state = item.get("number"), item.get("headRefName"), item.get("state")
        if not isinstance(num, float) or not isinstance(head, str) or not isinstance(state, str):
            return None
        # A fork's branch name never binds a same-named local branch.
        if item.get("isCrossRepository") is True:
            continue
        merged = item.get("mergedAt")
        out.append(Pr(num, head, state.upper(), merged if isinstance(merged, str) else None))
    return out


def is_dir(p: str) -> bool:
    try:
        return os.path.isdir(p)
    except (OSError, ValueError):
        return False


def count(s: str) -> int | None:
    return int(s) if re.fullmatch(r"[0-9]+", s) else None


def mtime_s(path: str) -> int:
    return math.floor(os.stat(path).st_mtime_ns / 1_000_000) // 1000


def main() -> None:
    base = ""
    repo = ""
    do_fetch = True
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]

        def nxt(what: str) -> str:
            nonlocal i
            if i + 1 >= len(argv):
                die(f"{a} requires {what}\n{USAGE}")
            i += 1
            return argv[i]

        if a == "--base":
            base = nxt("a ref")
        elif a == "--repo":
            repo = nxt("a directory")
        elif a == "--no-fetch":
            do_fetch = False
        elif a in ("--help", "-h"):
            print(f"""{USAGE}

One JSON record per worktree: {{path, branch, pr, prState, mergedAt, landedOnBase,
dirty, ahead, behind, unpushed, verdict, reason}}. Only the verdict 'landed' is safe
to clean; every unknown (gh failure, unverifiable branch) is a refusal.
SPECKIT_GIT_LIVE_WINDOW_MIN (default 120) is how recently a worktree must have
been touched to count as in use by another session.""")
            sys.exit(0)
        else:
            die(f"unknown argument: {a}\n{USAGE}")
        i += 1

    if not shutil.which("git"):
        die("git not found")
    try:
        repo = os.path.abspath(repo or os.getcwd())
    except OSError:
        die("the current directory is unreadable — cannot tell which worktree this command runs from")
    if not git(repo, "rev-parse", "--is-inside-work-tree")[0]:
        die(f"{repo} is not a git repository")

    # Paths are read whole from --porcelain -z: they contain spaces, and may contain newlines.
    def worktrees() -> list[Worktree]:
        ok, out_text = git(repo, "worktree", "list", "--porcelain", "-z")
        if not ok:
            die("git worktree list failed")
        out: list[Worktree] = []
        for block in out_text.split("\0\0"):
            wt = Worktree("", "", "")
            for line in block.split("\0"):
                if line.startswith("worktree "):
                    wt.path = line[len("worktree ") :]
                elif line.startswith("branch refs/heads/"):
                    wt.branch = line[len("branch refs/heads/") :]
                elif line == "detached":
                    wt.blocked = wt.blocked or "detached HEAD — no branch to check"
                elif line == "locked" or line.startswith("locked "):
                    wt.blocked = wt.blocked or "worktree is locked"
                elif line == "prunable" or line.startswith("prunable "):
                    wt.blocked = wt.blocked or "worktree directory is missing"
            if wt.path:
                out.append(wt)
        return out

    all_wts = worktrees()
    if not all_wts:
        die("git worktree list reported no worktrees")
    primary = all_wts[0].path

    # Never a candidate: the checkout the command was started from, and the one this script lives in.
    try:
        cwd = os.getcwd()
    except OSError:
        die("the current directory is unreadable — cannot tell which worktree this command runs from")
    here: set[str] = set()
    for d in (cwd, HERE):
        ok, top = git(d, "rev-parse", "--show-toplevel")
        if ok:
            here.add(top)

    # --- base: remote-tracking ref first, as verify-landed.py resolves it ---
    base_name = base or "main"
    bare = re.sub(r"^origin/", "", base_name)
    base_ref = resolve_base_ref(primary, base_name, do_fetch).ref or ""
    # The local branch the resolved base IS, when it is one (no remote, or --base refs/heads/x).
    base_full = git(primary, "rev-parse", "--symbolic-full-name", base_ref)[1] if base_ref else ""

    # --- PRs: one listing. None = unknown, which is never "no PR". ---
    prs: list[Pr] | None = None
    prs_unknown = ""
    prs_truncated = False
    if not shutil.which("gh"):
        prs_unknown = "gh CLI not found"
    else:
        try:
            r = subprocess.run(
                ["gh", "pr", "list", "--state", "all", "--limit", str(PR_LIMIT), "--json", "number,headRefName,state,mergedAt,isCrossRepository"],
                cwd=primary,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            rc, text = r.returncode, r.stdout.decode("utf-8", errors="replace")
        except OSError:
            rc, text = -1, ""
        if rc != 0:
            prs_unknown = "gh pr list failed (auth or network)"
        else:
            n = 0
            try:
                raw = _js_parse(text)
                if isinstance(raw, list):
                    n = len(raw)
            except (ValueError, RecursionError):
                pass
            prs = parse_prs(text)
            if prs is None:
                prs_unknown = "gh pr list returned unreadable output"
            else:
                prs_truncated = n >= PR_LIMIT

    # Open beats merged beats closed: an open PR is the one a deletion would hurt.
    def pr_for(branch: str) -> Pr | None:
        mine = [p for p in (prs or []) if p.head == branch]
        for state in ("OPEN", "MERGED", "CLOSED"):
            hits = sorted((p for p in mine if p.state == state), key=lambda p: -p.number)
            if hits:
                return hits[0]
        return None

    # --- liveness: the idea of autopilot's worktree_touched() (preflight-issues),
    # duplicated because extensions install independently and never import each other.
    # Newest of: the checkout's own git dir stamps, the branch reflog, the tip commit.
    # 0 = unreadable, which the caller treats as in use — and an unreadable git dir
    # is unreadable outright, never a fallback to commit age.
    def last_activity(wt: Worktree) -> int:
        stamps: list[int] = []
        ok, gitdir = git(wt.path, "rev-parse", "--absolute-git-dir")
        if not ok or not gitdir:
            return 0
        try:
            for f in ("", "/HEAD"):
                stamps.append(mtime_s(gitdir + f))
        except OSError:
            return 0
        for f in ("index", "logs/HEAD"):
            try:
                stamps.append(mtime_s(f"{gitdir}/{f}"))
            except OSError:
                pass
        for flags in (["-g"], []):
            t = git(wt.path, "log", *flags, "-1", "--format=%ct", f"refs/heads/{wt.branch}")[1]
            if re.fullmatch(r"[0-9]+", t):
                stamps.append(int(t))
        return max(stamps) if stamps else 0

    raw_window = js_trim(os.environ.get("SPECKIT_GIT_LIVE_WINDOW_MIN", ""))
    window_min = int(raw_window) if re.fullmatch(r"[0-9]+", raw_window) else 120

    verifier = f"{HERE}/verify-landed.py"

    # The fetch already happened once above; a per-worktree fetch would stamp each git dir.
    def landed_on_base(wt: Worktree) -> bool | None:
        if not os.path.exists(verifier):
            return None
        try:
            r = subprocess.run(
                [sys.executable, verifier, wt.branch, "--repo", wt.path, "--no-fetch", *(["--base", base] if base else [])],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None
        first = r.stdout.decode("utf-8", errors="replace").split("\n")[0]
        if r.returncode == 0 and first.startswith("LANDED:"):
            return True
        if r.returncode == 1 and first.startswith("NOT-LANDED:"):
            return False
        return None

    lr_rx = re.compile(f"([0-9]+)[{_WS_CHARS}]+([0-9]+)")

    for wt in all_wts:
        readable = is_dir(wt.path)
        judgeable = readable and wt.branch != ""
        pr = pr_for(wt.branch) if wt.branch else None

        dirty: bool | None = None
        if readable:
            excludes = [f":(exclude){e}" for e in commit_excludes(wt.path)]
            # --untracked-files=all: status.showUntrackedFiles=no must not hide untracked work.
            st_ok, st_out = git(wt.path, "status", "--porcelain", "--untracked-files=all", "--", ".", *excludes)
            if st_ok:
                dirty = st_out != ""

        ahead: int | None = None
        behind: int | None = None
        unpushed: int | None = None
        landed: bool | None = None
        if judgeable:
            ref = f"refs/heads/{wt.branch}"
            if base_ref:
                m = lr_rx.fullmatch(git(wt.path, "rev-list", "--left-right", "--count", f"{base_ref}...{ref}")[1])
                if m:
                    behind, ahead = int(m.group(1)), int(m.group(2))
            # Commits on no remote and not on the base: work that exists only here.
            unpushed = count(git(wt.path, "rev-list", "--count", ref, "--not", "--remotes", *([base_ref] if base_ref else []))[1])
            if wt.path != primary:
                landed = landed_on_base(wt)

        touched = last_activity(wt) if judgeable else 0
        idle_min = math.floor((time.time_ns() // 1_000_000 / 1000 - touched) / 60) if touched else None
        pr_state = pr.state if pr else None
        pr_num = js_stringify(pr.number) if pr else ""
        if wt.path == primary:
            verdict, reason = "main-worktree", "the primary checkout is never cleaned"
        elif wt.path in here:
            verdict, reason = "current-worktree", "this command is running from it"
        elif wt.branch and (wt.branch == bare or base_full == f"refs/heads/{wt.branch}"):
            verdict, reason = "base-branch", f"'{wt.branch}' is the base itself — there is nothing for it to have landed on"
        elif wt.blocked or not judgeable:
            verdict, reason = "unknown", wt.blocked or "worktree directory is missing or has no branch"
        elif dirty is None:
            verdict, reason = "unknown", "git status failed — cannot tell whether it holds uncommitted work"
        elif dirty:
            verdict, reason = "dirty", "uncommitted or untracked changes"
        elif idle_min is None:
            verdict, reason = "in-use-by-another-session", "last activity unreadable — assumed in use"
        elif idle_min < window_min:
            verdict = "in-use-by-another-session"
            reason = f"touched {idle_min} min ago, inside the {window_min} min live window (SPECKIT_GIT_LIVE_WINDOW_MIN=0 if no session is using it)"
        elif prs is None:
            verdict, reason = "unknown", f"{prs_unknown} — cannot tell whether a PR is open"
        elif pr_state == "OPEN":
            verdict, reason = "open-pr", f"PR #{pr_num} is open — deleting the branch would close it"
        elif prs_truncated:
            verdict, reason = "unknown", f"PR search truncated at {PR_LIMIT} — cannot tell whether a PR is open"
        elif landed is None:
            verdict, reason = "unknown", f"verify-landed.py could not prove anything against {base_name}"
        elif ahead is None:
            verdict, reason = "unknown", f"cannot count commits past {base_name}"
        elif ahead == 0 and pr_state != "MERGED":
            verdict, reason = "no-work", f"no commits past {base_ref} and no merged PR — a feature that has not started, not one that landed"
        elif landed:
            suffix = f" (PR #{pr_num} {pr.state.lower()})" if pr else ""
            verdict, reason = "landed", f"content is on {base_ref or base_name}{suffix}"
        elif pr_state == "CLOSED":
            verdict, reason = "closed-unmerged", f"PR #{pr_num} was closed without merging — deleting throws the work away"
        elif pr is None and unpushed != 0:
            n_txt = "an unknown number of" if unpushed is None else str(unpushed)
            verdict, reason = "no-pr-unpushed", f"no PR and {n_txt} commit(s) exist only locally"
        else:
            what = f"PR #{pr_num} {pr.state.lower()}" if pr else "pushed, no PR"
            verdict, reason = "unlanded", f"{what}, but the branch holds content {base_ref or base_name} lacks"

        print(
            js_stringify(
                {
                    "path": wt.path,
                    "branch": wt.branch or None,
                    "pr": pr.number if pr else None,
                    "prState": pr.state if pr else None,
                    "mergedAt": pr.merged_at if pr else None,
                    "landedOnBase": landed,
                    "dirty": dirty,
                    "ahead": ahead,
                    "behind": behind,
                    "unpushed": unpushed,
                    "verdict": verdict,
                    "reason": reason,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
