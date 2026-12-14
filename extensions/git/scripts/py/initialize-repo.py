#!/usr/bin/env python3
"""Git extension: initialize-repo.py

Initialize a Git repository with an initial commit. All messages go to stderr.
Customizable: replace this script to add other .gitignore templates, default branch
config, git-flow, LFS, signing, etc.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ inside a consumer's committed .specify/
sys.path.insert(0, HERE)
from git_common import _WS, ignore_feature_json, ignore_xcode_artifacts  # noqa: E402


def find_project_root(start: str):
    d = start
    while d != "/":
        if os.path.exists(f"{d}/.specify") or os.path.exists(f"{d}/.git"):
            return d
        d = os.path.dirname(d)
    return None


def run(*cmd: str):
    r = subprocess.run(list(cmd), capture_output=True)
    out = (r.stdout + r.stderr).decode("utf-8", errors="replace")
    return r.returncode == 0, re.sub(r"\n+\Z", "", out)


def main() -> int:
    repo_root = find_project_root(HERE) or os.getcwd()
    os.chdir(repo_root)

    commit_msg = "[Spec Kit] Initial commit"
    try:
        with open(f"{repo_root}/.specify/extensions/git/git-config.yml", encoding="utf-8", errors="replace", newline="") as f:
            text = f.read()
        msgs = []
        for line in text.split("\n"):
            if line.startswith("init_commit_message:"):
                v = re.sub(f"^init_commit_message:{_WS}*", "", line)
                v = re.sub(r"^[\"']", "", v)
                v = re.sub(r"[\"']*\Z", "", v)
                msgs.append(v)
        msg = re.sub(r"\n+\Z", "", "\n".join(msgs))
        if msg:
            commit_msg = msg
    except OSError:
        pass  # no config: keep the default

    if not shutil.which("git"):
        print("[specify] Warning: Git not found; skipped repository initialization", file=sys.stderr)
        return 0

    if run("git", "rev-parse", "--is-inside-work-tree")[0]:
        print("[specify] Git repository already initialized; skipping", file=sys.stderr)
        return 0

    def step(label: str, *cmd: str) -> None:
        ok, out = run(*cmd)
        if not ok:
            print(f"[specify] Error: {label} failed: {out}", file=sys.stderr)
            sys.exit(1)

    step("git init", "git", "init", "-q")
    # Ignore per-worktree feature identity from the first commit (issue #33).
    ignore_feature_json(repo_root)
    # Keep DerivedData/, xcuserdata/, Pods/, *.xcresult ... out of the first commit.
    ignore_xcode_artifacts(repo_root)
    step("git add", "git", "add", ".")
    step("git commit", "git", "commit", "--allow-empty", "-q", "-m", commit_msg)

    print("✓ Git repository initialized", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
