#!/usr/bin/env python3
"""git extension: scrub-commit-exclude.py

The one handler for `commit_exclude` churn (issues #55, #62), called by
create-pr.py and clean.py (auto-commit.py holds the paths out without scrubbing,
issue #109). Restores every excluded path to HEAD (unstage, discard edits, drop
untracked output) and reports on stderr. A rebuild lock under an excluded path is
waited for (SPECKIT_SCRUB_LOCK_TIMEOUT, default 30s) rather than raced. Never runs
`git clean -x`.

Usage: scrub-commit-exclude.py [--repo <dir>] [--require-clean] [--quiet]
Exit: 0 scrubbed or nothing to do (also when git is unavailable),
      2 --require-clean and dirt remains outside the excluded paths, 1 usage.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
import time

sys.dont_write_bytecode = True  # importing a local module must not litter __pycache__ (inside .specify/)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_common import _WS, commit_excludes  # noqa: E402


def git(cwd: str, *args: str):
    r = subprocess.run(["git", "-C", cwd, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.returncode == 0, re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace"))


def first_line(s: str) -> str:
    return s.split("\n")[0]


def main() -> int:
    repo = ""
    require_clean = False
    quiet = False

    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--repo":
            if i + 1 >= len(argv):
                print("[specify] --repo requires a path", file=sys.stderr)
                return 1
            i += 1
            repo = argv[i]
        elif a == "--require-clean":
            require_clean = True
        elif a in ("--quiet", "-q"):
            quiet = True
        elif a in ("--help", "-h"):
            print("Usage: scrub-commit-exclude.py [--repo <dir>] [--require-clean] [--quiet]")
            return 0
        else:
            print(f"[specify] scrub-commit-exclude: unknown argument: {a}", file=sys.stderr)
            return 1
        i += 1

    if not shutil.which("git"):
        return 0

    if not repo:
        repo = git(os.getcwd(), "rev-parse", "--show-toplevel")[1]
    if not repo or not os.path.isdir(repo):
        return 0
    repo = os.path.abspath(repo)
    if not git(repo, "rev-parse", "--is-inside-work-tree")[0]:
        return 0

    excludes = [re.sub(r"/\Z", "", e) for e in commit_excludes(repo)]
    if not excludes:
        return 0

    def say(msg: str) -> None:
        if not quiet:
            print(f"[specify] {msg}", file=sys.stderr)

    # graphify's hooks rebuild in the background; scrubbing under a live writer re-dirties the tree.
    timeout_raw = os.environ.get("SPECKIT_SCRUB_LOCK_TIMEOUT", "30")
    m = re.match(f"{_WS}*(-?[0-9]+){_WS}*\\Z", timeout_raw)
    timeout = int(m.group(1)) if m else 0
    if timeout > 0:
        waited = 0
        done = False
        while waited < timeout:
            found = ""
            for ex in excludes:
                for lock in (f"{repo}/{ex}/.rebuild.lock", f"{repo}/{ex}/.lock", f"{repo}/{ex}.lock"):
                    if os.path.exists(lock):
                        found = lock
            if not found:
                done = True
                break
            if waited == 0:
                say(f"Waiting for a rebuild in flight: {found} (up to {timeout}s)")
            time.sleep(1)
            waited += 1
        if not done:
            say(f"Warning: rebuild lock still present after {timeout}s; scrubbing anyway")

    def untracked(ex: str) -> str:
        return first_line(git(repo, "ls-files", "--others", "--exclude-standard", "--", ex)[1])

    scrubbed = []
    for ex in excludes:
        staged = first_line(git(repo, "diff", "--cached", "--name-only", "--", ex)[1])
        tracked = first_line(git(repo, "diff", "--name-only", "--", ex)[1])
        if not staged and not tracked and not untracked(ex):
            continue

        what = []
        if staged:
            if not git(repo, "restore", "--staged", "--", ex)[0]:
                git(repo, "rm", "-rq", "--cached", "--ignore-unmatch", "--", ex)
            what.append("unstaged")
        if staged or tracked:
            git(repo, "checkout", "--", ex)
            what.append("restored to HEAD")
        # Re-read: unstaging a staged ADDITION leaves it untracked.
        if untracked(ex):
            git(repo, "clean", "-qfd", "--", ex)
            what.append("removed untracked output")
        say(f"Scrubbed excluded artifact: {ex} ({', '.join(what)})")
        scrubbed.append(ex)
    if not scrubbed:
        say("commit_exclude: nothing to scrub")

    if require_clean:
        rest = git(repo, "status", "--porcelain", "--", ".", *[f":(exclude){e}" for e in excludes])[1]
        if rest:
            print("[specify] Working tree still dirty outside commit_exclude:", file=sys.stderr)
            for l in rest.split("\n"):
                print(f"[specify]   {l}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
