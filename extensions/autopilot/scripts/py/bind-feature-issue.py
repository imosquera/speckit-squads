#!/usr/bin/env python3
"""Bind a worktree to an existing GitHub issue by writing `.specify/feature.json`.

Usage: bind-feature-issue.py <issue-number> [worktree-path]

Goes through the git extension's shared writer, never a raw write: the writer
also gitignores the file and untracks a committed copy, so it cannot leak into
the next worktree (issues #21, #33).
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import importlib.util
import os
import re
import subprocess
import sys


def die(*lines):
    for l in lines:
        print(l, file=sys.stderr)
    sys.exit(1)


def main():
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    issue = sys.argv[1] if len(sys.argv) > 1 else ""
    worktree = (sys.argv[2] if len(sys.argv) > 2 else "") or os.getcwd()

    if not issue:
        die(f"Usage: {os.path.basename(sys.argv[0] or 'bind-feature-issue.py')} <issue-number> [worktree-path]")
    if not re.fullmatch(r"[0-9]+", issue):
        die(f"[autopilot] Issue number must be numeric, got: {issue}")

    def git(*a):
        try:
            return subprocess.run(["git", "-C", worktree, *a], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  encoding="utf-8", errors="replace")
        except OSError:
            return subprocess.CompletedProcess(a, 127, "", "")

    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        die(f"[autopilot] Not a git worktree: {worktree}")
    # Normalize to the top level so `.specify/` and `.gitignore` land there.
    worktree = re.sub(r"\n+\Z", "", git("rev-parse", "--show-toplevel").stdout)

    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        f"{here}/../../../git/scripts/py/git_common.py",
        f"{worktree}/.specify/extensions/git/scripts/py/git_common.py",
        f"{os.environ.get('CLAUDE_PROJECT_DIR', '')}/.specify/extensions/git/scripts/py/git_common.py",
    ]
    git_common = next((c for c in candidates if os.path.exists(c)), None)
    if not git_common:
        die(
            "[autopilot] Could not locate the git extension's git_common.py.",
            "[autopilot] The git extension is required — install it with:",
            "[autopilot]   specify extension add git",
        )

    sys.dont_write_bytecode = True  # never litter __pycache__ inside a consumer's .specify/
    sys.path.insert(0, os.path.dirname(os.path.abspath(git_common)))
    spec = importlib.util.spec_from_file_location("git_common", git_common)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["git_common"] = mod
    spec.loader.exec_module(mod)
    if not mod.write_feature_json(worktree, issue):
        sys.exit(1)

    print(f"[autopilot] Bound {worktree} to issue #{issue} (.specify/feature.json, gitignored).")


if __name__ == "__main__":
    main()
