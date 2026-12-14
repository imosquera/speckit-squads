#!/usr/bin/env python3
"""install-deps.py installs a fresh worktree's dependencies at creation and stays out
of the way: no manifest is a silent no-op, a failing package manager never fails the
caller, and a directory the base checkout never installed is never installed (#51).
Cases 1-10 are Node/Python; 11-17 iOS (CocoaPods, Carthage, SwiftPM packages, an Xcode
app's SwiftPM graph); 18-19 a React Native app that needs both.
Usage: ./test-worktree-deps.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions/git/scripts/py/install-deps.py")
TMP = tempfile.mkdtemp(prefix="worktree-deps-")
CALLS = f"{TMP}/calls.log"
fail = 0


def check(what: str, desc: str, expected: str, actual: str) -> None:
    global fail
    if expected == actual:
        print(f"  ok: {what} {desc}")
    else:
        print(f"  FAIL: {what} {desc} — expected '{expected}', got '{actual}'", file=sys.stderr)
        fail = 1


def contains(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        print(f"  ok: {what} mentions '{needle}'")
    else:
        print(f"  FAIL: {what} does not mention '{needle}'", file=sys.stderr)
        print("\n".join(f"        {l}" for l in hay.split("\n")), file=sys.stderr)
        fail = 1


def absent(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        print(f"  FAIL: {what} unexpectedly mentions '{needle}'", file=sys.stderr)
        fail = 1
    else:
        print(f"  ok: {what} does not mention '{needle}'")


def git(d: str, *args: str) -> None:
    subprocess.run(["git", "-C", d, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write(p: str, s: str) -> None:
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def make_repo(name: str, files: dict | None = None) -> str:
    repo = f"{TMP}/{name}"
    os.makedirs(repo, exist_ok=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    write(f"{repo}/README.md", "hi\n")
    for f, body in (files or {}).items():
        write(f"{repo}/{f}", body)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    return repo


def add_wt(repo: str) -> str:
    # slugify: a repo dir may contain a space, a branch name may not
    git(repo, "worktree", "add", "-q", "-b", f"feat-{os.path.basename(repo).replace(' ', '-')}", f"{repo}.wt")
    return f"{repo}.wt"


def node_modules(repo: str, *dirs: str) -> None:
    for d in dirs:
        os.makedirs(f"{repo}/{d}/node_modules", exist_ok=True)


def installed(repo: str, *dirs: str) -> None:
    """Stand-in for what an iOS base checkout installed: Pods/, Carthage/Build/, .build/ ..."""
    for d in dirs:
        os.makedirs(f"{repo}/{d}", exist_ok=True)


def fake_bin(d: str, name: str, code: int) -> None:
    """A fake package manager that records its invocations, or fails on demand."""
    os.makedirs(d, exist_ok=True)
    write(f"{d}/{name}", f'#!/usr/bin/env bash\necho "$(pwd) {name} $*" >> "{CALLS}"\necho "boom" >&2\nexit {code}\n')
    os.chmod(f"{d}/{name}", 0o755)


def reset_calls() -> None:
    write(CALLS, "")


def calls() -> str:
    with open(CALLS, encoding="utf-8", errors="replace") as f:
        return re.sub(r"\n+\Z", "", f.read())


def run(args, env=None):
    """python by absolute path, so a PATH without it still runs the script (case 5)."""
    r = subprocess.run([sys.executable, SCRIPT, *args], env={**os.environ, **(env or {})}, capture_output=True, encoding="utf-8", errors="replace")
    return re.sub(r"\n+\Z", "", r.stdout + r.stderr), r.returncode


def with_bin(b: str) -> dict:
    return {"PATH": f"{b}:{os.environ.get('PATH', '')}"}


PKG = {"package.json": '{"name":"x"}\n'}
SWIFT_PKG = {"Package.swift": "// swift-tools-version:5.9\n"}
PODS = {"Podfile": "platform :ios, '17.0'\n", "Podfile.lock": "PODFILE CHECKSUM: x\n"}


def APP_RESOLVED(container: str) -> dict:
    return {f"{container}/project.xcworkspace/xcshareddata/swiftpm/Package.resolved": "{}\n"}


def lines():
    return [l for l in calls().split("\n") if l]


def tools(d: str) -> str:
    """The tools run in `d` itself, in call order, e.g. "pod,xcodebuild"."""
    return ",".join(l[len(d) + 1 :].split(" ")[0] for l in lines() if l.startswith(f"{d} "))


try:
    print("1. no manifest anywhere -> silent no-op, exit 0")
    WT = add_wt(make_repo("nomanifest"))
    out, rc = run([WT])
    check("no-manifest", "exit code", "0", str(rc))
    check("no-manifest", "output", "", out)

    print("2. manifest the base checkout never installed -> not installed here")
    WT = add_wt(make_repo("uninstalled", {**PKG, "package-lock.json": ""}))
    reset_calls()
    fake_bin(f"{TMP}/bin2", "npm", 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin2"))
    check("uninstalled", "exit code", "0", str(rc))
    check("uninstalled", "ran no installer", "", calls())

    print("3. base has node_modules -> the lockfile picks the package manager")
    REPO = make_repo(
        "installed",
        {
            **PKG,
            "package-lock.json": "",
            "web/package.json": '{"name":"w"}\n',
            "web/pnpm-lock.yaml": "",
            "docs/package.json": '{"name":"d"}\n',
        },
    )
    node_modules(REPO, ".", "web")  # docs/ never installed
    WT = add_wt(REPO)
    reset_calls()
    fake_bin(f"{TMP}/bin3", "npm", 0)
    fake_bin(f"{TMP}/bin3", "pnpm", 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin3"))
    check("installed", "exit code", "0", str(rc))
    contains("root install", f"{WT} npm ci", calls())
    contains("workspace install", f"{WT}/web pnpm install --frozen-lockfile", calls())
    absent("docs (base never installed it)", f"{WT}/docs", calls())
    contains("summary", "installed:", out)

    print("4. a failing install reports but does not fail the caller")
    REPO = make_repo("failing", {**PKG, "package-lock.json": ""})
    node_modules(REPO, ".")
    WT = add_wt(REPO)
    fake_bin(f"{TMP}/bin4", "npm", 1)
    out, rc = run([WT], with_bin(f"{TMP}/bin4"))
    check("failing", "exit code", "0", str(rc))
    contains("failing", "FAILED in", out)

    print("5. package manager missing from PATH -> named, not run, still exit 0")
    REPO = make_repo("notool", {**PKG, "bun.lockb": ""})
    node_modules(REPO, ".")
    WT = add_wt(REPO)
    out, rc = run([WT], {"PATH": "/nonexistent-bin-dir:/usr/bin:/bin"})
    check("no-tool", "exit code", "0", str(rc))
    contains("no-tool", "bun", out)

    print("6. SPECKIT_SKIP_INSTALL=1 skips everything")
    reset_calls()
    fake_bin(f"{TMP}/bin6", "npm", 0)
    out, rc = run([f"{TMP}/installed.wt"], {"SPECKIT_SKIP_INSTALL": "1", **with_bin(f"{TMP}/bin6")})
    check("skip", "exit code", "0", str(rc))
    contains("skip", "SPECKIT_SKIP_INSTALL=1", out)
    check("skip", "ran no installer", "", calls())

    print("7. a missing / non-worktree path is a warning, never an error")
    out, rc = run([f"{TMP}/does-not-exist"])
    check("missing-path", "exit code", "0", str(rc))
    contains("missing-path", "no such worktree", out)
    check("no-arg", "exit code", "0", str(run([])[1]))

    print("8. the base checkout itself is never installed into")
    reset_calls()
    fake_bin(f"{TMP}/bin8", "npm", 0)
    out, rc = run([f"{TMP}/installed"], with_bin(f"{TMP}/bin8"))
    check("base-checkout", "exit code", "0", str(rc))
    check("base-checkout", "ran no installer", "", calls())

    print("9. a pnpm workspace child is installed by its root, never on its own")
    REPO = make_repo("workspace", {**PKG, "pnpm-lock.yaml": "", "packages/api/package.json": '{"name":"api"}\n'})
    node_modules(REPO, ".", "packages/api")
    WT = add_wt(REPO)
    reset_calls()
    fake_bin(f"{TMP}/bin9", "pnpm", 0)
    fake_bin(f"{TMP}/bin9", "npm", 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin9"))
    check("workspace", "exit code", "0", str(rc))
    contains("workspace root", f"{WT} pnpm install --frozen-lockfile", calls())
    absent("workspace child", "packages/api", calls())
    check("workspace", "installs once", "1", str(len([l for l in calls().split("\n") if l])))

    print("10. a base checkout whose path contains a space still resolves")
    REPO = make_repo("spaced repo", {**PKG, "package-lock.json": ""})
    node_modules(REPO, ".")
    WT = add_wt(REPO)
    reset_calls()
    fake_bin(f"{TMP}/bin10", "npm", 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin10"))
    check("spaced", "exit code", "0", str(rc))
    absent("spaced", "could not resolve the base checkout", out)
    contains("spaced", f"{WT} npm ci", calls())

    # ---- iOS: CocoaPods, Carthage, SwiftPM packages, an Xcode app's SwiftPM graph
    print("11. iOS manifests whose deps the base checkout never installed -> not installed here")
    WT = add_wt(make_repo("ios-uninstalled", {**PODS, **SWIFT_PKG, "Cartfile.resolved": ""}))
    reset_calls()
    for t in ("pod", "swift", "carthage"):
        fake_bin(f"{TMP}/bin11", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin11"))
    check("ios-uninstalled", "exit code", "0", str(rc))
    check("ios-uninstalled", "ran no installer", "", calls())

    print("12. base has Pods/ -> pod install, then the app's packages; a tracked package lockfile resolves")
    REPO = make_repo(
        "ios-installed",
        {
            **PODS,
            **APP_RESOLVED("App.xcodeproj"),
            "Kit/Package.swift": "// swift-tools-version:5.9\n",
            "Kit/Package.resolved": "{}\n",
            "Legacy/Podfile.lock": "",  # base never ran pod install here
        },
    )
    installed(REPO, "Pods")
    WT = add_wt(REPO)
    reset_calls()
    for t in ("pod", "swift", "xcodebuild"):
        fake_bin(f"{TMP}/bin12", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin12"))
    check("ios-installed", "exit code", "0", str(rc))
    contains("root pods", f"{WT} pod install", calls())
    contains("app packages", f"{WT} xcodebuild -resolvePackageDependencies -project App.xcodeproj", calls())
    check("root order", "pod install before xcodebuild", "pod,xcodebuild", tools(WT))
    contains("package", f"{WT}/Kit swift package resolve", calls())
    absent("Legacy (base never installed it)", f"{WT}/Legacy", calls())
    contains("summary", "installed:", out)

    print("13. a failing iOS step reports, stops that directory, and does not fail the caller")
    REPO = make_repo("ios-failing", {**PODS, **APP_RESOLVED("App.xcodeproj")})
    installed(REPO, "Pods")
    WT = add_wt(REPO)
    reset_calls()
    fake_bin(f"{TMP}/bin13", "pod", 1)
    fake_bin(f"{TMP}/bin13", "xcodebuild", 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin13"))
    check("ios-failing", "exit code", "0", str(rc))
    contains("ios-failing", "FAILED in .: pod install", out)
    absent("ios-failing (later step skipped)", "xcodebuild", calls())

    print("14. iOS tool missing from PATH -> named, not run, still exit 0")
    REPO = make_repo("ios-notool", {"Cartfile": 'github "x/y"\n', "Cartfile.resolved": 'github "x/y" "1.0"\n'})
    installed(REPO, "Carthage/Build")
    WT = add_wt(REPO)
    out, rc = run([WT], {"PATH": "/nonexistent-bin-dir:/usr/bin:/bin"})
    check("ios-no-tool", "exit code", "0", str(rc))
    contains("ios-no-tool", "carthage", out)

    print("15. the iOS base checkout itself is never installed into")
    reset_calls()
    for t in ("pod", "swift", "xcodebuild"):
        fake_bin(f"{TMP}/bin15", t, 0)
    out, rc = run([f"{TMP}/ios-installed"], with_bin(f"{TMP}/bin15"))
    check("ios-base-checkout", "exit code", "0", str(rc))
    check("ios-base-checkout", "ran no installer", "", calls())

    print("16. a workspace is resolved once, with its shared scheme; committed Pods/ are not reinstalled")
    REPO = make_repo(
        "ios-workspace",
        {
            **PODS,
            "Pods/Manifest.lock": "PODFILE CHECKSUM: x\n",  # this team commits Pods/
            "App.xcworkspace/contents.xcworkspacedata": "<Workspace/>\n",
            "App.xcworkspace/xcshareddata/swiftpm/Package.resolved": "{}\n",
            **APP_RESOLVED("App.xcodeproj"),
            "App.xcodeproj/xcshareddata/xcschemes/App.xcscheme": "<Scheme/>\n",
        },
    )
    WT = add_wt(REPO)
    reset_calls()
    for t in ("pod", "xcodebuild"):
        fake_bin(f"{TMP}/bin16", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin16"))
    check("ios-workspace", "exit code", "0", str(rc))
    contains("ios-workspace", f"{WT} xcodebuild -resolvePackageDependencies -workspace App.xcworkspace -scheme App", calls())
    absent("committed Pods", "pod install", calls())
    check("ios-workspace", "resolves once", "1", str(len(lines())))

    print("17. iOS paths with spaces: the base checkout still resolves, a spaced container stays one argument")
    REPO = make_repo("ios spaced repo", {**SWIFT_PKG, **APP_RESOLVED("My App.xcodeproj")})
    installed(REPO, ".build")
    WT = add_wt(REPO)
    reset_calls()
    for t in ("swift", "xcodebuild"):
        fake_bin(f"{TMP}/bin17", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin17"))
    check("ios-spaced", "exit code", "0", str(rc))
    absent("ios-spaced", "could not resolve the base checkout", out)
    contains("ios-spaced", f"{WT} swift package resolve", calls())
    contains("ios-spaced", f"{WT} xcodebuild -resolvePackageDependencies -project My App.xcodeproj", calls())

    print("18. a React Native app gets both: npm at the root first, then pod install in ios/")
    REPO = make_repo(
        "rn",
        {
            **PKG,
            "package-lock.json": "",
            "ios/Podfile": "platform :ios, '17.0'\n",
            "ios/Podfile.lock": "PODFILE CHECKSUM: x\n",
            **APP_RESOLVED("ios/App.xcodeproj"),
        },
    )
    node_modules(REPO, ".")
    installed(REPO, "ios/Pods")
    WT = add_wt(REPO)
    reset_calls()
    for t in ("npm", "pod", "xcodebuild"):
        fake_bin(f"{TMP}/bin18", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin18"))
    check("rn", "exit code", "0", str(rc))
    check(
        "rn",
        "order",
        f"{WT} npm ci|{WT}/ios pod install|{WT}/ios xcodebuild -resolvePackageDependencies -project App.xcodeproj",
        "|".join(lines()),
    )
    contains("rn", "installing dependencies in 2 directories", out)

    print("19. a failing root npm install does not stop ios/ from being tried; still exit 0")
    reset_calls()
    fake_bin(f"{TMP}/bin19", "npm", 1)
    for t in ("pod", "xcodebuild"):
        fake_bin(f"{TMP}/bin19", t, 0)
    out, rc = run([WT], with_bin(f"{TMP}/bin19"))
    check("rn-failing", "exit code", "0", str(rc))
    contains("rn-failing", "FAILED in .: npm ci", out)
    contains("rn-failing", f"{WT}/ios pod install", calls())
finally:
    shutil.rmtree(TMP, ignore_errors=True)

if fail == 0:
    print("worktree deps check: ok")
else:
    print("worktree deps check: FAILED", file=sys.stderr)
sys.exit(fail)
