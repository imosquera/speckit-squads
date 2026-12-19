#!/usr/bin/env python3
"""Git extension: install-deps.py — install a fresh linked worktree's dependencies (issue #51).

The base checkout is the oracle: a directory is installed here only if the same
directory there already has node_modules/ (or .venv/). The package manager is read
off the lockfile, never assumed to be npm. Best effort: every path exits 0.

iOS projects: CocoaPods (Podfile.lock), Carthage (Cartfile.resolved), a Swift package
(Package.swift) and an Xcode app's SwiftPM dependencies (Package.resolved inside its
.xcodeproj / .xcworkspace). Pods/ and Carthage/Build/ are installed here only if the
base has them (and they are not committed); a package is resolved when its
Package.resolved is tracked or the base has .build/. xcodebuild keeps packages in
DerivedData keyed by the checkout path, so a tracked app Package.resolved is always
resolved. Mintfile and Brewfile are left alone (machine-wide tools, not per-checkout).

Go: a tracked go.mod (outside vendor/ and testdata/) gets `go mod download` in its
directory. The module cache is machine-wide, so the base checkout has no marker to
consult: a tracked go.mod with a tracked go.sum beside it is the signal (without the
go.sum there is nothing pinned, and the download would write one into the worktree). A tracked go.work covers every module under
its directory, which is then downloaded once, at the go.work's directory.

A repo with both (e.g. a React Native app) gets both: the Node / Python / Go installs run
first, then the iOS steps, because a Podfile may read from node_modules/. A missing
tool is named and skipped.

Usage: install-deps.py <worktree-path>     Env: SPECKIT_SKIP_INSTALL=1 skips entirely
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading

sys.dont_write_bytecode = True  # importing a local module must not litter __pycache__ (inside .specify/)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_common import _WS, _utf16_key  # noqa: E402


def say(s: str) -> None:
    print(f"[specify] install-deps: {s}", file=sys.stderr)


def js_sorted(xs):
    """Array.prototype.sort(): UTF-16 code-unit order."""
    return sorted(xs, key=_utf16_key)


def is_file(p: str) -> bool:
    return os.path.exists(p) and not os.path.isdir(p)


def dir_of(f: str) -> str:
    return re.sub(r"/\Z", "", re.sub(r"[^/]+\Z", "", f)) or "."


def dirname(p: str) -> str:
    """node's path.dirname for a relative path ("web" -> ".")."""
    return posixpath.dirname(p) or "."


NODE_LOCKS = ("bun.lockb", "bun.lock", "pnpm-lock.yaml", "yarn.lock", "package-lock.json")
_CONTAINER = re.compile(r"\.(xcodeproj|xcworkspace)\Z")


class IosDir:
    def __init__(self):
        self.spm = self.spm_resolved = self.pods = self.carthage = False
        self.containers = set()


class Step:
    def __init__(self, argv, phase: int):
        self.argv, self.phase = argv, phase


def main() -> int:
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if not arg or not os.path.isdir(arg):
        say(f"no such worktree '{arg}'; skipping dependency install")
        return 0
    if os.environ.get("SPECKIT_SKIP_INSTALL") == "1":
        say("SPECKIT_SKIP_INSTALL=1; skipping dependency install")
        return 0
    WT = os.path.abspath(arg)

    def git(*args: str) -> str:
        r = subprocess.run(["git", "-C", WT, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else ""

    # Base checkout = the main worktree. Everything after "worktree " (paths may hold spaces).
    first = git("worktree", "list", "--porcelain", "-z").split("\0")[0] or git("worktree", "list", "--porcelain").split("\n")[0]
    BASE = first[9:] if first.startswith("worktree ") else ""
    if not BASE or not os.path.isdir(BASE):
        say("could not resolve the base checkout; skipping dependency install")
        return 0
    # Physical paths: git reports /private/var/..., the caller usually passes /var/....
    if os.path.realpath(BASE) == os.path.realpath(WT):
        return 0  # not a linked worktree

    # ---- discovery: tracked manifests, deduplicated to their directories ("." for the root)
    tracked = [f for f in git("ls-files").split("\n") if f]
    manifest_dirs = js_sorted(
        {dir_of(f) for f in tracked if re.search(r"(^|/)(package\.json|uv\.lock|poetry\.lock)\Z", f)}
    )

    # iOS manifests, grouped by directory.
    ios_dirs: dict = {}

    def at(rel: str) -> IosDir:
        if rel not in ios_dirs:
            ios_dirs[rel] = IosDir()
        return ios_dirs[rel]

    for f in tracked:
        base = f[f.rfind("/") + 1 :]
        # An app's SwiftPM lockfile lives inside its container:
        #   App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved
        #   App.xcworkspace/xcshareddata/swiftpm/Package.resolved
        segs = f.split("/")
        k = next((j for j, g in enumerate(segs) if _CONTAINER.search(g)), -1)
        tail = "" if k < 0 else "/".join(segs[k + 1 :])
        app = k >= 0 and (
            tail == "xcshareddata/swiftpm/Package.resolved"
            or (segs[k].endswith(".xcodeproj") and tail == "project.xcworkspace/xcshareddata/swiftpm/Package.resolved")
        )
        if app:
            at("/".join(segs[:k]) or ".").containers.add(segs[k])
        elif base == "Package.swift":
            at(dir_of(f)).spm = True
        elif base == "Package.resolved":
            at(dir_of(f)).spm_resolved = True
        elif base == "Podfile.lock":
            at(dir_of(f)).pods = True
        elif base == "Cartfile.resolved":
            at(dir_of(f)).carthage = True
    # Go: go.work directories, then go.mod directories not under one. vendor/ and testdata/
    # hold copies and fixtures, never a module to download for.
    def go_tracked(name: str):
        return {
            dir_of(f)
            for f in tracked
            if f.rsplit("/", 1)[-1] == name and not ({"vendor", "testdata"} & set(f.split("/")[:-1]))
        }

    go_work = go_tracked("go.work")

    def under_work(rel: str) -> bool:
        return any(w == "." or rel == w or rel.startswith(f"{w}/") for w in go_work)

    # A module with no tracked go.sum has nothing pinned to fetch, and `go mod download`
    # would write one (even under -mod=readonly), leaving a fresh worktree dirty for the
    # first auto-commit to sweep up.
    go_sum = go_tracked("go.sum")
    go_dirs = js_sorted(go_work | {d for d in go_tracked("go.mod") if not under_work(d) and d in go_sum})
    if not manifest_dirs and not ios_dirs and not go_dirs:
        return 0

    def node_install_root(rel: str) -> str:
        """Nearest ancestor (self first) with a node lockfile: a workspace installs its children
        from the root, and a child's own `npm install` would race the root's pnpm install."""
        r = rel
        while True:
            if any(is_file(f"{WT}/{r}/{l}") for l in NODE_LOCKS):
                return r
            if r == ".":
                return rel
            r = dirname(r)

    def plan_node(ab: str):
        if is_file(f"{ab}/bun.lockb") or is_file(f"{ab}/bun.lock"):
            return ["bun", "install"]
        if is_file(f"{ab}/pnpm-lock.yaml"):
            return ["pnpm", "install", "--frozen-lockfile"]
        if is_file(f"{ab}/yarn.lock"):
            return ["yarn", "install", "--frozen-lockfile"]
        if is_file(f"{ab}/package-lock.json"):
            return ["npm", "ci"]
        return ["npm", "install"]

    def tracked_under(rel: str, sub: str) -> bool:
        p = f"{sub}/" if rel == "." else f"{rel}/{sub}/"
        return any(f.startswith(p) for f in tracked)

    def shared_scheme(rel: str, workspace: str):
        """A shared scheme for `-workspace` (xcodebuild wants one): the workspace's own, else one
        from a project beside it. None when none is tracked; xcodebuild then decides."""
        pre = "" if rel == "." else f"{rel}/"
        schemes = [
            p
            for p in (f[len(pre) :].split("/") for f in tracked if f.startswith(pre) and f.endswith(".xcscheme"))
            if len(p) == 4 and re.search(r"\.(xcworkspace|xcodeproj)\Z", p[0]) and p[1] == "xcshareddata" and p[2] == "xcschemes"
        ]
        pick = next((p for p in schemes if p[0] == workspace), schemes[0] if schemes else None)
        return re.sub(r"\.xcscheme\Z", "", pick[3]) if pick else None

    # A step's phase: 0 = Node / Python / Go, 1 = iOS (after phase 0 everywhere: a Podfile may
    # read node_modules/). A directory's steps run in order and stop at the first failure.
    plan = []  # [(rel, [Step])]
    skipped_no_tool = ""

    def add(rel: str, argv, phase: int) -> None:
        nonlocal skipped_no_tool
        if shutil.which(argv[0]):
            entry = next((p for p in plan if p[0] == rel), None)
            if entry is None:
                entry = (rel, [])
                plan.append(entry)
            entry[1].append(Step(argv, phase))
        else:
            skipped_no_tool += f" {rel}({argv[0]})"

    # ---- Node / Python / Go
    lang_planned = set()
    for rel in manifest_dirs:
        ab = f"{WT}/{rel}"
        base_abs = f"{BASE}/{rel}"
        if not os.path.isdir(ab):
            continue
        cmd = []
        if is_file(f"{ab}/package.json"):
            # pnpm keeps node_modules in both; npm workspaces hoist to the root only.
            root_rel = node_install_root(rel)
            if os.path.isdir(f"{base_abs}/node_modules") or os.path.isdir(f"{BASE}/{root_rel}/node_modules"):
                rel = root_rel
                ab = f"{WT}/{rel}"
                cmd = plan_node(ab)
        elif is_file(f"{ab}/uv.lock") and os.path.isdir(f"{base_abs}/.venv"):
            cmd = ["uv", "sync"]
        elif is_file(f"{ab}/poetry.lock") and os.path.isdir(f"{base_abs}/.venv"):
            cmd = ["poetry", "install"]
        if not cmd or rel in lang_planned:
            continue
        lang_planned.add(rel)
        add(rel, cmd, 0)
    for rel in go_dirs:
        if os.path.isdir(f"{WT}/{rel}"):
            add(rel, ["go", "mod", "download"], 0)

    # ---- iOS
    for rel in js_sorted(ios_dirs.keys()):
        d = ios_dirs[rel]
        base_abs = f"{BASE}/{rel}"
        if not os.path.isdir(f"{WT}/{rel}"):
            continue
        # CocoaPods first: an app workspace references Pods.xcodeproj, so xcodebuild's
        # resolve below needs it. Only where the base checkout installed Pods/ and it is
        # not committed (a committed Pods/ already came with the checkout).
        if d.pods and os.path.isdir(f"{base_abs}/Pods") and not tracked_under(rel, "Pods"):
            add(rel, ["pod", "install"], 1)
        # Carthage: only where the base checkout has built frameworks.
        if d.carthage and os.path.isdir(f"{base_abs}/Carthage/Build") and not tracked_under(rel, "Carthage/Build"):
            add(rel, ["carthage", "bootstrap", "--use-xcframeworks"], 1)
        # A Swift package: resolve when the lockfile is tracked or the base has resolved it.
        if d.spm and (d.spm_resolved or os.path.isdir(f"{base_abs}/.build")):
            add(rel, ["swift", "package", "resolve"], 1)
        # An app: xcodebuild caches packages in DerivedData, keyed by the checkout path, so a
        # new worktree always starts cold. The tracked Package.resolved is the signal.
        if d.containers:
            all_ = js_sorted(d.containers)
            ws = next((c for c in all_ if c.endswith(".xcworkspace")), None)
            if ws:
                scheme = shared_scheme(rel, ws)
                add(rel, ["xcodebuild", "-resolvePackageDependencies", "-workspace", ws, *(["-scheme", scheme] if scheme else [])], 1)
            else:
                for proj in all_:
                    add(rel, ["xcodebuild", "-resolvePackageDependencies", "-project", proj], 1)

    if skipped_no_tool:
        say(f"not on PATH, skipped:{skipped_no_tool}")
    todo = [p for p in plan if p[1]]
    if not todo:
        return 0

    # ---- directories run concurrently, phase by phase, a directory's steps in order; one
    # line of summary, details only on failure
    def show(st: Step) -> str:
        return " ".join(f"'{a}'" if re.search(_WS, a) else a for a in st.argv)

    logdir = tempfile.mkdtemp(prefix="install-deps-")
    say(f"installing dependencies in {len(todo)} director{'y' if len(todo) == 1 else 'ies'} ...")
    failed = [None] * len(todo)

    def work(i: int, rel: str, mine) -> None:
        cwd = os.path.normpath(os.path.join(WT, rel))
        with open(f"{logdir}/{i}.log", "ab") as fd:
            for st in mine:
                try:
                    # PWD matches the bash subshell's `cd`, so tools see the logical path.
                    p = subprocess.run(
                        st.argv, cwd=cwd, env={**os.environ, "PWD": cwd}, stdin=subprocess.DEVNULL, stdout=fd, stderr=fd
                    )
                    if p.returncode != 0:
                        failed[i] = st
                        return
                except OSError:
                    failed[i] = st
                    return

    for phase in (0, 1):
        threads = []
        for i, (rel, steps) in enumerate(todo):
            mine = [s for s in steps if s.phase == phase]
            if failed[i] or not mine:
                continue
            t = threading.Thread(target=work, args=(i, rel, mine))
            t.start()
            threads.append(t)
        for t in threads:
            t.join()

    ok = "".join(f" {rel}" for i, (rel, _) in enumerate(todo) if not failed[i])
    if ok:
        say(f"installed:{ok}")
    for i, (rel, _) in enumerate(todo):
        st = failed[i]
        if not st:
            continue
        say(f"FAILED in {rel}: {show(st)} — run it by hand before implementing")
        log = ""
        try:
            with open(f"{logdir}/{i}.log", encoding="utf-8", errors="replace", newline="") as f:
                log = re.sub(r"\n\Z", "", f.read())
        except OSError:
            pass
        if log:
            print("\n".join(f"    {l}" for l in log.split("\n")[-15:]), file=sys.stderr)
    shutil.rmtree(logdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
