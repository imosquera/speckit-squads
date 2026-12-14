#!/usr/bin/env python3
"""Checks the git extension's one handler for `commit_exclude` churn
(scrub-commit-exclude.py), its callers clean.py and create-pr.py, and auto-commit.py,
which holds excluded paths and untracked Xcode build/user state out of its commit
without scrubbing (issue #109). create-pr.py runs against a local bare origin and a stubbed gh;
nothing leaves the machine. Also create-pr.py's root, base and --title/--body-file (issue #124).
Usage: ./test-commit-exclude.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from os.path import join
sys.dont_write_bytecode = True  # importing git_common must not litter __pycache__
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = join(ROOT, "extensions/git/scripts/py")
sys.path.insert(0, SRC)
from git_common import write_feature_json  # noqa: E402

TMP = tempfile.mkdtemp(prefix="commit-exclude-")
PY = sys.executable
fail = 0


def js_str(v) -> str:
    """String(v) as the TS test compared it."""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "undefined"
    return str(v)


def check(what: str, desc: str, want, got) -> None:
    global fail
    if js_str(want) == js_str(got):
        print(f"  ok: {what} {desc}")
    else:
        print(f"  FAIL: {what} {desc} — expected '{js_str(want)}', got '{js_str(got)}'", file=sys.stderr)
        fail = 1


def contains(what: str, needle: str, hay: str) -> None:
    global fail
    if needle in hay:
        print(f"  ok: {what} mentions '{needle}'")
    else:
        indented = re.sub("(?m)^", "        ", hay)
        print(f"  FAIL: {what} does not mention '{needle}'\n{indented}", file=sys.stderr)
        fail = 1


def git(r: str, *args: str) -> str:
    p = subprocess.run(["git", "-C", r, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return re.sub(r"\n+\Z", "", p.stdout.decode("utf-8", errors="replace"))


def read(p: str) -> str:
    with open(p, encoding="utf-8") as f:
        return re.sub(r"\n+\Z", "", f.read())


def read_or_empty(p: str) -> str:
    try:
        return read(p)
    except OSError:
        return ""


def write(p: str, s: str) -> None:
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"{s}\n")


def write_raw(p: str, s: str) -> None:
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


EXT = ".specify/extensions/git"


def make_repo(r: str, excl: str = "  - graphify-out", extra: str = "auto_commit:\n  default: false\n") -> str:
    """A consumer-shaped repo: the extension under .specify/extensions/git/, graphify-out/ tracked and excluded."""
    os.makedirs(f"{r}/{EXT}/scripts", exist_ok=True)
    shutil.copytree(SRC, f"{r}/{EXT}/scripts/py", ignore=shutil.ignore_patterns("__pycache__"))
    write_raw(f"{r}/{EXT}/git-config.yml", f"squash_before_pr: true\ncommit_exclude:\n{excl}\n\n{extra}")
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    os.makedirs(f"{r}/graphify-out")
    write(f"{r}/graphify-out/graph.json", '{"nodes":[]}')
    write(f"{r}/app.txt", "source")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    return r


def run_in(cwd: str, cmd, env=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, env={**os.environ, **(env or {})})
    out = (p.stdout + p.stderr).decode("utf-8", errors="replace")
    return re.sub(r"\n+\Z", "", out), p.returncode


def script(r: str, name: str) -> str:
    return f"{r}/{EXT}/scripts/py/{name}.py"


def scrub(r: str, *args: str):
    return run_in(r, [PY, script(r, "scrub-commit-exclude"), "--repo", r, *args])


def dumps(x) -> str:
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


try:
    print("1. a modified excluded path is restored to HEAD; real work is untouched")
    R = make_repo(f"{TMP}/r1")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[1,2,3]}')
    write(f"{R}/app.txt", "edited")
    out, rc = scrub(R)
    check("scrub", "exit code", 0, rc)
    contains("scrub", "graphify-out", out)
    check("graph", "restored", '{"nodes":[]}', read(f"{R}/graphify-out/graph.json"))
    check("work", "preserved", "edited", read(f"{R}/app.txt"))

    print("2. untracked output under an excluded path is removed")
    R = make_repo(f"{TMP}/r2")
    os.makedirs(f"{R}/graphify-out/2026-09-10")
    write(f"{R}/graphify-out/2026-09-10/cost.json", '{"cost":1}')
    scrub(R)
    check("untracked", "removed", False, os.path.exists(f"{R}/graphify-out/2026-09-10/cost.json"))

    print("3. a STAGED excluded path is unstaged, not committed")
    R = make_repo(f"{TMP}/r3")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[9]}')
    write(f"{R}/app.txt", "edited")
    git(R, "add", "-A")
    scrub(R)
    check("staged", "index carries no excluded path", "", git(R, "diff", "--cached", "--name-only", "--", "graphify-out"))
    check("staged", "real work still staged", "app.txt", git(R, "diff", "--cached", "--name-only", "--", "app.txt"))

    print("4. auto-commit leaves excluded paths on disk and out of the commit (issue #109)")
    R = make_repo(f"{TMP}/r4", "  - graphify-out", "auto_commit:\n  default: true\n")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[7]}')
    write(f"{R}/graphify-out/new.json", '{"cost":1}')
    write(f"{R}/app.txt", "edited")
    git(R, "add", "-A")  # already staged by the flow
    run_in(R, [PY, script(R, "auto-commit"), "after_plan"])
    check("auto-commit", "modified graph survives", '{"nodes":[7]}', read(f"{R}/graphify-out/graph.json"))
    check("auto-commit", "untracked graph output survives", '{"cost":1}', read(f"{R}/graphify-out/new.json"))
    check("auto-commit", "real work committed", "app.txt", git(R, "show", "--name-only", "--pretty=", "HEAD", "--", "app.txt"))
    check("auto-commit", "commit carries no excluded path", "", git(R, "show", "--name-only", "--pretty=", "HEAD", "--", "graphify-out"))

    print("5. an empty commit_exclude list is a silent no-op")
    R = make_repo(f"{TMP}/r5", "  []")
    write_raw(f"{R}/{EXT}/git-config.yml", "commit_exclude: []\nauto_commit:\n  default: false\n")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[4]}')
    out, rc = scrub(R)
    check("empty-list", "exit code", 0, rc)
    check("empty-list", "no output", "", out)
    check("empty-list", "leaves the tree alone", '{"nodes":[4]}', read(f"{R}/graphify-out/graph.json"))

    print("6. a clean tree scrubs nothing and still exits 0")
    R = make_repo(f"{TMP}/r6")
    out, rc = scrub(R)
    check("clean-tree", "exit code", 0, rc)
    contains("clean-tree", "nothing to scrub", out)

    print("7. --require-clean flags dirt OUTSIDE the excluded paths only")
    R = make_repo(f"{TMP}/r7")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[5]}')
    check("require-clean", "excluded-only dirt exits 0", 0, scrub(R, "--require-clean")[1])
    write(f"{R}/app.txt", "edited")
    out, rc = scrub(R, "--require-clean")
    check("require-clean", "real dirt exits 2", 2, rc)
    contains("require-clean", "app.txt", out)

    print("8. a rebuild in flight is waited for, not raced (issue #55)")
    R = make_repo(f"{TMP}/r8")
    write(f"{R}/graphify-out/.rebuild.lock", "")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[6]}')
    out, rc = run_in(R, [PY, script(R, "scrub-commit-exclude"), "--repo", R], {"SPECKIT_SCRUB_LOCK_TIMEOUT": "2"})
    contains("lock", "Waiting for a rebuild in flight", out)
    contains("lock", "scrubbing anyway", out)
    check("lock", "still scrubs after the timeout", '{"nodes":[]}', read(f"{R}/graphify-out/graph.json"))

    print("9. create-pr and clean reach the one handler; auto-commit does not (issue #109)")
    check("auto-commit.py", "does not scrub", False, "scrub-commit-exclude.py" in read(join(SRC, "auto-commit.py")))
    for f in ("create-pr.py", "clean.py"):
        check(f, "calls scrub-commit-exclude.py", True, "scrub-commit-exclude.py" in read_or_empty(join(SRC, f)))
    check(
        "extension.yml",
        "declares scripts/py/scrub-commit-exclude.py",
        True,
        "scripts/py/scrub-commit-exclude.py" in read(join(ROOT, "extensions/git/extension.yml")),
    )

    print("10. a NEWLY ADDED excluded file is left neither staged nor on disk")
    R = make_repo(f"{TMP}/r10")
    os.makedirs(f"{R}/graphify-out/2026-09-10")
    write(f"{R}/graphify-out/2026-09-10/cost.json", '{"cost":1}')
    write(f"{R}/app.txt", "edited")
    git(R, "add", "-A")
    scrub(R)
    check("new-addition", "index carries no excluded path", "", git(R, "diff", "--cached", "--name-only", "--", "graphify-out"))
    check("new-addition", "nothing left untracked", "", git(R, "ls-files", "--others", "--exclude-standard", "--", "graphify-out"))
    check("new-addition", "removed from disk", False, os.path.exists(f"{R}/graphify-out/2026-09-10/cost.json"))
    check("new-addition", "real work still staged", "app.txt", git(R, "diff", "--cached", "--name-only", "--", "app.txt"))

    print("11. auto-commit enabled: commits real work, holds out excluded paths, appends Closes #N")
    R = make_repo(f"{TMP}/r11", "  - graphify-out", "auto_commit:\n  default: true\n")
    write_feature_json(R, "7")
    git(R, "add", "-A")
    git(R, "commit", "-qm", "link")
    write(f"{R}/app.txt", "edited")
    git(R, "add", "app.txt")
    write(f"{R}/graphify-out/graph.json", '{"nodes":[8]}')
    out, rc = run_in(R, [PY, script(R, "auto-commit"), "after_plan"])
    check("auto-commit-on", "exit code", 0, rc)
    check("auto-commit-on", "message", "[Spec Kit] Auto-commit after plan\n\nCloses #7", git(R, "log", "-1", "--pretty=%B"))
    check("auto-commit-on", "commit touches only app.txt", "app.txt", git(R, "show", "--name-only", "--pretty=", "HEAD"))

    print("11b. auto-commit disabled: says so on stderr, commits nothing (issue #122)")
    R = make_repo(f"{TMP}/r11b")
    write(f"{R}/app.txt", "edited")
    out, rc = run_in(R, [PY, script(R, "auto-commit"), "after_specify"])
    check("auto-commit-off", "exit code", 0, rc)
    contains("auto-commit-off", "auto-commit disabled for after_specify; nothing committed", out)
    check("auto-commit-off", "nothing committed", "base", git(R, "log", "-1", "--pretty=%s"))
    os.remove(f"{R}/{EXT}/git-config.yml")
    out, rc = run_in(R, [PY, script(R, "auto-commit"), "after_specify"])
    check("auto-commit-no-config", "exit code", 0, rc)
    contains("auto-commit-no-config", "auto-commit disabled for after_specify (no git-config.yml)", out)

    print("12. create-pr --draft: draft, #N title, Closes #N, labels copied minus autopilot:*, excluded history reset")
    R = make_repo(f"{TMP}/r12")
    bare = f"{TMP}/r12-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], capture_output=True)
    git(R, "remote", "add", "origin", bare)
    git(R, "push", "-q", "origin", "main")
    git(R, "checkout", "-qb", "042-demo")
    os.makedirs(f"{R}/specs/042-demo")
    write(f"{R}/specs/042-demo/spec.md", "# Feature Specification: Demo thing\n\nbody")
    write_feature_json(R, "7")
    write(f"{R}/graphify-out/graph.json", '{"nodes":["branch"]}')
    git(R, "add", "-A")
    git(R, "commit", "-qm", "spec and a stray graph")
    write(f"{R}/app.txt", "feature")
    git(R, "commit", "-qam", "work")

    # Stub gh: logs argv as JSON lines; no PR exists yet; issue #7 has three labels.
    BIN = f"{TMP}/bin"
    LOG = f"{TMP}/gh.log"
    os.makedirs(BIN)
    write_raw(
        f"{BIN}/gh",
        f"""#!{PY}
import json, os, sys
a = sys.argv[1:]
with open({LOG!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(a, separators=(",", ":"), ensure_ascii=False) + "\\n")
k = " ".join(a[:2])
if k == "pr view":
    if not os.environ.get("GH_STUB_PR_EXISTS"):
        sys.exit(1)
    print("https://example.test/pull/1")
if k == "pr edit" and os.environ.get("GH_STUB_EDIT_FAILS"):
    sys.exit(1)
if k == "pr create":
    print("https://example.test/pull/1")
if k == "issue view":
    print("p1\\nautopilot:claimed\\nfeature")
""",
    )
    os.chmod(f"{BIN}/gh", 0o755)
    gh_env = {"PATH": f"{BIN}:{os.environ.get('PATH', '')}", "CLAUDE_CODE_SESSION_ID": "", "CLAUDE_CODE_BRIDGE_SESSION_ID": ""}
    out, rc = run_in(R, [PY, script(R, "create-pr"), "--draft"], gh_env)
    check("create-pr", "exit code", 0, rc)
    contains("create-pr", "[OK] Draft PR created: https://example.test/pull/1", out)
    calls = [json.loads(l) for l in read_or_empty(LOG).split("\n") if l]
    create = next((c for c in calls if c[:2] == ["pr", "create"]), [])

    def flag(f: str) -> str:
        i = (create.index(f) if f in create else -1) + 1
        return create[i] if i < len(create) else ""

    check("create-pr", "--draft passed", True, "--draft" in create)
    check("create-pr", "title", "#7: Demo thing", flag("--title"))
    check("create-pr", "base", "main", flag("--base"))
    contains("create-pr body", "Closes #7", flag("--body"))
    edit = next((c for c in calls if c[:2] == ["pr", "edit"]), [])
    check("create-pr", "labels copied", '["pr","edit","042-demo","--add-label","p1","--add-label","feature"]', dumps(edit))
    check("create-pr", "pushed to the bare origin as one squashed commit", "1", git(bare, "rev-list", "--count", "main..042-demo"))
    check("create-pr", "excluded path carries no branch change", "", git(bare, "diff", "--name-only", "main", "042-demo", "--", "graphify-out"))
    contains("create-pr squash", "Closes #7", git(bare, "log", "-1", "--pretty=%B", "042-demo"))

    print("13. auto-commit never commits Xcode build output or per-user state, even with no .gitignore")
    R = make_repo(f"{TMP}/r13", "  []", "auto_commit:\n  default: true\n")
    os.makedirs(f"{R}/Pods")
    write(f"{R}/Pods/Manifest.lock", "committed by this team")
    git(R, "add", "-A")
    git(R, "commit", "-qm", "commit Pods/")
    junk = [
        "DerivedData/App/Build/Intermediates.noindex/x.o",
        "DerivedData/App/Build/Products/Release-iphoneos/App.app/Info.plist",
        ".build/checkouts/Kit/Package.swift",
        "App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist",
        "App.xcodeproj/project.xcworkspace/xcuserdata/me.xcuserdatad/UserInterfaceState.xcuserstate",
        ".swiftpm/xcode/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist",
        "TestResults/Run 1.xcresult/Info.plist",
        "Stray.xcuserstate",
    ]
    for f in junk:
        os.makedirs(os.path.dirname(join(R, f)), exist_ok=True)
        write(join(R, f), "generated")
    write(f"{R}/Pods/Manifest.lock", "bumped")  # tracked: the team's convention, still committed
    write(f"{R}/app.txt", "edited")
    git(R, "add", "--", "DerivedData")  # an agent already staged some of it
    out, rc = run_in(R, [PY, script(R, "auto-commit"), "after_implement"])
    check("xcode", "exit code", 0, rc)
    contains("xcode", "Held out Xcode build/user state", out)
    committed = ",".join(sorted(git(R, "show", "--name-only", "--pretty=", "HEAD").split("\n")))
    check("xcode", "commit carries only real work and tracked Pods/", "Pods/Manifest.lock,app.txt", committed)
    check("xcode", "build output left on disk", "generated", read(f"{R}/DerivedData/App/Build/Intermediates.noindex/x.o"))
    check("xcode", "nothing staged afterwards", "", git(R, "diff", "--cached", "--name-only"))

    print("14. only Xcode artifacts changed -> nothing to commit, exit 0")
    out, rc = run_in(R, [PY, script(R, "auto-commit"), "after_implement"])
    check("xcode-only", "exit code", 0, rc)
    contains("xcode-only", "Nothing to commit after after_implement", out)

    # Issue #124. Each run starts from an empty gh log and returns the calls it made.
    class PR:
        def __init__(self, out, rc, made):
            self.out, self.rc, self.made = out, rc, made

        def call(self, verb: str):
            return next((c for c in self.made if c[:2] == ["pr", verb]), [])

        def arg(self, verb: str, f: str) -> str:
            c = self.call(verb)
            if f not in c:
                return ""
            i = c.index(f) + 1
            return c[i] if i < len(c) else ""

    def create_pr(cwd: str, script_root: str, args, env=None) -> PR:
        if os.path.exists(LOG):
            os.remove(LOG)
        out, rc = run_in(cwd, [PY, script(script_root, "create-pr"), *args], {**gh_env, **(env or {})})
        made = [json.loads(l) for l in read(LOG).split("\n")] if os.path.exists(LOG) else []
        return PR(out, rc, made)

    def with_origin(name: str):
        r = make_repo(f"{TMP}/{name}")
        o = f"{TMP}/{name}-origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", o], capture_output=True)
        git(r, "remote", "add", "origin", o)
        git(r, "push", "-q", "origin", "main")
        return r, o

    def land_upstream(o: str, file: str, text: str) -> None:
        """Someone else lands a commit on origin's main; the test repo's origin/main does not move."""
        c = f"{o}.clone"
        subprocess.run(["git", "clone", "-q", o, c], capture_output=True)
        git(c, "config", "user.email", "u@u")
        git(c, "config", "user.name", "u")
        write(f"{c}/{file}", text)
        git(c, "add", "-A")
        git(c, "commit", "-qm", "upstream")
        git(c, "push", "-q", "origin", "main")

    print("15. create-pr from a feature worktree, through the MAIN checkout's script path (issue #124)")
    M, O = with_origin("r15")
    W = f"{TMP}/r15-wt"
    git(M, "worktree", "add", "-q", "-b", "043-wt", W, "main")
    write_feature_json(W, "9")
    write(f"{W}/app.txt", "from the worktree")
    git(W, "add", "-A")
    git(W, "commit", "-qm", "work")
    p = create_pr(W, M, [])
    check("worktree", "exit code", 0, p.rc)
    contains("worktree", "(branch 043-wt)", p.out)
    check("worktree", "head is the worktree's branch, not main", "043-wt", p.arg("create", "--head"))
    check("worktree", "title from the worktree's own linkage", "#9: 043-wt", p.arg("create", "--title"))
    check("worktree", "worktree branch pushed", "from the worktree", git(O, "show", "043-wt:app.txt"))
    check("worktree", "main checkout still on main", "main", git(M, "rev-parse", "--abbrev-ref", "HEAD"))

    print("16. a stale local base: the squash is cut at origin/<base>, not at the local branch")
    M, O = with_origin("r16")
    land_upstream(O, "upstream.txt", "landed on origin after local main was last pulled")
    git(M, "checkout", "-qb", "044-stale")
    git(M, "pull", "-q", "--ff-only", O, "main")  # by URL: the branch has the commit, origin/main does not move
    write(f"{M}/app.txt", "one")
    git(M, "commit", "-qam", "one")
    write(f"{M}/app.txt", "two")
    git(M, "commit", "-qam", "two")
    check("stale-base", "local main is behind the branch", "3", git(M, "rev-list", "--count", "main..HEAD"))
    check("stale-base", "origin/main is stale too until the script fetches", git(M, "rev-parse", "main"), git(M, "rev-parse", "origin/main"))
    p = create_pr(M, M, [])
    check("stale-base", "exit code", 0, p.rc)
    check("stale-base", "squashed commit sits on origin's main", git(O, "rev-parse", "main"), git(O, "rev-parse", "044-stale~1"))
    check("stale-base", "PR diff carries only the feature's file", "app.txt", git(O, "diff", "--name-only", "main...044-stale"))
    check("stale-base", "squash lists only the feature's commits", "044-stale\n\n- one\n- two", git(O, "log", "-1", "--pretty=%B", "044-stale"))

    print("17. --title / --body-file on create: both used, Closes #N and the session footer kept")
    M, O = with_origin("r17")
    git(M, "checkout", "-qb", "045-flags")
    write_feature_json(M, "7")
    write(f"{M}/app.txt", "flags")
    git(M, "add", "-A")
    git(M, "commit", "-qm", "work")
    write(f"{M}/app.txt", "more flags")
    git(M, "commit", "-qam", "more work")
    write(f"{TMP}/body.md", "## What changed\n\nA hand-written body.")
    p = create_pr(M, M, ["--title", "Custom title", "--body-file", f"{TMP}/missing.md"])
    check("body-file missing", "exit code", 1, p.rc)
    contains("body-file missing", "cannot read --body-file", p.out)
    check("body-file missing", "gh never called", "[]", dumps(p.call("create")))
    check("body-file missing", "nothing pushed", "", git(O, "branch", "--list", "045-flags"))
    p = create_pr(M, M, ["--title"])
    check("title without a value", "exit code", 1, p.rc)
    p = create_pr(M, M, ["--title", "--draft"])
    check("title swallowing a flag", "exit code", 1, p.rc)
    contains("title swallowing a flag", "--title needs a value", p.out)
    write(f"{TMP}/blank.md", "  ")
    p = create_pr(M, M, ["--body-file", f"{TMP}/blank.md"])
    check("body-file empty", "exit code", 1, p.rc)
    check("body-file empty", "nothing pushed", "", git(O, "branch", "--list", "045-flags"))
    p = create_pr(M, M, ["--title", "Custom title", "--body-file", f"{TMP}/body.md"], {"CLAUDE_CODE_SESSION_ID": "sess-1"})
    check("flags", "exit code", 0, p.rc)
    check("flags", "title overrides the default, #N prefix kept", "#7: Custom title", p.arg("create", "--title"))
    check("flags", "body starts with the file", True, p.arg("create", "--body").startswith("## What changed\n\nA hand-written body.\n\nCloses #7"))
    check("flags", "generated description replaced", False, "See branch" in p.arg("create", "--body"))
    contains("flags body", "claude --resume sess-1", p.arg("create", "--body"))
    check("flags", "squash commit subject is the --title", "#7: Custom title", git(O, "log", "-1", "--pretty=%s", "045-flags"))

    print("18. --title / --body-file on a PR that already exists: edited, not recreated")
    write(f"{TMP}/body.md", "Rewritten. Fixes #7")
    p = create_pr(M, M, ["--title", "#7: Second title", "--body-file", f"{TMP}/body.md"], {"GH_STUB_PR_EXISTS": "1"})
    check("exists", "exit code", 0, p.rc)
    check("exists", "no second create", "[]", dumps(p.call("create")))
    check(
        "exists",
        "edited with exactly the title and body",
        '["pr","edit","045-flags","--title","#7: Second title","--body","Rewritten. Fixes #7"]',
        dumps(p.call("edit")),
    )
    contains("exists", "[OK] PR already exists: https://example.test/pull/1", p.out)
    p = create_pr(M, M, ["--title", "Third"], {"GH_STUB_PR_EXISTS": "1"})
    check("exists", "title alone leaves the body alone", '["pr","edit","045-flags","--title","#7: Third"]', dumps(p.call("edit")))
    p = create_pr(M, M, [], {"GH_STUB_PR_EXISTS": "1"})
    check(
        "exists",
        "no flags: only the label copy edits the PR",
        '["pr","edit","045-flags","--add-label","p1","--add-label","feature"]',
        dumps(p.call("edit")),
    )
    inert = "Fixes #70\n\n```\nCloses #7\n```\n\nRun `Closes #7` <!-- Closes #7 -->"
    write(f"{TMP}/body.md", inert)
    p = create_pr(M, M, ["--body-file", f"{TMP}/body.md"], {"GH_STUB_PR_EXISTS": "1"})
    check(
        "exists",
        "another issue, a code fence, inline code and a comment do not count as closing #7",
        f"{inert}\n\nCloses #7",
        p.arg("edit", "--body"),
    )
    os.makedirs(f"{M}/notes")
    write(f"{M}/notes/body.md", "From a subdirectory.")
    p = create_pr(f"{M}/notes", M, ["--body-file", "body.md"], {"GH_STUB_PR_EXISTS": "1"})
    check("exists", "a relative --body-file is read from the caller's cwd", "From a subdirectory.\n\nCloses #7", p.arg("edit", "--body"))
    p = create_pr(M, M, ["--title", "Fourth"], {"GH_STUB_PR_EXISTS": "1", "GH_STUB_EDIT_FAILS": "1"})
    check("exists", "a failed gh pr edit is fatal", 1, p.rc)
    contains("exists", "[specify] Error: could not update the existing PR", p.out)

    print("19. a local base AHEAD of origin: its commit stays its own, outside the feature's squash")
    M, O = with_origin("r19")
    write(f"{M}/base.txt", "committed on main, not pushed")
    git(M, "add", "-A")
    git(M, "commit", "-qm", "unpushed base work")
    git(M, "checkout", "-qb", "047-ahead")
    write(f"{M}/app.txt", "one")
    git(M, "commit", "-qam", "one")
    write(f"{M}/app.txt", "two")
    git(M, "commit", "-qam", "two")
    p = create_pr(M, M, [])
    check("ahead", "exit code", 0, p.rc)
    check("ahead", "squash holds only the feature's file", "app.txt", git(O, "show", "--name-only", "--pretty=", "047-ahead"))
    check("ahead", "the base's commit survives under it", "unpushed base work", git(O, "log", "-1", "--pretty=%s", "047-ahead~1"))

    print("20. origin rebuilt an excluded path after the fork: the reset goes to the fork point, not the base's tip")
    M, O = with_origin("r20")
    git(M, "checkout", "-qb", "048-graph")
    write(f"{M}/graphify-out/graph.json", '{"nodes":["branch"]}')
    git(M, "commit", "-qam", "a stray graph")
    write(f"{M}/app.txt", "feature")
    git(M, "commit", "-qam", "work")
    land_upstream(O, "graphify-out/graph.json", '{"nodes":["rebuilt on main"]}')
    p = create_pr(M, M, [])
    check("fork-point reset", "exit code", 0, p.rc)
    check("fork-point reset", "PR diff carries only real work", "app.txt", git(O, "diff", "--name-only", "main...048-graph"))

    print("21. script inside a linked worktree, run from another checkout: refused, nothing touched")
    M, O = with_origin("r21")
    git(M, "worktree", "add", "-q", "-b", "061-wt", f"{TMP}/r21-wt", "main")
    git(M, "checkout", "-qb", "060-other")
    write(f"{M}/app.txt", "one")
    git(M, "commit", "-qam", "one")
    write(f"{M}/app.txt", "two")
    git(M, "commit", "-qam", "two")
    git(M, "push", "-q", "origin", "060-other")
    pushed = git(O, "rev-parse", "060-other")
    p = create_pr(M, f"{TMP}/r21-wt", [])
    check("mirror", "exit code", 1, p.rc)
    contains("mirror", "Refusing to guess", p.out)
    check("mirror", "pushed branch not rewritten", pushed, git(O, "rev-parse", "060-other"))
    check("mirror", "local branch not squashed", "2", git(M, "rev-list", "--count", "main..060-other"))
    check("mirror", "gh never called", False, os.path.exists(LOG))
    p = create_pr(TMP, M, [])
    check("outside a repo", "exit code", 1, p.rc)
    contains("outside a repo", "not inside a git repository", p.out)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("commit_exclude check: ok" if fail == 0 else "commit_exclude check: FAILED")
sys.exit(fail)
