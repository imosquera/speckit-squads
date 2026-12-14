#!/usr/bin/env python3
"""Checks the git extension's repo-wide worktree audit (worktree-audit.py) and
`clean.py --all`, which cleans only what the audit calls `landed` (issue #100).
Every unknown must fail closed: the failure that matters is deleting unlanded work.
Usage: python3 test-worktree-audit.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/git/scripts/py")
# Physical path: git reports resolved worktree paths and macOS $TMPDIR is a symlink.
TMP = os.path.realpath(tempfile.mkdtemp(prefix="worktree-audit-"))
fail = 0


def s(v) -> str:  # String(v) for the values these checks compare
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def check(what: str, desc: str, want, got) -> None:
    global fail
    if s(want) == s(got):
        print(f"  ok: {what} {desc}")
    else:
        print(f"  FAIL: {what} {desc} — expected '{s(want)}', got '{s(got)}'", file=sys.stderr)
        fail = 1


def contains(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        print(f"  ok: {what} mentions '{needle}'")
    else:
        indented = re.sub(r"(?m)^", "        ", hay)
        print(f"  FAIL: {what} does not mention '{needle}'\n{indented}", file=sys.stderr)
        fail = 1


def git(r: str, *args: str) -> bool:
    return subprocess.run(["git", "-C", r, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def write(p: str, text: str) -> None:
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"{text}\n")


def write_raw(p: str, text: str) -> None:
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def commit_all(r: str, msg: str) -> bool:
    return git(r, "add", "-A") and git(r, "commit", "-qm", msg)


def copy_scripts(dest: str) -> None:
    shutil.copytree(SRC, dest, ignore=shutil.ignore_patterns("__pycache__"))


# A fake `gh` first on PATH: prints $FAKE_GH_JSON, or fails with $FAKE_GH_RC.
os.mkdir(f"{TMP}/bin")
write_raw(
    f"{TMP}/bin/gh",
    f"""#!{sys.executable}
import os, sys
rc = int(os.environ.get("FAKE_GH_RC") or "0")
if rc:
    print("gh: could not authenticate", file=sys.stderr)
    sys.exit(rc)
sys.stdout.write(open(os.environ.get("FAKE_GH_JSON", ""), encoding="utf-8").read())
""",
)
os.chmod(f"{TMP}/bin/gh", 0o755)
PRS = f"{TMP}/prs.json"

# The repo: scripts committed on main (clean.py anchors on its own checkout), a bare origin.
R = f"{TMP}/repo"
ORIGIN = f"{TMP}/origin.git"
os.mkdir(R)
git(R, "init", "-q", "-b", "main")
git(R, "config", "user.email", "t@t")
git(R, "config", "user.name", "t")
# A user setting that hides untracked files from a plain `git status`: the dirty checks must not obey it.
git(R, "config", "status.showUntrackedFiles", "no")
copy_scripts(f"{R}/ext/scripts/py")
commit_all(R, "base")
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", ORIGIN])
git(R, "remote", "add", "origin", ORIGIN)
git(R, "push", "-q", "origin", "main")


# One worktree per branch, each with one commit in its own file.
def wt(name: str) -> str:
    return f"{TMP}/wts/{name}"


def add_worktree(name: str, dir: str | None = None, push: bool = True, work: bool = True) -> str:
    p = wt(dir or name)
    git(R, "worktree", "add", "-q", "-b", name, p, "main")
    if not work:
        return p
    write(f"{p}/{name}.txt", "work")
    commit_all(p, f"{name} work")
    if push:
        git(p, "push", "-q", "origin", name)
    return p


def squash(name: str) -> bool:
    return git(R, "merge", "--squash", "-q", name) and git(R, "commit", "-qm", f"{name} (squash)")


LANDED = add_worktree("landed", "landed with space")
OPEN = add_worktree("open")
CLOSED = add_worktree("closed")
LOCAL = add_worktree("local", "local", False)
DIRTY = add_worktree("dirty")
LATE = add_worktree("late")
DETACHED = add_worktree("detached")
LOCKED = add_worktree("locked")
BADINDEX = add_worktree("badindex")
# A fresh /speckit-git-feature worktree: no commits yet. Ancestry alone calls it LANDED.
EMPTY = add_worktree("empty", "empty", False, False)
for b in ["landed", "open", "dirty", "late", "detached", "locked", "badindex"]:
    squash(b)
git(R, "push", "-q", "origin", "main")
write(f"{DIRTY}/scratch.txt", "uncommitted")
write(f"{LATE}/after-merge.txt", "stranded")
commit_all(LATE, "pushed after the squash")
git(LATE, "push", "-q", "origin", "late")
git(DETACHED, "checkout", "-q", "--detach")
git(R, "worktree", "lock", LOCKED)
write_raw(f"{R}/.git/worktrees/badindex/index", "not an index")


def pr(number: int, head_ref_name: str, state: str, is_cross_repository: bool = False) -> dict:
    return {
        "number": number,
        "headRefName": head_ref_name,
        "state": state,
        "mergedAt": "2026-09-10T00:00:00Z" if state == "MERGED" else None,
        "isCrossRepository": is_cross_repository,
    }


REAL_PRS = [
    pr(1, "landed", "MERGED"),
    pr(2, "open", "OPEN"),
    pr(3, "closed", "CLOSED"),
    pr(4, "dirty", "MERGED"),
    pr(5, "late", "MERGED"),
    pr(6, "local", "OPEN", True),  # a fork's same-named branch: must not bind
    pr(7, "open", "MERGED"),  # an earlier merged PR never outranks the open one
    pr(8, "locked", "MERGED"),
    pr(9, "badindex", "MERGED"),
]


def set_prs(lst: list) -> None:
    write_raw(PRS, json.dumps(lst, separators=(",", ":")))


set_prs(REAL_PRS)

OUT = ""
RC = 0


def execute(cmd: list[str], cwd: str | None = None, env: dict | None = None) -> None:
    global OUT, RC
    p = subprocess.run(
        cmd,
        cwd=cwd or R,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={
            **os.environ,
            "PATH": f"{TMP}/bin:{os.environ.get('PATH', '')}",
            "FAKE_GH_JSON": PRS,
            "SPECKIT_GIT_LIVE_WINDOW_MIN": "0",
            **(env or {}),
        },
    )
    OUT = re.sub(r"\n+\Z", "", p.stdout + p.stderr)
    RC = p.returncode


def audit(*args: str, cwd: str | None = None, env: dict | None = None) -> dict[str, dict]:
    owner = cwd if cwd and os.path.exists(f"{cwd}/.git/HEAD") else R
    execute([sys.executable, f"{owner}/ext/scripts/py/worktree-audit.py", *args], cwd, env)
    m: dict[str, dict] = {}
    if RC != 0:
        return m
    for line in OUT.split("\n"):
        r = json.loads(line)
        m[str(r["path"])] = r
    return m


def get(a: dict, path: str, key: str):
    return a.get(path, {}).get(key, "undefined") if path in a else "undefined"


def clean(*args: str, cwd: str | None = None, env: dict | None = None) -> None:
    execute([sys.executable, f"{R}/ext/scripts/py/clean.py", *args], cwd, env)


CANDIDATES = [LANDED, OPEN, CLOSED, LOCAL, DIRTY, LATE, DETACHED, LOCKED, BADINDEX, EMPTY]


def all_present(what: str) -> None:
    for p in CANDIDATES:
        check(what, f"left {p[len(TMP) + 5:]} alone", True, os.path.exists(p))


def landed_count(a: dict) -> int:
    return len([r for r in a.values() if r.get("verdict") == "landed"])


try:
    print("1. one record per worktree, each verdict")
    a = audit()
    check("audit", "exit code", 0, RC)
    check("audit", "record count", 11, len(a))
    check("main", "verdict", "main-worktree", get(a, R, "verdict"))
    check("landed", "verdict (path with a space read whole)", "landed", get(a, LANDED, "verdict"))
    check("landed", "landedOnBase", True, get(a, LANDED, "landedOnBase"))
    check("landed", "pr", 1, get(a, LANDED, "pr"))
    check("landed", "prState", "MERGED", get(a, LANDED, "prState"))
    check("landed", "mergedAt", "2026-09-10T00:00:00Z", get(a, LANDED, "mergedAt"))
    check("landed", "dirty", False, get(a, LANDED, "dirty"))
    check("landed", "ahead", 1, get(a, LANDED, "ahead"))
    check("landed", "unpushed", 0, get(a, LANDED, "unpushed"))
    check("open", "verdict (open PR beats content on base)", "open-pr", get(a, OPEN, "verdict"))
    check("open", "landedOnBase is still reported", True, get(a, OPEN, "landedOnBase"))
    check("open", "pr is the open one", 2, get(a, OPEN, "pr"))
    check("closed", "verdict", "closed-unmerged", get(a, CLOSED, "verdict"))
    check("closed", "landedOnBase", False, get(a, CLOSED, "landedOnBase"))
    check("local", "verdict (fork PR of the same name does not bind)", "no-pr-unpushed", get(a, LOCAL, "verdict"))
    check("local", "pr", None, get(a, LOCAL, "pr"))
    check("local", "unpushed", 1, get(a, LOCAL, "unpushed"))
    check("dirty", "verdict (untracked file, showUntrackedFiles=no, content on base)", "dirty", get(a, DIRTY, "verdict"))
    check("dirty", "dirty", True, get(a, DIRTY, "dirty"))
    check("late", "verdict (merged PR, commit after the squash)", "unlanded", get(a, LATE, "verdict"))
    check("detached", "verdict", "unknown", get(a, DETACHED, "verdict"))
    check("locked", "verdict", "unknown", get(a, LOCKED, "verdict"))
    check("locked", "landedOnBase (only the lock holds it back)", True, get(a, LOCKED, "landedOnBase"))
    check("badindex", "dirty is unknown when status cannot run", None, get(a, BADINDEX, "dirty"))
    check("badindex", "verdict", "unknown", get(a, BADINDEX, "verdict"))
    check("empty", "landedOnBase (ancestry says landed)", True, get(a, EMPTY, "landedOnBase"))
    check("empty", "ahead", 0, get(a, EMPTY, "ahead"))
    check("empty", "verdict (a feature not started is not a feature landed)", "no-work", get(a, EMPTY, "verdict"))

    print("2. the worktree the command runs from is never a candidate")
    a = audit("--repo", R, cwd=LANDED)
    check("current", "verdict", "current-worktree", get(a, LANDED, "verdict"))

    print("3. recent activity beats landed (default live window)")
    a = audit(env={"SPECKIT_GIT_LIVE_WINDOW_MIN": ""})
    check("live", "verdict", "in-use-by-another-session", get(a, LANDED, "verdict"))
    check("live", "landedOnBase is still reported", True, get(a, LANDED, "landedOnBase"))
    # trim() strips no '-': "-0" is not a number, so the default window holds.
    a = audit(env={"SPECKIT_GIT_LIVE_WINDOW_MIN": "-0"})
    check("live", "'-0' is not a window (default applies)", "in-use-by-another-session", get(a, LANDED, "verdict"))
    # ...and it does strip every JS whitespace character, U+2003 included.
    a = audit(env={"SPECKIT_GIT_LIVE_WINDOW_MIN": "\u20030\u2003"})
    check("live", "an em-space-padded 0 is a window of 0", "landed", get(a, LANDED, "verdict"))

    print("4. gh failure is never read as 'no PR'")
    a = audit(env={"FAKE_GH_RC": "1"})
    check("gh-fail", "exit code", 0, RC)
    check("gh-fail", "landed verdict", "unknown", get(a, LANDED, "verdict"))
    check("gh-fail", "local verdict", "unknown", get(a, LOCAL, "verdict"))
    check("gh-fail", "nothing is landed", 0, landed_count(a))
    write_raw(PRS, "not json")
    a = audit()
    check("gh-garbage", "nothing is landed", 0, landed_count(a))
    check("gh-garbage", "landed verdict", "unknown", get(a, LANDED, "verdict"))

    print("5. a PR listing that hits the cap is truncated, not complete")
    set_prs([*REAL_PRS, *(pr(100 + i, f"other-{i}", "MERGED") for i in range(1000))])
    a = audit()
    check("truncated", "landed verdict", "unknown", get(a, LANDED, "verdict"))
    check("truncated", "an open PR that was seen still counts", "open-pr", get(a, OPEN, "verdict"))
    set_prs(REAL_PRS)

    print("6. verify-landed UNKNOWN is never landed")
    a = audit("--base", "release-that-does-not-exist")
    check("unknown-base", "landedOnBase", None, get(a, LANDED, "landedOnBase"))
    check("unknown-base", "landed verdict", "unknown", get(a, LANDED, "verdict"))
    check("unknown-base", "nothing is landed", 0, landed_count(a))

    print("7. the audit refuses to guess outside a repository or on a typo")
    execute([sys.executable, f"{R}/ext/scripts/py/worktree-audit.py", "--repo", TMP])
    check("no-repo", "exit code", 2, RC)
    execute([sys.executable, f"{R}/ext/scripts/py/worktree-audit.py", "--al"])
    check("typo", "exit code", 2, RC)

    print("8. clean.py --all --force is refused; nothing is deleted")
    clean("--all", "--force")
    check("all-force", "exit code", 1, RC)
    contains("all-force", "--force is not allowed with --all", OUT)
    all_present("all-force")

    print("9. clean.py --all --dry-run lists and changes nothing")
    clean("--all", "--dry-run")
    check("dry-run", "exit code", 0, RC)
    contains("dry-run", f"would clean {LANDED}", OUT)
    contains("dry-run", "1 would be cleaned, 10 declined", OUT)
    all_present("dry-run")

    print("10. clean.py --all with gh failing cleans nothing")
    clean("--all", env={"FAKE_GH_RC": "1"})
    check("all-gh-fail", "exit code", 0, RC)
    contains("all-gh-fail", "cleaned 0, failed 0, declined 11", OUT)
    all_present("all-gh-fail")

    print("11. clean.py --all started from the landed worktree does not delete it")
    clean("--all", cwd=LANDED)
    contains("all-from-landed", "current-worktree", OUT)
    all_present("all-from-landed")

    print("12. the per-worktree clean re-runs the gate and carries no --force, whatever the audit said")
    # A lying audit: every candidate is 'landed'. The single-target path must still refuse
    # the unlanded branch, and the one whose only unlanded work is an untracked file.
    AUDIT = f"{R}/ext/scripts/py/worktree-audit.py"
    pairs = json.dumps([[CLOSED, "closed"], [DIRTY, "dirty"], [LOCAL, "local"]])
    write_raw(
        AUDIT,
        f"import json\nfor path, branch in {pairs}:\n"
        '    print(json.dumps({"path": path, "branch": branch, "verdict": "landed", "reason": "stub"}))\n',
    )
    clean("--all")
    check("lying-audit", "exit code", 1, RC)
    contains("lying-audit", "cleaned 0, failed 3, declined 0", OUT)
    contains("lying-audit", "refusing to discard uncommitted changes", OUT)
    contains("lying-audit", "its work is not provably on main", OUT)
    all_present("lying-audit")
    for b in ["closed", "dirty", "local"]:
        check("lying-audit", f"kept branch {b}", True, git(R, "show-ref", "--verify", "--quiet", f"refs/heads/{b}"))
    write_raw(AUDIT, "this is not an audit")
    clean("--all")
    check("broken-audit", "exit code", 1, RC)
    all_present("broken-audit")
    git(R, "checkout", "-q", "--", "ext/scripts/py/worktree-audit.py")

    print("13. a worktree on the base branch is never swept (primary on another branch, no remote)")
    R2 = f"{TMP}/repo2"
    MAINWT = f"{TMP}/wts/repo2-main"
    os.mkdir(R2)
    git(R2, "init", "-q", "-b", "main")
    git(R2, "config", "user.email", "t@t")
    git(R2, "config", "user.name", "t")
    copy_scripts(f"{R2}/ext/scripts/py")
    commit_all(R2, "base")
    git(R2, "checkout", "-q", "-b", "dev")
    git(R2, "worktree", "add", "-q", MAINWT, "main")
    write(f"{MAINWT}/main-only.txt", "exists nowhere else")
    commit_all(MAINWT, "main-only commit")
    main_sha = subprocess.run(["git", "-C", R2, "rev-parse", "main"], capture_output=True, encoding="utf-8", errors="replace").stdout.strip()
    NOPRS = f"{TMP}/no-prs.json"
    write_raw(NOPRS, "[]")
    o2 = {"cwd": R2, "env": {"FAKE_GH_JSON": NOPRS}}
    a = audit(**o2)
    check("base-branch", "verdict", "base-branch", get(a, MAINWT, "verdict"))
    a = audit("--base", "refs/heads/main", **o2)
    check("base-branch", "verdict when the base is spelled as a full ref", "base-branch", get(a, MAINWT, "verdict"))
    execute([sys.executable, f"{R2}/ext/scripts/py/clean.py", "--all"], **o2)
    check("base-branch", "exit code", 0, RC)
    contains("base-branch", "cleaned 0, failed 0, declined 2", OUT)
    check("base-branch", "worktree survives", True, os.path.exists(MAINWT))
    check(
        "base-branch",
        "main still holds its commit",
        main_sha,
        subprocess.run(["git", "-C", R2, "rev-parse", "--verify", "--quiet", "refs/heads/main"], capture_output=True, encoding="utf-8", errors="replace").stdout.strip(),
    )

    print("14. clean.py --all cleans the landed worktree and only that one")
    clean("--all")
    check("all", "exit code", 0, RC)
    check("all", "landed worktree removed", False, os.path.exists(LANDED))
    check("all", "landed branch deleted", False, git(R, "show-ref", "--verify", "--quiet", "refs/heads/landed"))
    for p, v in [
        (OPEN, "open-pr"),
        (CLOSED, "closed-unmerged"),
        (LOCAL, "no-pr-unpushed"),
        (DIRTY, "dirty"),
        (LATE, "unlanded"),
        (DETACHED, "unknown"),
        (LOCKED, "unknown"),
        (BADINDEX, "unknown"),
        (EMPTY, "no-work"),
    ]:
        check("all", f"kept {v} worktree", True, os.path.exists(p))
        contains("all", f"declined {p} ", OUT)
        contains("all", f": {v} — ", OUT)
    for b in ["open", "closed", "local", "dirty", "late", "locked", "badindex", "empty"]:
        check("all", f"kept branch {b}", True, git(R, "show-ref", "--verify", "--quiet", f"refs/heads/{b}"))
    contains("all", "cleaned 1, failed 0, declined 10", OUT)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if fail == 0 else "FAILURES")
sys.exit(fail)
