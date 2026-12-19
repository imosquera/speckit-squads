#!/usr/bin/env python3
"""autopilot extension: selftest-check-target-repo.py — checks `check-target-repo.py --kind`
(iOS target, Go modules, mixed repos) and the KIND lines ahead of the guard's verdict.
Usage: python3 extensions/autopilot/scripts/py/selftest-check-target-repo.py"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import subprocess
import tempfile

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-target-repo.py")
failures = 0
TMP = tempfile.TemporaryDirectory(prefix="ctr-")  # removed at exit


def eq(got, want, name):
    global failures
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — got {got!r}, want {want!r}'}")
    if not ok:
        failures += 1


def repo(files, dirs=()):
    root = tempfile.mkdtemp(dir=TMP.name)
    subprocess.run(["git", "init", "-q", root], check=True)
    for d in dirs:
        os.makedirs(os.path.join(root, d), exist_ok=True)
    for f in files:
        p = os.path.join(root, f)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("module example.com/x\n" if f.endswith("go.mod") else "")
    return root


def run(root, *args):
    r = subprocess.run([sys.executable, GUARD, "--repo-root", root, *args],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
    return r.stdout.splitlines(), r.returncode


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)
    return root


eq(run(repo(["apps/x/svc/api/go.mod"]), "--kind"), (["KIND: go apps/x/svc/api/go.mod"], 0),
   "go module deeper than the iOS depth limit")
ws = repo(["a/go.mod", "b/go.mod", "examples/ex/go.mod"])
write(ws, "go.work", "go 1.22\nuse (\n\t./a\n\t./b // the lib\n)\n")
eq(run(ws, "--kind"), (["KIND: go a/go.mod", "KIND: go b/go.mod", "KIND: go examples/ex/go.mod GOWORK=off"], 0),
   "go.work: unused module runs with GOWORK=off")
single = repo(["go.mod", "tools/go.mod"])
write(single, "go.work", "go 1.22\nuse .\n")
eq(run(single, "--kind"), (["KIND: go go.mod", "KIND: go tools/go.mod GOWORK=off"], 0), "go.work single-line use")
ign = repo(["go.mod", "scratch/go.mod"])
write(ign, ".gitignore", "scratch/\n")
eq(run(ign, "--kind"), (["KIND: go go.mod"], 0), "gitignored go.mod is not gated")


eq(run(repo(["package.json"]), "--kind"), (["KIND: none"], 1), "web repo: none, exit 1")
eq(run(repo(["go.mod", "main.go"]), "--kind"), (["KIND: go go.mod"], 0), "go module at the root")
eq(run(repo(["web/package.json", "backend/go.mod", "tools/go.mod", "go.mod"]), "--kind"),
   (["KIND: go go.mod", "KIND: go backend/go.mod", "KIND: go tools/go.mod"], 0),
   "every go.mod, shallowest first, then by name")
eq(run(repo(["api/go.mod", "pkg/testdata/mod/go.mod", "vendor/x/go.mod", "node_modules/y/go.mod"]), "--kind"),
   (["KIND: go api/go.mod"], 0), "testdata/vendor/node_modules go.mod are skipped")
eq(run(repo(["server/go.mod"], dirs=["App.xcodeproj"]), "--kind"),
   (["KIND: project App.xcodeproj", "KIND: go server/go.mod"], 0), "mixed iOS + Go: iOS line first")
eq(run(repo(["Package.swift"]), "--kind"), (["KIND: package Package.swift"], 0), "iOS-only output unchanged")

root = repo(["backend/go.mod"])
eq(run(root, os.path.join(root, "backend/main.go")),
   ([f"INSIDE: {os.path.join(root, 'backend/main.go')} → {os.path.realpath(root)}",
     "KIND: go backend/go.mod", f"OK: 1 target(s) inside {os.path.realpath(root)}"], 0),
   "guard: KIND line before the verdict, verdict last")
root = repo(["package.json"])
out, code = run(root, os.path.join(root, "src/a.ts"))
eq((len(out), out[-1].startswith("OK:"), code), (2, True, 0), "guard: web repo prints no KIND line")

if failures:
    print(f"{failures} failure(s)")
    sys.exit(1)
print("all passed")
