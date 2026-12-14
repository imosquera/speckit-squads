#!/usr/bin/env python3
"""Git extension: worktree-add.py — create a worktree under the same
<parent-of-primary>/<project>.worktrees/<branch> convention as create-new-feature.py.
Exit: 0 ok, 1 git/worktree failure, 2 usage.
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
from git_common import _WS, effective_branch_name, write_feature_directory  # noqa: E402

USAGE = f"Usage: {os.path.abspath(sys.argv[0])} [--path <absolute-path>] [--parent <absolute-path>] <branch> [start-point]"

_SHQ_ESC = {"\n": "\\n", "\t": "\\t", "\r": "\\r", "\\": "\\\\", "'": "\\'"}


def shq(s: str) -> str:
    """bash `printf %q`."""
    if s == "":
        return "''"
    if re.search("[\x00-\x1f\x7f]", s):
        body = re.sub("[\x00-\x1f\x7f\\\\']", lambda m: _SHQ_ESC.get(m.group(0), f"\\{ord(m.group(0)):03o}"), s)
        return f"$'{body}'"
    return re.sub(r"[ \t'\"\\|&;()<>!{}*\[?\]^$`,]|^[~#]", lambda m: "\\" + m.group(0), s)


def usage_exit(msg: str = ""):
    if msg:
        print(msg, file=sys.stderr)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


def git(*args: str):
    r = subprocess.run(["git", *args], capture_output=True)
    out = r.stdout.decode("utf-8", errors="replace")
    err = r.stderr.decode("utf-8", errors="replace")
    return r.returncode == 0, re.sub(r"\n+\Z", "", out), re.sub(r"\n+\Z", "", out + err)


def main() -> int:
    explicit_path = ""
    explicit_parent = ""
    pos = []
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--path", "--parent"):
            i += 1
            if i >= len(argv):
                usage_exit(f"Error: {a} requires a value")
            if a == "--path":
                explicit_path = argv[i]
            else:
                explicit_parent = argv[i]
        elif a in ("--help", "-h"):
            print(USAGE)
            return 0
        elif a.startswith("--"):
            usage_exit(f"Error: Unknown option: {a}")
        else:
            pos.append(a)
        i += 1
    if len(pos) < 1 or len(pos) > 2:
        usage_exit()
    branch = pos[0]
    start_point = pos[1] if len(pos) > 1 else ""
    if re.search(_WS, branch):
        print("Error: Branch name cannot contain whitespace", file=sys.stderr)
        return 2

    if not shutil.which("git"):
        print("[specify] Warning: Git is not installed; cannot create worktree", file=sys.stderr)
        return 1
    if not git("rev-parse", "--is-inside-work-tree")[0]:
        print("[specify] Warning: Current directory is not a Git repository; cannot create worktree", file=sys.stderr)
        return 1
    repo_root = git("rev-parse", "--show-toplevel")[1]
    os.chdir(repo_root)

    if explicit_path:
        worktree_path = explicit_path
    else:
        first = git("worktree", "list", "--porcelain")[1].split("\n")[0]
        m = re.match(r"worktree ([^\n\r\u2028\u2029]*)", first)
        primary = (m.group(1) if m else "") or repo_root
        project = re.sub(r"-(main|master|trunk)\Z", "", os.path.basename(primary))
        parent = explicit_parent or os.environ.get("SPECKIT_WORKTREE_PARENT") or f"{os.path.dirname(primary)}/{project}.worktrees"
        os.makedirs(parent, exist_ok=True)
        worktree_path = f"{parent}/{branch}"

    if os.path.exists(worktree_path):
        print(f"Error: Worktree target path '{worktree_path}' already exists.", file=sys.stderr)
        print("       Choose a different branch/path or pass --path to override.", file=sys.stderr)
        return 1

    if start_point:
        add = git("worktree", "add", "-b", branch, worktree_path, start_point)
    elif git("show-ref", "--verify", "--quiet", f"refs/heads/{branch}")[0]:
        add = git("worktree", "add", worktree_path, branch)
    else:
        add = git("worktree", "add", "-b", branch, worktree_path)
    if not add[0]:
        print(f"Error: Failed to create worktree for branch '{branch}'.", file=sys.stderr)
        if add[2]:
            print(add[2], file=sys.stderr)
        return 1

    # feature_directory only: core Spec Kit's get_feature_paths() hard-errors without it.
    # Never a source_issue — this script is handed a branch, not an issue.
    write_feature_directory(worktree_path, f"specs/{effective_branch_name(branch)}")

    # Best effort: seed the graph and install deps; neither can fail worktree creation.
    for s in ("seed-graph.py", "install-deps.py"):
        if os.path.exists(f"{HERE}/{s}"):
            sys.stdout.flush()
            sys.stderr.flush()
            subprocess.run([sys.executable, f"{HERE}/{s}", worktree_path])

    print(f"BRANCH_NAME: {branch}")
    print(f"WORKTREE_PATH: {worktree_path}")
    print(f"# NEXT STEP: cd {shq(worktree_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
