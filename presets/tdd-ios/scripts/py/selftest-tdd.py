#!/usr/bin/env python3
# tdd preset: selftest-tdd.py
# Self-contained test for check-tests-accompany.py. No test framework
# required. The Jev helper (jev.py) is covered by scripts/selftest-jev.py.
#
# Usage: python3 presets/tdd-ios/scripts/py/selftest-tdd.py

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
gate("prod-only", 1, "Sources/Core/Parser.swift")
gate("prod-committed-only", 1, "c:MyApp/Views/HomeView.swift")
gate("objc-only", 1, "MyApp/Legacy/Bridge.m", "MyApp/Legacy/Bridge.h")
gate("metal-only", 1, "MyApp/Shaders/Blur.metal")
# SPM: Sources/ is production, Tests/<Target>Tests/ is the test target.
gate("spm-prod-and-test", 0, "Sources/Core/Parser.swift", "Tests/CoreTests/ParserTests.swift")
# Xcode: <Target>Tests/ and <Target>UITests/ target directories.
gate("xcode-unit-tests", 0, "c:MyApp/Model/Cart.swift", "MyAppTests/CartTests.swift")
gate("xcode-ui-tests", 0, "MyApp/Views/HomeView.swift", "MyAppUITests/HomeFlow.swift")
# Named *Test.swift / *Tests.swift anywhere counts, as does an ObjC *Tests.m.
gate("swift-test-name", 0, "Sources/Core/Cart.swift", "Sources/Core/CartTest.swift")
gate("objc-tests-name", 0, "MyApp/Legacy/Bridge.m", "Legacy/BridgeTests.m")
gate("generic-tests-dir", 0, "Sources/Core/Cart.swift", "tests/cart_helpers.swift")
gate("tests-only", 0, "Tests/CoreTests/NewTests.swift")
gate("docs-only", 0, "README.md", "docs/guide.md")
# Non-code: resources, project files, lockfiles and the package manifest.
gate("resources-only", 0, "MyApp/Assets.xcassets/AppIcon.appiconset/Contents.json",
     "MyApp/Base.lproj/Main.storyboard", "MyApp/Cell.xib", "MyApp/Info.plist",
     "MyApp/Localizable.xcstrings", "Config/Debug.xcconfig")
gate("project-files-only", 0, "MyApp.xcodeproj/project.pbxproj",
     "MyApp.xcworkspace/xcshareddata/swiftpm/Package.resolved", "Package.resolved")
gate("manifest-only", 0, "Package.swift", "Package@swift-5.9.swift")
# Dependency and build trees are vendored, like .specify/.
gate("pods-only", 4, "Pods/Alamofire/Source/Session.swift")
gate("pods-plus-prod", 1, "Pods/Alamofire/Source/Session.swift", "MyApp/App.swift")
# A test target *directory* name must end in Tests: a prod folder merely
# containing "Test" is still production.
gate("testkit-is-prod", 1, "Sources/TestKit/Fixtures.swift")
# Spec Kit's installed tooling is vendored: a reinstall alone examines nothing,
# and it never excuses the project's own untested code.
gate("vendored-only", 4, ".specify/presets/x/scripts/ts/tool.ts")
gate("vendored-plus-prod", 1, ".specify/presets/x/scripts/ts/tool.ts", "MyApp/App.swift")
# A bad --base is a usage error, never a pass.
code, _ = run([sys.executable, CHECK, "--base", "no-such-ref"], cwd=os.path.join(WORK, "prod-only"))
report(code == 2, "bad-base", f"got rc={code}")

shutil.rmtree(WORK, ignore_errors=True)
print(f"{failures} failure(s)" if failures else "all passed")
sys.exit(1 if failures else 0)
