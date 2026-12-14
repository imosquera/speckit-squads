#!/usr/bin/env python3
"""How seed-graph.py treats graphify-out/ in version control:
  no graph anywhere -> skipped, nothing written (#118)
  untracked graph   -> excluded in info/exclude (a rebuild is never committed)
  tracked graph     -> left visible: no exclude, no skip-worktree; earlier hiding healed
Every worktree creation re-runs it, so each run must be idempotent.
Usage: ./test-graph-tracking.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/git/scripts/py/seed-graph.py")
TMP = tempfile.mkdtemp(prefix="graph-tracking-")
fail = 0


def expect(name: str, cond: bool) -> None:
    global fail
    if cond:
        print(f"  ok: {name}")
    else:
        print(f"  FAIL: {name}", file=sys.stderr)
        fail = 1


def git(d: str, *args: str) -> str:
    r = subprocess.run(["git", "-C", d, *args], capture_output=True, encoding="utf-8", errors="replace")
    return re.sub(r"\n+\Z", "", r.stdout)


os.makedirs(f"{TMP}/fakebin")
with open(f"{TMP}/fakebin/graphify", "w", encoding="utf-8", newline="") as f:
    f.write("#!/usr/bin/env bash\nexit 0\n")
os.chmod(f"{TMP}/fakebin/graphify", 0o755)


def run(t: str) -> str:
    r = subprocess.run(
        [sys.executable, SEED, t],
        env={**os.environ, "PATH": f"{TMP}/fakebin:{os.environ.get('PATH', '')}"},
        capture_output=True,
        encoding="utf-8", errors="replace",
    )
    return r.stdout + r.stderr


def write(p: str, s: str) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def mkrepo(d: str, tracked: bool = False) -> None:
    os.makedirs(d, exist_ok=True)
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    write(f"{d}/a.txt", "hi\n")
    git(d, "add", "a.txt")
    if tracked:
        os.makedirs(f"{d}/graphify-out")
        write(f"{d}/graphify-out/graph.json", "{}\n")
        git(d, "add", "graphify-out")
    git(d, "commit", "-qm", "one")


def target(r: str) -> str:
    """seed-graph is exercised in a linked worktree, where it really runs."""
    git(r, "worktree", "add", "-q", f"{r}.wt", "-b", "wt")
    return f"{r}.wt"


def exclude_of(t: str) -> str:
    return f"{git(t, 'rev-parse', '--path-format=absolute', '--git-common-dir')}/info/exclude"


def stanza_count(t: str) -> int:
    try:
        with open(exclude_of(t), encoding="utf-8", errors="replace", newline="") as f:
            return sum(1 for l in f.read().split("\n") if l == "graphify-out/")
    except OSError:
        return 0


def skipped_count(t: str) -> int:
    return sum(1 for l in git(t, "ls-files", "-v", "--", "graphify-out").split("\n") if l.startswith("S "))


def plant_old_install(t: str) -> None:
    """what an earlier run left behind in a tracked repo"""
    with open(exclude_of(t), "a", encoding="utf-8", newline="") as f:
        f.write(
            "# a line the user wrote\n*.log\n\n# Local knowledge graph — rebuilt per checkout, never committed.\n"
            "# A committed graph makes the freshness gate report STALE forever.\ngraphify-out/\n"
        )
    git(t, "update-index", "--skip-worktree", "--", *git(t, "ls-files", "--", "graphify-out").split("\n"))


try:
    print("no graph anywhere -> skipped, nothing written")
    R = f"{TMP}/nograph"
    mkrepo(R)
    T = target(R)
    out = run(T)
    expect("says it keeps no graph", "keeps no graph" in out)
    expect("no exclude stanza", stanza_count(T) == 0)

    print("untracked graph -> excluded, idempotently")
    R = f"{TMP}/untracked"
    mkrepo(R)
    os.makedirs(f"{R}/graphify-out")
    T = target(R)
    run(T)
    run(T)
    expect("exclude stanza written once", stanza_count(T) == 1)

    print("tracked graph -> no exclude, no skip-worktree")
    R = f"{TMP}/tracked"
    mkrepo(R, True)
    T = target(R)
    out = run(T)
    run(T)
    expect("no exclude stanza", stanza_count(T) == 0)
    expect("no skip-worktree", skipped_count(T) == 0)
    expect("says it was left tracked", "left tracked" in out)
    expect("no .graphify_root warning", "WARNING" not in out)

    print("tracked graph hidden by an earlier run -> healed")
    R = f"{TMP}/healed"
    mkrepo(R, True)
    T = target(R)
    plant_old_install(T)
    expect("precondition: hidden", skipped_count(T) == 1 and stanza_count(T) == 1)
    run(T)
    expect("our stanza removed", stanza_count(T) == 0)
    with open(exclude_of(T), encoding="utf-8", errors="replace", newline="") as f:
        expect("user exclude lines kept", "*.log" in f.read().split("\n"))
    expect("skip-worktree cleared", skipped_count(T) == 0)

    print("tracked graphify-out/.graphify_root -> warning, never untracked")
    R = f"{TMP}/root"
    mkrepo(R, True)
    write(f"{R}/graphify-out/.graphify_root", f"{R}\n")
    git(R, "add", "-f", "graphify-out/.graphify_root")
    git(R, "commit", "-qm", "root")
    T = target(R)
    out = run(T)
    expect("warns with the fix", "git rm --cached graphify-out/.graphify_root" in out)
    expect("still tracked", git(T, "ls-files", "--", "graphify-out/.graphify_root") != "")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

if fail == 0:
    print("graph tracking check: ok")
else:
    print("graph tracking check: FAILED", file=sys.stderr)
sys.exit(fail)
