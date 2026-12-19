#!/usr/bin/env python3
# tdd-go preset: check-tests-accompany.py
# Fails when the change set touches Go production source but no Go test file.
#
# Usage: check-tests-accompany.py [--base <ref>]
#
# The change set is everything since the merge-base with <base>: committed,
# staged, unstaged, and untracked. <base> defaults to the remote default branch
# (origin/HEAD), then origin/main, main, origin/master, master.
#
# Only Go is judged, so the gate coexists with tdd (TypeScript/web) and
# tdd-ios (Swift) in a mixed project: other languages' files are neither
# production nor tests here, and a TypeScript test never excuses Go code.
#
# Exit codes:
#   0  Go production changes are accompanied by Go test changes (or no Go
#      production source changed)
#   1  Go production source changed with no *_test.go change — the list is printed
#   2  usage error, not a git worktree, or no resolvable base
#   4  empty change set — nothing was examined, which is NOT a pass
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import subprocess


def git(*args):
    r = subprocess.run(["git", "-c", "core.quotePath=false", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", errors="replace").strip() if r.returncode == 0 else None


def die(code, msg):
    if code == 2:
        print(f"error: {msg}", file=sys.stderr)
    else:
        print(msg)
    sys.exit(code)


for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
argv = sys.argv[1:]
base = ""
i = 0
while i < len(argv):
    a = argv[i]
    if a == "--base":
        i += 1
        base = argv[i] if i < len(argv) else ""
        if not base:
            die(2, "--base needs a ref")
    elif a in ("-h", "--help"):
        print("usage: check-tests-accompany.py [--base <ref>]")
        sys.exit(0)
    else:
        die(2, f"unknown option: {a}")
    i += 1

root = git("rev-parse", "--show-toplevel")
if not root:
    die(2, "not inside a git worktree")
os.chdir(root)

if not base:
    candidates = [git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"),
                  "origin/main", "main", "origin/master", "master"]
    base = next((c for c in candidates
                 if c and git("rev-parse", "-q", "--verify", f"{c}^{{commit}}") is not None), "")
if not base:
    die(2, "no base ref resolvable; pass --base <ref>")
mb = git("merge-base", base, "HEAD")
if not mb:
    die(2, f"no merge-base between {base} and HEAD")

# Spec Kit's installed tooling under .specify/ is vendored, not the project's
# code: a reinstall must not demand tests. So is a module's vendor/ tree.
VENDORED = re.compile(r"^\.specify/|(^|/)vendor/")
changed = sorted({p for p in [
    *(git("diff", "--name-only", "--diff-filter=d", mb) or "").split("\n"),
    *(git("ls-files", "--others", "--exclude-standard") or "").split("\n"),
] if p and not VENDORED.search(p)})
if not changed:
    die(4, f"tdd-go: empty change set against {base} — nothing examined")

# The go tool ignores testdata/ and any directory starting with "." or "_":
# none of it is a package, so none of it is production.
IGNORED_DIR = re.compile(r"(^|/)(testdata|[._][^/]*)/")
# https://go.dev/s/generatedcode: a line matching this, before the package
# clause, marks the file as generated.
GENERATED = re.compile(r"^// Code generated .* DO NOT EDIT\.$")


def is_generated(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.rstrip("\r\n")
                if GENERATED.match(line):
                    return True
                if line.startswith("package "):
                    return False
    except OSError:
        pass
    return False


def is_go(p):
    return p.endswith(".go") and not IGNORED_DIR.search(p)


tests = [p for p in changed if is_go(p) and p.endswith("_test.go")]
prod = [p for p in changed if is_go(p) and not p.endswith("_test.go") and not is_generated(p)]

if prod and not tests:
    die(1, "\n".join([f"tdd-go: Go production source changed against {base} with no *_test.go change:",
                      *(f"  {p}" for p in prod)]))
print(f"tdd-go: ok — {len(prod)} Go production file(s), {len(tests)} Go test file(s) changed against {base}")
