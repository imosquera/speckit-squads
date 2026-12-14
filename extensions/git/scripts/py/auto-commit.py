#!/usr/bin/env python3
"""git extension: auto-commit.py

Commit changes after a Spec Kit command completes, per the auto_commit
section of git-config.yml. commit_exclude paths are held out of the commit
(issue #22) but not scrubbed: that threw away graph rebuilds between phases
(issue #109). create-pr.py and clean.py still scrub. Untracked Xcode build output
and per-user state (DerivedData/, xcuserdata/, *.xcresult, ... see XCODE_ARTIFACTS)
is held out the same way, whether or not the project's .gitignore covers it.

Usage: auto-commit.py <event_name>     e.g. auto-commit.py after_specify
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # importing a local module must not litter __pycache__ (inside .specify/)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # bun writes UTF-8 whatever the locale
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from git_common import _WS, commit_excludes, feature_source_issue, pending_xcode_artifacts  # noqa: E402

# JavaScript's /m `^`: start of input or after any line terminator.
_BOL = "(?:^|(?<=[\n\r  ]))"


def find_project_root(d: str):
    while d != "/":
        if os.path.isdir(f"{d}/.specify") or os.path.isdir(f"{d}/.git"):
            return d
        d = os.path.dirname(d)
    return None


def git(*args: str):
    r = subprocess.run(["git", *args], capture_output=True)
    out = (r.stdout + r.stderr).decode("utf-8", errors="replace")
    return r.returncode == 0, re.sub(r"\n+\Z", "", out)


def scalar(line: str) -> str:
    return re.sub(_WS, "", re.sub(f"^[^:]*:{_WS}*", "", line)).lower()


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    if not event:
        print(f"Usage: {os.path.abspath(sys.argv[0])} <event_name>", file=sys.stderr)
        return 1

    root = find_project_root(HERE) or os.getcwd()
    os.chdir(root)

    if not shutil.which("git"):
        print("[specify] Warning: Git not found; skipped auto-commit", file=sys.stderr)
        return 0
    if not git("rev-parse", "--is-inside-work-tree")[0]:
        print("[specify] Warning: Not a Git repository; skipped auto-commit", file=sys.stderr)
        return 0

    try:
        with open(f"{root}/.specify/extensions/git/git-config.yml", encoding="utf-8", errors="replace", newline="") as f:
            cfg = f.read()
    except OSError:
        # Say so: the hook is mandatory, and a silent exit 0 reads as "committed" (issue #122).
        print(f"[specify] auto-commit disabled for {event} (no git-config.yml); nothing committed", file=sys.stderr)
        return 0

    esc = re.escape(event)
    enabled = False
    message = ""
    in_auto = False
    in_event = False
    default_enabled = False
    # `while read` drops a final line with no trailing newline; so do we.
    for line in cfg.split("\n")[:-1]:
        if line.startswith("auto_commit:"):
            in_auto = True
            in_event = False
            continue
        if in_auto and re.match("[a-z]", line):
            break
        if not in_auto:
            continue
        if re.match(f"{_WS}+default:{_WS}", line) and scalar(line) == "true":
            default_enabled = True
        if re.match(f"{_WS}+{esc}:", line):
            in_event = True
            continue
        if in_event:
            if re.match(f"{_WS}{{2}}[a-z]", line) and not re.match(f"{_WS}{{4}}", line):
                in_event = False
                continue
            if re.search(f"{_WS}+enabled:", line):
                v = scalar(line)
                if v == "true":
                    enabled = True
                if v == "false":
                    enabled = False
            if re.search(f"{_WS}+message:", line):
                message = re.sub(r"[\"']*\Z", "", re.sub(r"^[\"']", "", re.sub(f"^[^:]*:{_WS}*", "", line)))
    # The default applies only when the event has no section of its own.
    if not enabled and default_enabled and not re.search(f"{_BOL}{_WS}*{esc}:", cfg):
        enabled = True
    if not enabled:
        print(f"[specify] auto-commit disabled for {event}; nothing committed", file=sys.stderr)
        return 0

    if (
        git("diff", "--quiet", "HEAD")[0]
        and git("diff", "--cached", "--quiet")[0]
        and not git("ls-files", "--others", "--exclude-standard")[1]
    ):
        print(f"[specify] No changes to commit after {event}", file=sys.stderr)
        return 0

    command = re.sub("^before_", "", re.sub("^after_", "", event))
    phase = "before" if event.startswith("before_") else "after"
    message = message or f"[Spec Kit] Auto-commit {phase} {command}"

    # `Closes #N` on after_* only; a before_* commit is a checkpoint. feature_source_issue
    # also heals a feature.json that core's setup-plan overwrote (issue #78).
    if phase == "after":
        issue = feature_source_issue(root)
        if re.fullmatch("[0-9]+", issue) and not re.search(
            f"(closes|fixes|resolves){_WS}+#{issue}\\b", message, re.IGNORECASE | re.ASCII
        ):
            message = f"{message}\n\nCloses #{issue}"

    excludes = commit_excludes(root)
    artifacts = pending_xcode_artifacts(root)
    for e in excludes:
        git("reset", "-q", "--", e)  # unstage anything already staged
    for a in artifacts:
        git("reset", "-q", "--", f":(literal){a}")
    ok, out = git("add", "--", ".", *[f":(exclude){e}" for e in excludes], *[f":(exclude,literal){a}" for a in artifacts])
    if not ok:
        print(f"[specify] Error: git add failed: {out}", file=sys.stderr)
        return 1
    if git("diff", "--cached", "--quiet")[0]:
        held = [*excludes, *artifacts]
        print(
            f"[specify] Nothing to commit after {event} — all changes are in excluded paths ({', '.join(held) or 'none'})",
            file=sys.stderr,
        )
        return 0
    ok, out = git("commit", "-q", "-m", message)
    if not ok:
        print(f"[specify] Error: git commit failed: {out}", file=sys.stderr)
        return 1
    if excludes:
        print(f"[specify] Held out of the commit: {', '.join(excludes)}", file=sys.stderr)
    if artifacts:
        print(f"[specify] Held out Xcode build/user state (add it to .gitignore): {', '.join(artifacts)}", file=sys.stderr)
    print(f"[OK] Changes committed {phase} {command}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
