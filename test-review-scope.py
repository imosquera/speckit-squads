#!/usr/bin/env python3
"""Check that detect-changed-files.py reports the scope a reviewer must be given:
the absolute worktree root and the exact diff base, for local changes (Modes
A/B) and for a pull request (Mode C, `--pr <N>`, with `gh` stubbed on PATH).
Without them a reviewer can review an unrelated checkout and look clean (#52).
Also checks the iOS/Xcode noise filter: project.pbxproj, asset catalogs,
xcuserdata and snapshot images go to ignored_files; Package.swift never does.
And the Go vendor filter: a vendor/ tree goes to ignored_files only when its
vendor/modules.txt changed too; go.mod and go.sum never do.

Usage: python3 test-review-scope.py
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

DETECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/review/scripts/py/detect-changed-files.py")
TMP = tempfile.mkdtemp(prefix="review-scope.")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
fail = 0


def check(what: str, expected: str, actual: Any) -> None:
    global fail
    if expected == actual:
        print(f"  ok: {what}")
    else:
        print(f"  FAIL: {what} — expected '{expected}', got '{actual}'", file=sys.stderr)
        fail = 1


def sh(cmd: list[str], cwd: str | None = None, env: dict[str, str] | None = None) -> tuple[int, str]:
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout.rstrip("\n")


def git(d: str, *args: str) -> str:
    return sh(["git", "-C", d, *args])[1]


class Detected:
    def __init__(self, rc: int, out: str, j: dict[str, Any]) -> None:
        self.rc, self.out, self.j = rc, out, j


def detect(cwd: str, args: list[str] | None = None, env: dict[str, str] | None = None) -> Detected:
    rc, out = sh([sys.executable, DETECT, "--json", *(args or [])], cwd, env)
    try:
        j = json.loads(out)
        if not isinstance(j, dict):
            j = {}
    except ValueError:
        j = {}
    return Detected(rc, out, j)


def append(p: str, text: str) -> None:
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(text)


def write(p: str, text: str) -> None:
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


REPO = os.path.join(TMP, "repo")
os.mkdir(REPO)
git(REPO, "init", "-q", "-b", "main")
git(REPO, "config", "user.email", "t@t")
git(REPO, "config", "user.name", "t")
write(os.path.join(REPO, "a.txt"), "base\n")
git(REPO, "add", "-A")
git(REPO, "commit", "-qm", "base")
# origin/main is what the detector resolves the merge-base against
git(REPO, "remote", "add", "origin", REPO)
git(REPO, "update-ref", "refs/remotes/origin/main", "main")
BASE = git(REPO, "rev-parse", "main")
TOP = git(REPO, "rev-parse", "--show-toplevel")

# --- Mode A: feature branch ---
git(REPO, "checkout", "-qb", "feat")
append(os.path.join(REPO, "a.txt"), "change\n")
git(REPO, "commit", "-qam", "change")
o = detect(REPO)
check("mode A repo_root is the worktree root", TOP, o.j.get("repo_root"))
check("mode A diff_base is the merge-base", BASE, o.j.get("diff_base"))
check("mode A diff_base resolves", "a.txt", git(REPO, "diff", "--name-only", o.j.get("diff_base", "")))

# Two-dot diff against the base reaches the working tree; three-dot would drop it.
append(os.path.join(REPO, "b.txt"), "uncommitted\n")
git(REPO, "add", "b.txt")
o = detect(REPO)
check("diff_base covers staged work", "a.txt\nb.txt", git(REPO, "diff", "--name-only", o.j.get("diff_base", "")))
git(REPO, "reset", "-q")
os.remove(os.path.join(REPO, "b.txt"))
os.mkdir(os.path.join(REPO, "sub"))
check("repo_root ignores caller cwd", TOP, detect(os.path.join(REPO, "sub")).j.get("repo_root"))

# --- Mode B: on the default branch, uncommitted only ---
git(REPO, "checkout", "-q", "main")
append(os.path.join(REPO, "a.txt"), "dirty\n")
o = detect(REPO)
check("mode B repo_root still reported", TOP, o.j.get("repo_root"))
check("mode B diff_base is empty", "", o.j.get("diff_base"))

# Untracked files appear in no diff, so changed_files must carry them.
git(REPO, "checkout", "-q", "--", "a.txt")
write(os.path.join(REPO, "brand-new.txt"), "new\n")
o = detect(REPO)
if '"brand-new.txt"' in o.out:
    print("  ok: untracked-only change set is still reported")
else:
    print("  FAIL: untracked-only change set missing from changed_files", file=sys.stderr)
    fail = 1
check("untracked-only diff is empty (so the file list must carry it)", "", git(REPO, "diff", "--name-only", "HEAD"))

# --- Mode C: --pr <N>, with `gh` stubbed on PATH ---
# The stub answers `gh pr view --jq ".a, .b"` from $STUB_VIEW and
# `gh pr diff --name-only` from $STUB_DIFF; STUB_FAIL=1 makes every call fail.
STUBBIN = os.path.join(TMP, "bin")
os.mkdir(STUBBIN)
write(os.path.join(STUBBIN, "gh"), f"""#!{sys.executable}
import json, os, sys
a = sys.argv[1:]
if os.environ.get("STUB_FAIL") == "1":
    print("gh: HTTP 404: Not Found", file=sys.stderr); sys.exit(1)
def js(x):
    return "true" if x is True else "false" if x is False else "undefined" if x is None else str(x)
if a[:2] == ["pr", "view"]:
    v = json.loads(os.environ.get("STUB_VIEW", "{{}}"))
    jq = a[a.index("--jq") + 1] if "--jq" in a else ""
    for k in jq.split(","):
        print(js(v.get(k.strip()[1:])))
elif a[:2] == ["pr", "diff"]:
    print(os.environ.get("STUB_DIFF", ""))
else:
    print("stub gh: unexpected " + " ".join(a), file=sys.stderr); sys.exit(1)
""")
os.chmod(os.path.join(STUBBIN, "gh"), 0o755)

ORIGIN, SEED, CLONE = os.path.join(TMP, "origin.git"), os.path.join(TMP, "seed"), os.path.join(TMP, "clone")
sh(["git", "init", "-q", "--bare", "-b", "main", ORIGIN])
sh(["git", "clone", "-q", ORIGIN, SEED])
git(SEED, "config", "user.email", "t@t")
git(SEED, "config", "user.name", "t")
write(os.path.join(SEED, "keep.txt"), "base\n")
write(os.path.join(SEED, "gone.txt"), "doomed\n")
git(SEED, "add", "-A")
git(SEED, "commit", "-qm", "base")
git(SEED, "push", "-q", "origin", "main")
PR_BASE = git(SEED, "rev-parse", "HEAD")
sh(["git", "clone", "-q", ORIGIN, CLONE])  # before the PR exists: no head object
git(SEED, "checkout", "-qb", "feat/pr")
append(os.path.join(SEED, "keep.txt"), "edit\n")
write(os.path.join(SEED, "added.txt"), "new\n")
git(SEED, "rm", "-q", "gone.txt")
os.mkdir(os.path.join(SEED, "graphify-out"))
write(os.path.join(SEED, "graphify-out/graph.json"), "{}\n")
os.mkdir(os.path.join(SEED, "App.xcodeproj"))
write(os.path.join(SEED, "App.xcodeproj/project.pbxproj"), "// !$*UTF8*$!\n")
git(SEED, "add", "-A")
git(SEED, "commit", "-qm", "pr")
git(SEED, "push", "-q", "origin", "feat/pr")
PR_HEAD = git(SEED, "rev-parse", "HEAD")


def view(head: str, cross: bool = False) -> str:
    return json.dumps({
        "number": 7, "headRefName": "feat/pr", "headRefOid": head, "baseRefName": "main",
        "url": "https://github.com/o/r/pull/7", "title": 'Add "thing"', "isCrossRepository": cross,
    })


STUB_DIFF = "keep.txt\nadded.txt\ngone.txt\ngraphify-out/graph.json\nApp.xcodeproj/project.pbxproj"
PATH = f"{STUBBIN}:{os.environ.get('PATH', '')}"


def runc(d: str, v: str, extra: dict[str, str] | None = None) -> Detected:
    return detect(d, ["--pr", "7"], {"PATH": PATH, "STUB_VIEW": v, "STUB_DIFF": STUB_DIFF, **(extra or {})})


# checkout=none: the head branch is checked out nowhere.
o = runc(CLONE, view(PR_HEAD))
check("mode C (none) exits 0", "0", str(o.rc))
check("mode C (none) checkout", "none", o.j.get("checkout"))
check("mode C (none) repo_root is the current checkout", git(CLONE, "rev-parse", "--show-toplevel"), o.j.get("repo_root"))
check("mode C (none) head is the PR head sha", PR_HEAD, o.j.get("head"))
check("mode C (none) head was fetched", "commit", git(CLONE, "cat-file", "-t", PR_HEAD))
check("mode C diff_base is merge-base(origin/main, head)", PR_BASE, o.j.get("diff_base"))
check("mode C pr / pr_url / pr_title", '7|https://github.com/o/r/pull/7|Add "thing"',
      f"{o.j.get('pr')}|{o.j.get('pr_url')}|{o.j.get('pr_title')}")
# deletions dropped (as ACMR does in A/B); graphify-out left for the coordinator
check("mode C changed_files from gh minus deletions", "keep.txt added.txt graphify-out/graph.json",
      " ".join(o.j.get("changed_files") or []))
check("mode C pbxproj goes to ignored_files", "App.xcodeproj/project.pbxproj", " ".join(o.j.get("ignored_files") or []))
check("mode C diff <base> <head> resolves",
      "App.xcodeproj/project.pbxproj\nadded.txt\ngone.txt\ngraphify-out/graph.json\nkeep.txt",
      git(CLONE, "diff", "--name-only", o.j.get("diff_base", ""), o.j.get("head", "")))
check("mode C git show <head>:<path> reads the PR copy", "base\nedit", git(CLONE, "show", f"{o.j.get('head')}:keep.txt"))

# checkout=worktree, in a path with a space: repo_root must be the whole path.
WT = os.path.join(TMP, "wt with space")
git(CLONE, "worktree", "add", "-q", WT, "-b", "feat/pr", PR_HEAD)
o = runc(CLONE, view(PR_HEAD))
check("mode C (worktree) exits 0", "0", str(o.rc))
check("mode C (worktree) checkout", "worktree", o.j.get("checkout"))


def real(p: str) -> str:
    return os.path.realpath(p) if p and os.path.exists(p) else ""


check("mode C (worktree) repo_root is the worktree path", real(WT), real(o.j.get("repo_root") or ""))
check("mode C (worktree) branch is the head branch", "feat/pr", o.j.get("branch"))
check("mode C (worktree) HEAD matches head", o.j.get("head"), git(o.j.get("repo_root", ""), "rev-parse", "HEAD"))

# A fork's branch name says nothing about a same-named local branch.
check("mode C cross-repo PR never binds a local worktree", "none", runc(CLONE, view(PR_HEAD, True)).j.get("checkout"))

# Failures are loud: gh failing, or a head that cannot be obtained.
o = runc(CLONE, view(PR_HEAD), {"STUB_FAIL": "1"})
check("mode C gh failure exits 1", "1", str(o.rc))
if "gh pr view 7 failed" in str(o.j.get("error") or ""):
    print("  ok: gh failure message names the call")
else:
    print(f"  FAIL: gh failure message unclear: {o.out}", file=sys.stderr)
    fail = 1
o = runc(CLONE, view("0123456789abcdef0123456789abcdef01234567"))
check("mode C unobtainable head exits 1", "1", str(o.rc))
check("--pr with no number exits 1", "1", str(detect(CLONE, ["--pr"], {"PATH": PATH}).rc))

# Modes A/B keep the same JSON shape: the Mode C keys exist, empty.
o = detect(REPO)
check("mode A/B carry empty pr/pr_url/head/checkout", "|||",
      f"{o.j.get('pr')}|{o.j.get('pr_url')}|{o.j.get('head')}|{o.j.get('checkout')}")
check("mode A/B carry ignored_files", "True", str(isinstance(o.j.get("ignored_files"), list)))

# --- iOS/Xcode noise: churn is reported apart, manifests stay reviewable ---
os.remove(os.path.join(REPO, "brand-new.txt"))
git(REPO, "checkout", "-qb", "ios")


def put(rel: str, body: str = "x\n") -> None:
    os.makedirs(os.path.dirname(os.path.join(REPO, rel)), exist_ok=True)
    write(os.path.join(REPO, rel), body)


put("Package.swift", "// swift-tools-version:6.0\n")
put("Package.resolved", "{}\n")
put("App/ContentView.swift", "import SwiftUI\n")
put("App/Legacy.m", "@import UIKit;\n")
put("App/Info.plist", "<plist/>\n")
put("App.xcodeproj/project.pbxproj", "// !$*UTF8*$!\n")
put("App.xcodeproj/project.xcworkspace/contents.xcworkspacedata", "<Workspace/>\n")
put("App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist", "<plist/>\n")
put("App/Assets.xcassets/AppIcon.appiconset/Contents.json", "{}\n")
put("AppTests/__Snapshots__/ContentViewTests/testLight.1.png", "png\n")
put("AppTests/ContentViewTests.swift", "import Testing\n")
git(REPO, "add", "-A")
git(REPO, "commit", "-qm", "ios")
o = detect(REPO)
check("ios: exits 0", "0", str(o.rc))
check("ios: reviewable files (Package.swift/Package.resolved kept)",
      "App/ContentView.swift App/Info.plist App/Legacy.m AppTests/ContentViewTests.swift Package.resolved Package.swift",
      " ".join(sorted(o.j.get("changed_files") or [])))
check("ios: Xcode churn in ignored_files",
      "App.xcodeproj/project.pbxproj App.xcodeproj/project.xcworkspace/contents.xcworkspacedata "
      "App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist "
      "App/Assets.xcassets/AppIcon.appiconset/Contents.json AppTests/__Snapshots__/ContentViewTests/testLight.1.png",
      " ".join(sorted(o.j.get("ignored_files") or [])))

# A change of nothing but churn is "nothing to review" (exit 2), not an empty pass.
git(REPO, "checkout", "-qb", "ios-churn")
git(REPO, "update-ref", "refs/remotes/origin/main", "ios")
append(os.path.join(REPO, "App.xcodeproj/project.pbxproj"), "churn\n")
o = detect(REPO)
check("ios churn-only exits 2", "2", str(o.rc))
cf = o.j.get("changed_files")
check("ios churn-only changed_files empty", "", " ".join(cf if cf is not None else ["?"]))
check("ios churn-only still lists ignored_files", "App.xcodeproj/project.pbxproj", " ".join(o.j.get("ignored_files") or []))

# --- Go: a regenerated vendor tree is churn; go.mod/go.sum and hand patches are not ---
git(REPO, "checkout", "-qb", "go")
git(REPO, "update-ref", "refs/remotes/origin/main", "ios-churn")
git(REPO, "commit", "-qam", "churn")
git(REPO, "update-ref", "refs/remotes/origin/main", "HEAD")
put("svc/go.mod", "module example.com/svc\n")
put("svc/go.sum", "example.com/dep v1.0.0 h1:x\n")
put("svc/main.go", "package main\n")
put("svc/vendor/modules.txt", "# example.com/dep v1.0.0\n")
put("svc/vendor/example.com/dep/dep.go", "package dep\n")
put("tools/vendor/example.com/patched/p.go", "package patched\n")
put("tools/go.mod", "module example.com/tools\n")
o = detect(REPO)
check("go: exits 0", "0", str(o.rc))
check("go: go.mod/go.sum, source and a hand-patched vendor file stay reviewable",
      "svc/go.mod svc/go.sum svc/main.go tools/go.mod tools/vendor/example.com/patched/p.go",
      " ".join(sorted(o.j.get("changed_files") or [])))
check("go: regenerated vendor tree (modules.txt changed) in ignored_files",
      "svc/vendor/example.com/dep/dep.go svc/vendor/modules.txt",
      " ".join(sorted(o.j.get("ignored_files") or [])))

# A vendor-only regeneration is "nothing to review" (exit 2), like Xcode churn.
git(REPO, "add", "-A")
git(REPO, "commit", "-qm", "go")
git(REPO, "update-ref", "refs/remotes/origin/main", "HEAD")
git(REPO, "checkout", "-qb", "go-vendor")
append(os.path.join(REPO, "svc/vendor/modules.txt"), "## explicit\n")
append(os.path.join(REPO, "svc/vendor/example.com/dep/dep.go"), "// v1.0.1\n")
o = detect(REPO)
check("go vendor-only exits 2", "2", str(o.rc))
check("go vendor-only lists ignored_files",
      "svc/vendor/example.com/dep/dep.go svc/vendor/modules.txt", " ".join(sorted(o.j.get("ignored_files") or [])))

print("PASS" if fail == 0 else "FAIL")
sys.exit(fail)
