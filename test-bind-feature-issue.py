#!/usr/bin/env python3
"""Checks extensions/autopilot/scripts/py/bind-feature-issue.py on temp repos."""
import os
import shutil
import subprocess
import sys

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "extensions/autopilot/scripts/py/bind-feature-issue.py")

failures = 0
tmps = []


def check(name, cond, detail=""):
    global failures
    if not cond:
        print(f"FAIL: {name}{chr(10) + detail if detail else ''}", file=sys.stderr)
        failures += 1


def sh(cwd, *cmd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stderr}")
    return r.stdout


def read(p):
    if not os.path.exists(p):
        return "<absent>"
    with open(p, encoding="utf-8") as f:
        return f.read()


def run_one(s, script):
    repo = os.path.realpath(tempfile.mkdtemp(prefix="bind-repo-"))
    tmps.append(repo)
    sh(repo, "git", "init", "-q", "-b", "042-demo")

    def put(files):
        for p, c in files.items():
            os.makedirs(os.path.dirname(os.path.join(repo, p)), exist_ok=True)
            with open(os.path.join(repo, p), "w", encoding="utf-8") as f:
                f.write(c)

    put(s.get("files", {}))
    os.makedirs(os.path.join(repo, "sub/dir"), exist_ok=True)
    open(os.path.join(repo, "sub/dir/.keep"), "w").close()
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    put(s.get("untracked", {}))
    env = dict(os.environ)
    env.pop("CLAUDE_PROJECT_DIR", None)
    cwd = s["cwd"](repo) if "cwd" in s else repo
    r = subprocess.run([sys.executable, script, *s["args"](repo)], cwd=cwd, env=env, capture_output=True,
                       encoding="utf-8", errors="replace")

    def norm(t):
        return t.replace(repo, "<REPO>")

    state = "\n".join([
        f"feature.json: {read(os.path.join(repo, '.specify/feature.json'))}",
        f".gitignore: {read(os.path.join(repo, '.gitignore'))}",
        f"ls-files: {sh(repo, 'git', 'ls-files')}",
        f"status: {sh(repo, 'git', 'status', '--porcelain', '--untracked-files=all')}",
    ])
    return {"code": r.returncode, "out": norm(r.stdout), "err": norm(r.stderr), "state": state}


def v_fresh(r):
    check("fresh: json", 'feature.json: {"source_issue":42}\n' in r["state"], r["state"])
    check("fresh: ignored", "\n.specify/feature.json\n" in r["state"], r["state"])
    check("fresh: bound line", r["out"] == "[autopilot] Bound <REPO> to issue #42 (.specify/feature.json, gitignored).\n", r["out"])


scenarios = [
    {"name": "no args", "args": lambda r: [], "expect": 1,
     "verify": lambda r: check("usage", "Usage: bind-feature-issue.py <issue-number> [worktree-path]" in r["err"])},
    {"name": "non-numeric", "args": lambda r: ["12a"], "expect": 1,
     "verify": lambda r: check("numeric msg", "must be numeric, got: 12a" in r["err"])},
    {"name": "not a worktree", "args": lambda r: ["5", "/nonexistent-bind-dir"], "expect": 1},
    {"name": "fresh repo, explicit path", "args": lambda r: ["42", r], "expect": 0, "verify": v_fresh},
    {"name": "default cwd", "args": lambda r: ["43"], "expect": 0},
    {"name": "empty path arg uses cwd", "args": lambda r: ["44", ""], "expect": 0},
    {"name": "subdirectory path", "args": lambda r: ["45", os.path.join(r, "sub/dir")], "expect": 0,
     "verify": lambda r: check("sub: top level", "Bound <REPO> to" in r["out"])},
    {"name": "invoked from subdirectory", "args": lambda r: ["46"], "cwd": lambda r: os.path.join(r, "sub/dir"), "expect": 0},
    {"name": "inherited tracked feature.json",
     "files": {".specify/feature.json": '{"source_issue":1,"feature_directory":"specs/001-old"}\n'},
     "args": lambda r: ["47", r], "expect": 0,
     "verify": lambda r: check("inherited: untracked + replaced",
                               "ls-files: .specify/feature.json" not in r["state"] and '{"source_issue":47}' in r["state"], r["state"])},
    {"name": "own untracked feature.json keeps feature_directory",
     "files": {".gitignore": "node_modules/\n"},
     "untracked": {".specify/feature.json": '{"feature_directory":"specs/042-demo"}\n'},
     "args": lambda r: ["48", r], "expect": 0,
     "verify": lambda r: check("own: merged", '"feature_directory":"specs/042-demo"' in r["state"] and '"source_issue":48' in r["state"], r["state"])},
    {"name": "unparseable feature.json", "untracked": {".specify/feature.json": 'not json "feature_directory": "specs/x"\n'},
     "args": lambda r: ["49", r], "expect": 0},
]

try:
    for s in scenarios:
        t = run_one(s, SCRIPT)
        check(f"{s['name']}: exit {s['expect']}", t["code"] == s["expect"], f"got {t['code']}\n{t['err']}")
        if "verify" in s:
            s["verify"](t)
finally:
    for p in tmps:
        shutil.rmtree(p, ignore_errors=True)

if failures:
    print(f"{failures} failure(s)", file=sys.stderr)
    sys.exit(1)
print(f"test-bind-feature-issue: {len(scenarios)} scenarios OK")
