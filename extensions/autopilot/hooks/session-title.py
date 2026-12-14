#!/usr/bin/env python3
"""Claude Code SessionStart hook: title the session "#N: <issue title>" (from
.specify/feature.json source_issue + gh), else the git branch. Registered in
the consumer's .claude/settings.json (see README). Only startup/resume, since
Claude ignores sessionTitle after /clear and compaction. Never errors: a
broken hook must not block a session from starting."""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(0)
import json
import os
import shutil
import subprocess
import sys


def sh(argv, cwd=None, timeout=None):
    try:
        r = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return r.stdout.rstrip("\n") if r.returncode == 0 else ""
    except Exception:
        return ""


def branch_of(args):
    b = sh(["git", *args, "rev-parse", "--abbrev-ref", "HEAD"])
    return "" if b == "HEAD" else b


def _js_number(v):
    """JSON.stringify of a number: 42.0 is 42."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def main():
    # bun writes UTF-8 whatever the locale; a hook must never crash on a title.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        # Bun.stdin.text() drops a leading BOM, as TextDecoder does.
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace").removeprefix("﻿"))
    except Exception:
        sys.exit(0)
    if data is None:
        data = {}
    source = data.get("source") if isinstance(data, dict) else None
    if source not in ("startup", "resume"):
        sys.exit(0)

    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else ""
    if cwd:
        try:
            os.chdir(cwd)
        except OSError:
            pass  # stay put

    # The repo root, so .specify/ is found from a subdir of the worktree.
    root = sh(["git", "rev-parse", "--show-toplevel"]) or cwd
    feature_json = f"{root}/.specify/feature.json"

    # The live branch is authoritative; feature.json contributes only the issue
    # number (its old branch_name named the previous feature — issue #33).
    branch = branch_of(["-C", root])

    issue = ""
    try:
        with open(feature_json, encoding="utf-8", errors="replace") as f:
            doc = json.load(f)
        v = doc.get("source_issue") if isinstance(doc, dict) else None
        if v is not None and v is not False:
            issue = v if isinstance(v, str) else json.dumps(_js_number(v), separators=(",", ":"), ensure_ascii=False)
    except Exception:
        pass  # no feature.json

    title = ""
    if issue and shutil.which("gh"):
        # Time-boxed so a slow or unauthed gh never stalls session start.
        ititle = sh(["gh", "issue", "view", issue, "--json", "title", "-q", ".title"], cwd=root or None, timeout=5)
        title = f"#{issue}: {ititle}" if ititle else f"#{issue}{f': {branch}' if branch else ''}"
    elif branch:
        title = branch
    if not title:
        title = branch_of([])

    # Nothing worth setting (main checkout, no feature): stay silent.
    if not title:
        sys.exit(0)

    out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "sessionTitle": title}}
    sys.stdout.write(json.dumps(out, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
