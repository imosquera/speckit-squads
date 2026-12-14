#!/usr/bin/env python3
# tdd preset: selftest-tdd.py
# Self-contained test for check-tests-accompany.py. No test framework
# required. The Jev helper (jev.py) is covered by scripts/selftest-jev.py.
#
# Usage: python3 presets/tdd/scripts/py/selftest-tdd.py

import os
import shutil
import subprocess
import sys
import tempfile

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check-tests-accompany.py")
WORK = tempfile.mkdtemp(prefix="selftest-tdd-")
failures = 0


def report(ok, name, detail):
    global failures
    if ok:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} — {detail}")
        failures += 1


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


def git(cwd, *args):
    return run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd)


# ------------------------------------------------- check-tests-accompany.py
# A fresh repo on main, a feature branch, then the files: committed when
# prefixed "c:", untracked otherwise.
def gate(name, want, *files):
    d = os.path.join(WORK, name)
    run(["git", "init", "-q", "-b", "main", d])
    git(d, "commit", "-q", "--allow-empty", "-m", "base")
    git(d, "checkout", "-q", "-b", "feature")
    for f in files:
        p = f[2:] if f.startswith("c:") else f
        os.makedirs(os.path.join(d, os.path.dirname(p)), exist_ok=True)
        with open(os.path.join(d, p), "w") as fh:
            fh.write("x\n")
        if f.startswith("c:"):
            git(d, "add", p)
            git(d, "commit", "-q", "-m", p)
    code, out = run([sys.executable, CHECK], cwd=d)
    report(code == want, name, f"want rc={want}, got rc={code}\n    {out.strip()}")


gate("empty", 4)
gate("prod-only", 1, "src/app.py")
gate("prod-committed-only", 1, "c:src/app.ts")
gate("prod-and-pytest", 0, "src/app.py", "tests/test_app.py")
gate("prod-and-jest", 0, "c:src/app.ts", "src/app.test.ts")
gate("prod-and-go", 0, "pkg/x.go", "pkg/x_test.go")
gate("prod-and-dunder", 0, "lib/a.js", "lib/__tests__/a.js")
gate("tests-only", 0, "tests/test_new.py")
gate("docs-only", 0, "README.md", "docs/guide.md")
gate("config-only", 0, "package.json")
# Spec Kit's installed tooling is vendored: a reinstall alone examines nothing,
# and it never excuses the project's own untested code.
gate("vendored-only", 4, ".specify/presets/x/scripts/ts/tool.ts")
gate("vendored-plus-prod", 1, ".specify/presets/x/scripts/ts/tool.ts", "src/app.ts")
# A bad --base is a usage error, never a pass.
code, _ = run([sys.executable, CHECK, "--base", "no-such-ref"], cwd=os.path.join(WORK, "prod-only"))
report(code == 2, "bad-base", f"got rc={code}")

shutil.rmtree(WORK, ignore_errors=True)
print(f"{failures} failure(s)" if failures else "all passed")
sys.exit(1 if failures else 0)
