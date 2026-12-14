#!/usr/bin/env python3
"""Checks the git extension's supersede check (pr-supersede-check.py): before the
base is merged into a stale PR, has the base already shipped the work (issue #101)?
Usage: python3 test-pr-supersede-check.py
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

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/git/scripts/py/pr-supersede-check.py")
TMP = os.path.realpath(tempfile.mkdtemp(prefix="pr-supersede-"))
fail = 0


def s(v) -> str:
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


def git(r: str, *args: str) -> str:
    p = subprocess.run(["git", "-C", r, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {r}")
    return p.stdout.strip()


def write(r: str, path: str, text: str) -> None:
    full = os.path.join(r, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(f"{text}\n")


def commit_all(r: str, msg: str) -> None:
    git(r, "add", "-A")
    git(r, "commit", "-qm", msg)


def new_repo(r: str) -> str:
    os.makedirs(r, exist_ok=True)
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    write(r, "web/app.ts", "base")
    write(r, "functions/index.ts", "base")
    commit_all(r, "base")
    return r


OUT = ""
RC = 0


def execute(env: dict, args: list[str]) -> None:
    global OUT, RC
    p = subprocess.run([sys.executable, CHECK, *args], capture_output=True, encoding="utf-8", errors="replace", env={**os.environ, **env})
    OUT = re.sub(r"\n+\Z", "", p.stdout + p.stderr)
    RC = p.returncode


def run(env: dict, *args: str) -> None:
    execute(env, [*args, "--no-fetch"])


def run_fetching(*args: str) -> None:
    execute({}, list(args))


def verdict() -> str:
    return OUT.split("\n")[0].split(":")[0]


try:
    print("1. base shipped the same new files independently -> SUPERSEDED (the #392 shape)")
    R = new_repo(f"{TMP}/shipped")
    git(R, "checkout", "-qb", "pr")
    write(R, "web/player.ts", "the PR's player page")
    write(R, "functions/player.ts", "the PR's endpoint")
    write(R, "web/only-pr.ts", "nobody else wrote this")
    write(R, "web/app.ts", "the PR links to the page")
    commit_all(R, "player page")
    git(R, "checkout", "-q", "main")
    write(R, "web/player.ts", "main's player page")
    write(R, "functions/player.ts", "main's endpoint")
    commit_all(R, "Players in the backoffice (#379)")
    write(R, "web/app.ts", "main moved on")
    commit_all(R, "unrelated edit to a file that already existed")
    run({}, "pr", "--repo", R)
    check("shipped", "exit code", 1, RC)
    check("shipped", "verdict", "SUPERSEDED", verdict())
    contains("shipped", "Players in the backoffice (#379)", OUT)
    contains("shipped", "2 of the 3 file(s)", OUT)
    contains("shipped", "2 add/add", OUT)
    check("shipped", "names the unrelated commit", False, "unrelated edit" in OUT)

    print("2. --json carries the issue's fields")
    run({}, "pr", "--repo", R, "--json")
    check("json", "exit code", 1, RC)
    j = json.loads(OUT)
    check("json", "verdict", "SUPERSEDED", j["verdict"])
    check("json", "commitsBehind", 2, j["commitsBehind"])
    check("json", "mergeBase", git(R, "rev-parse", "--short", "main~2"), j["mergeBase"])
    check("json", "filesAddedByPr", "functions/player.ts,web/only-pr.ts,web/player.ts", ",".join(j["filesAddedByPr"]))
    check("json", "mainCommitsTouchingThoseFiles", 1, len(j["mainCommitsTouchingThoseFiles"]))
    check("json", "commit sha", git(R, "rev-parse", "--short", "main~1"), j["mainCommitsTouchingThoseFiles"][0]["sha"])
    check("json", "addAddConflicts", 2, j["addAddConflicts"])
    check("json", "conflictedFiles (the modify/modify counts too)", 3, j["conflictedFiles"])

    print("3. base moved on elsewhere, even in files the PR modifies -> CLEAR")
    R = new_repo(f"{TMP}/behind")
    git(R, "checkout", "-qb", "pr")
    write(R, "web/new.ts", "new")
    write(R, "web/app.ts", "pr edit")
    commit_all(R, "pr")
    git(R, "checkout", "-q", "main")
    write(R, "web/app.ts", "main edit")
    write(R, "web/other.ts", "other")
    commit_all(R, "main moved")
    run({}, "pr", "--repo", R)
    check("behind", "exit code", 0, RC)
    check("behind", "verdict", "CLEAR", verdict())
    contains("behind", "1 commit(s) behind", OUT)

    print("4. a PR that adds nothing, and one not behind at all -> CLEAR")
    run({}, "main", "--repo", R)
    check("self", "exit code", 0, RC)
    check("self", "verdict", "CLEAR", verdict())

    print("5. base added the file byte-identically -> SUPERSEDED, with no add/add conflict")
    R = new_repo(f"{TMP}/identical")
    git(R, "checkout", "-qb", "pr")
    write(R, "web/new.ts", "same")
    commit_all(R, "pr")
    git(R, "checkout", "-q", "main")
    write(R, "web/new.ts", "same")
    commit_all(R, "main ships it")
    run({}, "pr", "--repo", R, "--json")
    check("identical", "exit code", 1, RC)
    check("identical", "addAddConflicts", 0, json.loads(OUT)["addAddConflicts"])

    print("6. overlap only under an excluded path -> CLEAR")
    R = new_repo(f"{TMP}/excluded")
    git(R, "checkout", "-qb", "pr")
    write(R, "graphify-out/graph.json", "pr build")
    commit_all(R, "graph")
    git(R, "checkout", "-q", "main")
    write(R, "graphify-out/graph.json", "ci build")
    commit_all(R, "ci graph")
    run({}, "pr", "--repo", R)
    check("excluded-off", "exit code (not excluded yet)", 1, RC)
    run({}, "pr", "--repo", R, "--exclude", "graphify-out")
    check("excluded-on", "exit code", 0, RC)
    run({}, "pr", "--repo", R, "--exclude", "")
    check("excluded-empty", "exit code (an empty exclude matches everything)", 2, RC)
    check("excluded-empty", "verdict", "UNKNOWN", verdict())
    write(R, ".specify/extensions/git/git-config.yml", "commit_exclude:\n  - graphify-out/")
    run({}, "pr", "--repo", R)
    check("commit_exclude", "exit code (read from git-config.yml)", 0, RC)

    print("7. what cannot be answered is UNKNOWN, never CLEAR")
    run({}, "no-such-branch", "--repo", R)
    check("unknown-branch", "exit code", 2, RC)
    check("unknown-branch", "verdict", "UNKNOWN", verdict())
    run({}, "pr", "--repo", R, "--base", "release-that-does-not-exist")
    check("unknown-base", "exit code", 2, RC)
    check("unknown-base", "verdict", "UNKNOWN", verdict())
    run({}, "pr", "--repo", f"{TMP}/nowhere")
    check("no-repo", "exit code", 2, RC)
    git(R, "checkout", "-q", "--orphan", "island")
    commit_all(R, "unrelated history")
    run({}, "island", "--repo", R)
    check("unrelated", "exit code", 2, RC)
    check("unrelated", "verdict", "UNKNOWN", verdict())
    run({}, "pr", "--repo", R, "--bogus")
    check("bad-option", "exit code", 2, RC)
    check("bad-option", "verdict on stdout", "UNKNOWN", verdict())
    run({}, "--repo", R)
    check("no-target", "exit code", 2, RC)

    print("8. a PR number is resolved through gh to its head sha and base")
    R = f"{TMP}/shipped"
    BIN = f"{TMP}/bin"
    os.mkdir(BIN)

    def fake_gh(body: str) -> None:
        with open(f"{BIN}/gh", "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\n{body}\n")
        os.chmod(f"{BIN}/gh", 0o755)

    PATH = f"{BIN}:{os.environ.get('PATH', '')}"
    fake_gh(f"""echo '{{"headRefOid":"{git(R, "rev-parse", "pr")}","baseRefName":"main"}}'""")
    run({"PATH": PATH}, "392", "--repo", R)
    check("pr-number", "exit code", 1, RC)
    check("pr-number", "verdict", "SUPERSEDED", verdict())
    contains("pr-number", "#392", OUT)
    git(R, "branch", "release", "main~2")
    fake_gh(f"""echo '{{"headRefOid":"{git(R, "rev-parse", "pr")}","baseRefName":"release"}}'""")
    run({"PATH": PATH}, "392", "--repo", R)
    check("pr-base", "exit code (the PR's own base, not main)", 0, RC)
    contains("pr-base", "behind release", OUT)
    fake_gh("exit 1")
    run({"PATH": PATH}, "392", "--repo", R)
    check("pr-unreadable", "exit code", 2, RC)
    check("pr-unreadable", "verdict", "UNKNOWN", verdict())
    fake_gh("""echo '{"headRefOid":"0123456789012345678901234567890123456789","baseRefName":"main"}'""")
    run({"PATH": PATH}, "392", "--repo", R)
    check("pr-head-absent", "exit code", 2, RC)
    check("pr-head-absent", "verdict", "UNKNOWN", verdict())
    # JSON.parse rejects NaN: a view gh could not have produced is unreadable, not a pass.
    fake_gh(f"""echo '{{"headRefOid":"{git(R, "rev-parse", "pr")}","baseRefName":"main","x":NaN}}'""")
    run({"PATH": PATH}, "392", "--repo", R)
    check("pr-nan", "exit code", 2, RC)
    check("pr-nan", "verdict", "UNKNOWN", verdict())

    print("9. added paths are literal paths, never pathspecs")
    R = new_repo(f"{TMP}/literal")
    git(R, "checkout", "-qb", "magic")
    write(R, ":colon.ts", "pr")
    commit_all(R, "pr")
    git(R, "checkout", "-qb", "glob", "main")
    write(R, "r/[id].ts", "pr")
    commit_all(R, "pr")
    git(R, "checkout", "-q", "main")
    write(R, ":colon.ts", "main")
    write(R, "r/i.ts", "main")
    commit_all(R, "main")
    run({}, "magic", "--repo", R)
    check("magic-path", "exit code (same ':' path on both sides)", 1, RC)
    run({}, "glob", "--repo", R)
    check("glob-path", "exit code (base file merely matches the glob)", 0, RC)

    print("10. the remote is the truth: a stale local branch, an unreachable origin, a hostile base")
    O = f"{TMP}/origin.git"
    git(TMP, "clone", "-q", "--bare", f"{TMP}/shipped", O)
    R = f"{TMP}/clone"
    git(TMP, "clone", "-q", O, R)
    git(R, "branch", "pr", "origin/main~2")
    run({}, "pr", "--repo", R)
    check("stale-local", "exit code (origin/pr decides)", 1, RC)
    contains("stale-local", "checking origin's", OUT)
    run_fetching("pr", "--repo", R)
    check("fetch-ok", "exit code", 1, RC)
    PWNED = f"{TMP}/pwned"
    run_fetching("pr", "--repo", R, "--base", f"--upload-pack=touch {PWNED};")
    check("dash-base", "exit code", 2, RC)
    check("dash-base", "verdict", "UNKNOWN", verdict())
    check("dash-base", "ran the injected command", False, os.path.exists(PWNED))
    git(R, "remote", "set-url", "origin", f"{TMP}/gone.git")
    run_fetching("pr", "--repo", R)
    check("fetch-failed", "exit code (a stale origin/main is not an answer)", 2, RC)
    check("fetch-failed", "verdict", "UNKNOWN", verdict())
    contains("fetch-failed", "--no-fetch", OUT)
    run({}, "pr", "--repo", R)
    check("no-fetch", "exit code (local copy accepted on request)", 1, RC)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("FAILED" if fail else "all pr-supersede-check checks passed")
sys.exit(fail)
