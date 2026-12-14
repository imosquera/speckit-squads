#!/usr/bin/env python3
"""Checks the git extension's landed gate (verify-landed.py) and that clean.py
fails closed on it. Squash merges break ancestry, so content decides (issue #49).
Usage: python3 test-verify-landed.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/git/scripts/py")
VERIFY = os.path.join(SRC, "verify-landed.py")
# Physical path: git reports resolved worktree paths and macOS $TMPDIR is a symlink.
TMP = os.path.realpath(tempfile.mkdtemp(prefix="verify-landed-"))
fail = 0


def s(v) -> str:  # String(v) for the values these checks compare
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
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


DIRS = ["functions", "web", "infra", "specs"]


# One commit in each of several dirs, so a check that narrows to one dir shows up.
def new_repo(r: str) -> str:
    os.makedirs(r, exist_ok=True)
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    for d in DIRS:
        os.makedirs(f"{r}/{d}", exist_ok=True)
        write(f"{r}/{d}/f.txt", "base")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    return r


def commit_all(r: str, msg: str) -> bool:
    return git(r, "add", "-A") and git(r, "commit", "-qm", msg)


def squash_into(r: str, br: str, msg: str) -> bool:
    return git(r, "checkout", "-q", "main") and git(r, "merge", "--squash", "-q", br) and git(r, "commit", "-qm", msg)


OUT = ""
RC = 0


def execute(cmd: list[str], cwd: str | None = None) -> None:
    global OUT, RC
    p = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", cwd=cwd)
    OUT = re.sub(r"\n+\Z", "", p.stdout + p.stderr)
    RC = p.returncode


def run(*args: str) -> None:
    execute([sys.executable, VERIFY, *args, "--no-fetch"])


# First word of the first line, matched whole: NOT-LANDED contains LANDED.
def verdict() -> str:
    return OUT.split("\n")[0].split(":")[0]


try:
    print("1. squash-merged branch -> LANDED (ancestry says otherwise, content does not)")
    R = new_repo(f"{TMP}/squash")
    git(R, "checkout", "-qb", "feat")
    for d in DIRS:
        write(f"{R}/{d}/f.txt", "work")
    commit_all(R, "feature work")
    squash_into(R, "feat", "feat (#1)")
    check("squash", "precondition: not an ancestor", False, git(R, "merge-base", "--is-ancestor", "feat", "main"))
    run("feat", "--repo", R)
    check("squash", "exit code", 0, RC)
    check("squash", "verdict", "LANDED", verdict())

    print("2. commit pushed after the squash -> NOT-LANDED (the near-miss from #49)")
    git(R, "checkout", "-q", "feat")
    write(f"{R}/infra/late.txt", "stranded")
    commit_all(R, "late fix")
    git(R, "checkout", "-q", "main")
    run("feat", "--repo", R)
    check("stranded", "exit code", 1, RC)
    check("stranded", "verdict", "NOT-LANDED", verdict())
    contains("stranded", "infra/late.txt", OUT)

    print("3. never-merged branch -> NOT-LANDED")
    R = new_repo(f"{TMP}/never")
    git(R, "checkout", "-qb", "solo")
    write(f"{R}/web/only-here.txt", "mine")
    commit_all(R, "solo")
    git(R, "checkout", "-q", "main")
    run("solo", "--repo", R)
    check("unmerged", "exit code", 1, RC)
    contains("unmerged", "web/only-here.txt", OUT)

    print("4. true merge -> LANDED via ancestry")
    R = new_repo(f"{TMP}/merged")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/web/f.txt", "work")
    commit_all(R, "work")
    git(R, "checkout", "-q", "main")
    git(R, "merge", "-q", "--no-ff", "-m", "merge", "feat")
    run("feat", "--repo", R)
    check("merge", "exit code", 0, RC)
    contains("merge", "ancestor", OUT)

    print("5. rebase-and-merge -> LANDED (new shas, identical content)")
    R = new_repo(f"{TMP}/rebase")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/functions/f.txt", "work")
    commit_all(R, "work")
    git(R, "checkout", "-q", "main")
    write(f"{R}/specs/f.txt", "other")
    commit_all(R, "other")
    git(R, "cherry-pick", "feat")
    run("feat", "--repo", R)
    check("rebase", "exit code", 0, RC)
    check("rebase", "verdict", "LANDED", verdict())

    print("6. base moved on independently -> still LANDED (the gate must not cry wolf)")
    write(f"{R}/web/f.txt", "more")
    commit_all(R, "unrelated main work")
    run("feat", "--repo", R)
    check("moved-base", "exit code", 0, RC)

    print("7. unknown branch -> UNKNOWN, and UNKNOWN refuses")
    run("no-such-branch", "--repo", R)
    check("unknown-branch", "exit code", 2, RC)
    check("unknown-branch", "verdict", "UNKNOWN", verdict())
    contains("unknown-branch", "do not delete", OUT)

    print("8. unresolvable base -> UNKNOWN, never a pass")
    run("feat", "--repo", R, "--base", "release-that-does-not-exist")
    check("unknown-base", "exit code", 2, RC)
    check("unknown-base", "verdict", "UNKNOWN", verdict())

    print("9. differences confined to an excluded path -> LANDED")
    R = new_repo(f"{TMP}/excluded")
    git(R, "checkout", "-qb", "feat")
    os.mkdir(f"{R}/graphify-out")
    write(f"{R}/graphify-out/graph.json", "generated")
    commit_all(R, "graph")
    git(R, "checkout", "-q", "main")
    run("feat", "--repo", R)
    check("excluded-off", "exit code (not excluded yet)", 1, RC)
    run("feat", "--repo", R, "--exclude", "graphify-out")
    check("excluded-on", "exit code", 0, RC)

    print("10. --json emits a machine-readable verdict")
    R = new_repo(f"{TMP}/json")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/web/f.txt", "w")
    commit_all(R, "w")
    squash_into(R, "feat", "feat (#2)")
    run("feat", "--repo", R, "--json")
    check("json", "exit code", 0, RC)
    check(
        "json",
        "line",
        '{"landed": true, "verdict": "LANDED", "branch": "feat", "base": "main", "via": "content", "paths_checked": 1}',
        OUT,
    )

    print("11. squash landed on the fetched origin/main while local main is stale -> LANDED")
    R = new_repo(f"{TMP}/stale-base")
    bare = f"{TMP}/stale-base-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare])
    git(R, "remote", "add", "origin", bare)
    pre = subprocess.run(["git", "-C", R, "rev-parse", "main"], capture_output=True, encoding="utf-8", errors="replace").stdout.strip()
    git(R, "checkout", "-qb", "feat")
    for d in DIRS:
        write(f"{R}/{d}/f.txt", "work")
    commit_all(R, "feature work")
    squash_into(R, "feat", "feat (#11)")
    git(R, "push", "-q", "origin", "main")
    git(R, "reset", "-q", "--hard", pre)
    run("feat", "--repo", R)
    check("stale-base", "exit code", 0, RC)
    check("stale-base", "verdict", "LANDED", verdict())
    contains("stale-base", "origin/main", OUT)

    print("12. path changed then reverted after the squash -> NOT-LANDED")
    R = new_repo(f"{TMP}/reverted")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/functions/f.txt", "work")
    write(f"{R}/web/f.txt", "work")
    commit_all(R, "change f and g")
    squash_into(R, "feat", "feat (#12)")
    git(R, "checkout", "-q", "feat")
    write(f"{R}/functions/f.txt", "base")
    commit_all(R, "revert functions/f.txt")
    git(R, "checkout", "-q", "main")
    run("feat", "--repo", R)
    check("reverted", "exit code", 1, RC)
    check("reverted", "verdict", "NOT-LANDED", verdict())
    contains("reverted", "functions/f.txt", OUT)

    # --- clean.py: the gate must fail closed, not skip ---
    def clean_repo(r: str) -> str:
        new_repo(r)
        shutil.copytree(SRC, f"{r}/ext/scripts/py", ignore=shutil.ignore_patterns("__pycache__"))
        commit_all(r, "scripts")
        return r

    def run_clean(r: str, *args: str, cwd: str | None = None) -> None:
        execute([sys.executable, f"{r}/ext/scripts/py/clean.py", *args], cwd)

    print("13. clean.py on a detached HEAD carrying unlanded work -> refuse")
    R = clean_repo(f"{TMP}/clean-detached")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/infra/late.txt", "stranded")
    commit_all(R, "late fix")
    git(R, "checkout", "-q", "main")
    git(R, "checkout", "-q", "--detach", "feat")
    run_clean(R, "--worktree", R)
    check("detached", "exit code", 1, RC)
    contains("detached", "refusing", OUT)
    run_clean(R, "--worktree", R, "--force")
    check("detached-force", "exit code (--force is the escape hatch)", 0, RC)

    print("14. clean.py with a verifier it cannot run -> refuse")
    R = clean_repo(f"{TMP}/clean-noverify")
    git(R, "checkout", "-qb", "feat")
    write(f"{R}/infra/late.txt", "stranded")
    commit_all(R, "late fix")
    os.remove(f"{R}/ext/scripts/py/verify-landed.py")
    commit_all(R, "verifier gone")
    run_clean(R, "--worktree", R)
    check("no-verifier", "exit code", 1, RC)
    contains("no-verifier", "verify-landed.py is missing", OUT)

    print("15. clean.py --spec with a trailing slash targets that spec's worktree, not the cwd's checkout")
    R = clean_repo(f"{TMP}/clean-spec-slash")
    WT = f"{TMP}/clean-spec-slash-wt"
    git(R, "worktree", "add", "-q", "-b", "001-x", WT)
    os.makedirs(f"{WT}/specs/001-x", exist_ok=True)
    write(f"{WT}/specs/001-x/spec.md", "spec")
    write(f"{WT}/infra/late.txt", "stranded")
    commit_all(WT, "unlanded feature work")
    # Started from the primary checkout (on main, landed by definition): a slash
    # that dropped the --spec branch would verify and clean `main` here instead.
    run_clean(R, "--spec", f"{WT}/specs/001-x/", "--no-fetch", cwd=R)
    check("spec-slash", "exit code", 1, RC)
    contains("spec-slash", "refusing to clean branch '001-x'", OUT)
    check("spec-slash", "worktree still there", True, os.path.isdir(f"{WT}/specs/001-x"))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if fail == 0 else "FAILURES")
sys.exit(fail)
