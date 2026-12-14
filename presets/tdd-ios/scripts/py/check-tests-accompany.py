#!/usr/bin/env python3
# tdd preset: check-tests-accompany.py
# Fails when the change set touches production source but no test file.
#
# Usage: check-tests-accompany.py [--base <ref>]
#
# The change set is everything since the merge-base with <base>: committed,
# staged, unstaged, and untracked. <base> defaults to the remote default branch
# (origin/HEAD), then origin/main, main, origin/master, master.
#
# Exit codes:
#   0  production changes are accompanied by test changes (or only tests /
#      non-source files changed)
#   1  production source changed with no test change — the list is printed
#   2  usage error, not a git worktree, or no resolvable base
#   4  empty change set — nothing was examined, which is NOT a pass
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import subprocess
import sys


# String.prototype.trim's set: no \x1c-\x1f or \x85 (str.strip() takes those),
# but U+FEFF.
JS_WS = "\t\n\v\f\r \u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B)) + "\u2028\u2029\u202f\u205f\u3000\ufeff"


def git(*args):
    # Bun's stdout.toString(): UTF-8 with U+FFFD for bad bytes, no newline
    # translation, then trim().
    r = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", errors="replace").strip(JS_WS) if r.returncode == 0 else None


def utf16_key(s):
    # Array.prototype.sort compares UTF-16 code units, not code points.
    return s.encode("utf-16-be", errors="surrogatepass")


def die(code, msg):
    if code == 2:
        print(f"error: {msg}", file=sys.stderr)
    else:
        print(msg)
    sys.exit(code)


for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
# Arguments as bun sees them: UTF-8 with U+FFFD for undecodable bytes.
argv = [os.fsencode(a).decode("utf-8", errors="replace") for a in sys.argv[1:]]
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
# code: a reinstall must not demand tests. The same goes for dependency and
# build trees that some iOS projects commit (CocoaPods, Carthage, SwiftPM's
# .build/, DerivedData).
VENDORED = re.compile(r"^\.specify/|(^|/)(Pods|Carthage|\.build|DerivedData)/")
changed = sorted({p for p in [
    *(git("diff", "--name-only", "--diff-filter=d", mb) or "").split("\n"),
    *(git("ls-files", "--others", "--exclude-standard") or "").split("\n"),
] if p and not VENDORED.search(p)}, key=utf16_key)
if not changed:
    die(4, f"tdd: empty change set against {base} — nothing examined")

# Test files: anything under an XCTest/Swift Testing target directory (SPM's
# Tests/, Xcode's <Target>Tests/ and <Target>UITests/) or a generic tests/
# dir, plus Swift and Objective-C files named *Test / *Tests / *Spec.
TEST_DIR = re.compile(r"/([^/]*Tests|tests?)/")
TEST_NAME = re.compile(r"(Test|Tests|Spec)\.(swift|m|mm)\Z")
# Production code: Swift, Objective-C(++), C/C++ and Metal shaders. Package
# manifests are configuration. Everything else (asset catalogs, storyboards
# and xibs, plists, .xcstrings, project.pbxproj, Package.resolved,
# .xcconfig) is non-code: it never demands a test.
SOURCE = re.compile(r"\.(swift|m|mm|h|c|cc|cpp|hpp|metal)\Z")
MANIFEST = re.compile(r"^Package(@swift-[0-9.]+)?\.swift\Z")


def name_of(p):
    return p[p.rfind("/") + 1:]


def is_test(p):
    return bool(TEST_DIR.search(f"/{p}")) or bool(TEST_NAME.search(name_of(p)))


tests = sum(1 for p in changed if is_test(p))
prod = [p for p in changed if not is_test(p) and SOURCE.search(p) and not MANIFEST.search(name_of(p))]

if prod and not tests:
    die(1, "\n".join([f"tdd: production source changed against {base} with no test change:",
                      *(f"  {p}" for p in prod)]))
print(f"tdd: ok — {len(prod)} production file(s), {tests} test file(s) changed against {base}")
