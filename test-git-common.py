#!/usr/bin/env python3
"""Checks extensions/git/scripts/py/git_common.py (and initialize-repo.py) against temp git repos."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
PY_DIR = os.path.join(HERE, "extensions", "git", "scripts", "py")
sys.dont_write_bytecode = True  # importing git_common must not leave __pycache__ beside it
sys.path.insert(0, PY_DIR)
import git_common as gc  # noqa: E402

failures = 0


def check(name: str, cond: bool) -> None:
    global failures
    if not cond:
        print(f"FAIL: {name}", file=sys.stderr)
        failures += 1


def sh(cwd: str, *cmd: str) -> str:
    r = subprocess.run(list(cmd), cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stderr}")
    return r.stdout.strip()


tmps: list[str] = []


def mktemp(prefix: str) -> str:
    d = tempfile.mkdtemp(prefix=prefix)
    tmps.append(d)
    return d


def repo(branch: str = "042-demo") -> str:
    d = mktemp("git-common-")
    sh(d, "git", "init", "-q", "-b", branch)
    sh(d, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    return d


def quiet(f):
    """Silence the library's expected stderr chatter."""
    with contextlib.redirect_stderr(io.StringIO()):
        return f()


def read(p: str) -> str:
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def write(p: str, s: str) -> None:
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(s)


try:
    # Pure helpers
    check("effective strips one prefix", gc.effective_branch_name("feat/004-x") == "004-x")
    check("effective keeps 3 segments", gc.effective_branch_name("a/b/c") == "a/b/c")
    check("num sequential", gc.feature_num_from_branch("014-slug") == "014")
    check("num timestamp", gc.feature_num_from_branch("feat/20260319-143022-slug") == "20260319-143022")
    check("num none", gc.feature_num_from_branch("main") == "")
    check("branch ok", quiet(lambda: gc.check_feature_branch("001-x", True)))
    check("branch timestamp ok", quiet(lambda: gc.check_feature_branch("20260319-143022-x", True)))
    check("branch bad", not quiet(lambda: gc.check_feature_branch("main", True)))
    check("malformed timestamp bad", not quiet(lambda: gc.check_feature_branch("20260319-143022", True)))
    check("no git skips", quiet(lambda: gc.check_feature_branch("main", False)))
    check("jsonEscape", gc.json_escape('a"b\\c') == 'a\\"b\\\\c')

    # has_git / sidecar
    r = repo()
    plain = mktemp("git-common-plain-")
    check("hasGit repo", gc.has_git(r))
    check("hasGit plain", not gc.has_git(plain))
    check("sidecar path", (gc.source_issue_sidecar(r) or "").endswith("/.git/speckit-source-issue"))
    check("sidecar outside git", gc.source_issue_sidecar(plain) is None)

    # write / read / recover (mirrors test-feature-json)
    jpath = f"{r}/.specify/feature.json"
    check("write ok", quiet(lambda: gc.write_feature_json(r, "78")))
    check("read 78", gc.feature_source_issue(r) == "78")
    check("sidecar written", read(gc.source_issue_sidecar(r)) == "78\n")
    check("gitignored", ".specify/feature.json" in read(f"{r}/.gitignore").split("\n"))
    write(jpath, '{"feature_directory":"specs/042-demo"}\n')  # core's clobber
    check("recovered after clobber", quiet(lambda: gc.feature_source_issue(r)) == "78")
    check("file healed", json.loads(read(jpath)).get("source_issue") == 78)
    check("relink", quiet(lambda: gc.write_feature_json(r, "99")) and gc.feature_source_issue(r) == "99")
    check("dir write keeps issue", quiet(lambda: gc.write_feature_directory(r, 'specs/q"x')))
    check("merged shape", read(jpath) == '{"feature_directory":"specs/q\\"x","source_issue":99}\n')
    check("non-numeric refused", not quiet(lambda: gc.write_feature_json(r, "abc")))
    # printf fallback path: unparseable file
    write(jpath, 'garbage "source_issue": 7, "feature_directory": "specs/a\\"b"\n')
    quiet(lambda: gc.write_feature_json(r, "", "specs/new"))
    check("fallback rebuild", read(jpath) == '{"source_issue":7,"feature_directory":"specs/new"}\n')
    os.remove(jpath)
    os.remove(gc.source_issue_sidecar(r))
    check("no phantom issue", gc.feature_source_issue(r) == "")
    gi = read(f"{r}/.gitignore")
    gc.ignore_feature_json(r)
    check("ignore idempotent", read(f"{r}/.gitignore") == gi)

    # tracked (inherited) feature.json is purged and untracked
    t = repo()
    os.mkdir(f"{t}/.specify")
    write(f"{t}/.specify/feature.json", '{"source_issue":5}\n')
    write(f"{t}/.gitignore", "node_modules")  # no trailing newline
    sh(t, "git", "add", "-A")
    sh(t, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "tracked")
    quiet(lambda: gc.write_feature_directory(t, "specs/042-demo"))
    check("inherited issue dropped", gc.feature_source_issue(t) == "")
    check("untracked", sh(t, "git", "ls-files", ".specify/feature.json") == "")
    check("gitignore newline fixed", read(f"{t}/.gitignore").startswith("node_modules\n# Per-worktree"))

    # resolve_feature
    f = repo("feat/042-demo")
    os.makedirs(f"{f}/specs/042-demo")
    quiet(lambda: gc.write_feature_json(f, "42"))
    ident = gc.resolve_feature(f"{f}/specs")
    check("resolve branch", ident is not None and ident.branch == "feat/042-demo")
    check("resolve num", ident is not None and ident.num == "042")
    check("resolve dir", ident is not None and ident.directory == "specs/042-demo")
    check("resolve issue", ident is not None and ident.source_issue == "42")
    check("resolve worktree", ident is not None and ident.worktree == sh(f, "git", "rev-parse", "--show-toplevel"))
    os.environ["SPECIFY_FEATURE_DIRECTORY"] = "specs/pinned"
    pinned = gc.resolve_feature(f)
    check("env dir override", pinned is not None and pinned.directory == "specs/pinned")
    del os.environ["SPECIFY_FEATURE_DIRECTORY"]
    check("resolve outside git", gc.resolve_feature(plain) is None)

    # commit_excludes
    check("no config", len(gc.commit_excludes(f)) == 0)
    os.makedirs(f"{f}/.specify/extensions/git")
    write(
        f"{f}/.specify/extensions/git/git-config.yml",
        "auto_commit:\n  default: false\ncommit_exclude:\n  - graphify-out/   # generated\n  - \"dist/\"\n  - 'a b'\n# comment\nother: 1\n  - not-this\n",
    )
    check("excludes", gc.commit_excludes(f) == ["graphify-out/", "dist/", "a b"])

    # Xcode build output / per-user state
    root = gc.xcode_artifact_root
    check("artifact DerivedData", root("DerivedData/App/x.o") == "DerivedData")
    check("artifact nested DerivedData", root("App/DerivedData/Release/App.app") == "App/DerivedData")
    check("plain build/ is not an artifact", root("scripts/build/index.ts") is None)
    check("artifact xcuserdata", root("App.xcodeproj/xcuserdata/me.xcuserdatad/x.plist") == "App.xcodeproj/xcuserdata")
    check("artifact swiftpm xcuserdata", root(".swiftpm/xcode/xcuserdata/me.xcuserdatad/x.plist") == ".swiftpm/xcode/xcuserdata")
    check("artifact xcresult", root("Results/Run 1.xcresult/Info.plist") == "Results/Run 1.xcresult")
    check("artifact xcuserstate", root("UserInterfaceState.xcuserstate") == "UserInterfaceState.xcuserstate")
    check("artifact Pods", root("Pods/Alamofire/Source/AF.swift") == "Pods")
    check("not artifact source", root("Sources/App/BuildInfo.swift") is None)
    check("not artifact project", root("App.xcodeproj/project.pbxproj") is None)
    x = repo()
    write(f"{x}/.gitignore", "*.log")  # no trailing newline
    gc.ignore_xcode_artifacts(x)
    xi = read(f"{x}/.gitignore")
    check("xcode gitignore", all(pat in xi.split("\n") for pat in gc.XCODE_ARTIFACTS) and xi.startswith("*.log\n# Xcode"))
    gc.ignore_xcode_artifacts(x)
    check("xcode gitignore idempotent", read(f"{x}/.gitignore") == xi)
    os.makedirs(f"{x}/DerivedData/App")
    write(f"{x}/DerivedData/App/x.o", "o")
    write(f"{x}/.gitignore", "")  # pending detection must not lean on .gitignore
    os.makedirs(f"{x}/App.xcodeproj/xcuserdata")
    write(f"{x}/App.xcodeproj/xcuserdata/a.plist", "p")
    write(f"{x}/App.xcodeproj/project.pbxproj", "p")
    check("pending artifacts", gc.pending_xcode_artifacts(x) == ["App.xcodeproj/xcuserdata", "DerivedData"])

    # initialize-repo.py in a fresh project
    init_src = os.path.join(PY_DIR, "initialize-repo.py")
    if not os.path.exists(init_src):
        print("SKIP: initialize-repo.py not ported yet; its checks did not run", file=sys.stderr)
    else:
        p = mktemp("git-common-init-")
        dest = f"{p}/.specify/extensions/git/scripts/py"
        os.makedirs(dest)
        for n in ("initialize-repo.py", "git_common.py"):
            shutil.copy(os.path.join(PY_DIR, n), f"{dest}/{n}")
        write(f"{p}/.specify/extensions/git/git-config.yml", 'init_commit_message: "hello init"\n')
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

        def run():
            return subprocess.run([sys.executable, f"{dest}/initialize-repo.py"], cwd="/", env=env, capture_output=True, encoding="utf-8", errors="replace")

        r1 = run()
        check("init exit 0", r1.returncode == 0)
        check("init stderr", r1.stderr == "✓ Git repository initialized\n" and r1.stdout == "")
        check("init commit msg", sh(p, "git", "log", "-1", "--format=%s") == "hello init")
        check("init gitignore", ".specify/feature.json" in read(f"{p}/.gitignore"))
        check("init gitignore xcode", "DerivedData/" in read(f"{p}/.gitignore").split("\n"))
        r2 = run()
        check("init rerun skips", r2.returncode == 0 and r2.stderr == "[specify] Git repository already initialized; skipping\n")

    # feature_start_point: branch from fetched origin/<base> unless local work would be lost (issue #125).
    def commit(d: str, m: str) -> str:
        return sh(d, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", m)

    origin = repo("main")
    clone = mktemp("git-common-clone-")
    sh(clone, "git", "clone", "-q", origin, ".")
    sp = gc.feature_start_point(clone)
    check("start: level with origin -> origin/main", " ".join(sp.args) == "--no-track origin/main" and sp.warning == "")
    commit(origin, "moved")
    sp = gc.feature_start_point(clone)
    check("start: behind -> fetched origin/main", " ".join(sp.args) == "--no-track origin/main")
    check("start: fetch happened", sh(clone, "git", "rev-parse", "origin/main") == sh(origin, "git", "rev-parse", "HEAD"))
    sh(clone, "git", "merge", "-q", "--ff-only", "origin/main")
    commit(clone, "local only")
    sp = gc.feature_start_point(clone)
    check("start: ahead -> local, warned", len(sp.args) == 0 and "has commits origin/main lacks" in sp.warning)
    commit(origin, "moved again")
    sp = gc.feature_start_point(clone)
    check("start: diverged -> local, warned", len(sp.args) == 0 and "has commits origin/main lacks" in sp.warning)
    check("start: no origin -> HEAD", len(gc.feature_start_point(repo("main")).args) == 0)
    sh(clone, "git", "checkout", "-q", "--detach")
    check("start: detached -> HEAD", len(gc.feature_start_point(clone).args) == 0)
finally:
    for d in tmps:
        shutil.rmtree(d, ignore_errors=True)

if failures:
    print(f"{failures} check(s) failed", file=sys.stderr)
    sys.exit(1)
print("OK: git-common")
