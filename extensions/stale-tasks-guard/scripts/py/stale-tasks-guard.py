#!/usr/bin/env python3
"""stale-tasks-guard.py — deterministic helper for the stale-tasks-guard extension.

Compares spec.md/tasks.md staleness for the active feature directory, resolved
with the same priority core Spec Kit uses (.specify/scripts/bash/common.sh
get_feature_paths()): the SPECIFY_FEATURE_DIRECTORY env var first (an explicit
override for the run), then SPECIFY_FEATURE, then the current git branch name.
`.specify/feature.json` is not consulted: the only key of ours in it is
`source_issue`, and its "feature_directory" key is written solely for core Spec
Kit's own get_feature_paths(). We never resolve a path from that file — back when
it was tracked, the recorded directory named the *previous* feature in any fresh
worktree (issue #33). A clean (committed, non-dirty) file's git commit time is
used instead of its filesystem mtime, since `git checkout`/clone resets mtimes
for every file to checkout time regardless of true edit history — which would
otherwise silently defeat the comparison in a fresh worktree. A file with
uncommitted local changes uses its filesystem mtime, which reflects the real
edit time.

Exit codes:
  0   Not stale, or the guard does not apply (missing spec.md/tasks.md,
      unresolvable feature directory). Implementation may proceed.
  1   Stale tasks detected: spec.md is newer than tasks.md.

Jev assist: before exiting 1, the spec.md diff since tasks.md's last commit is
handed to the sibling jev.py (`spec-change`). Only a confident `wording`
verdict turns the halt into exit 0 (with an advisory on stderr). Dirty or
uncommitted tasks.md, no git, an empty diff, SPECKIT_JEV=off, or any Jev
failure leaves the halt exactly as it was.

Anything printed to stderr on a 0 exit is advisory (e.g. "guard skipped —
feature directory unresolvable") and must not be read as staleness.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import json
import os
import posixpath
import subprocess
import sys

# String.prototype.trim's set: no \x1c-\x1f or \x85 (str.strip() takes those),
# but U+FEFF.
JS_WS = "\t\n\v\f\r \u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B)) + "\u2028\u2029\u202f\u205f\u3000\ufeff"


def js_trim(s: str) -> str:
    return s.strip(JS_WS)


def node_join(*parts: str) -> str:
    """Node's posix path.join: concatenate, then normalise `.`/`..` lexically
    (`/a/../b` is `/b` even when /a is missing or a symlink), keep a trailing slash."""
    joined = "/".join(p for p in parts if p)
    if not joined:
        return "."
    n = posixpath.normpath(joined)
    if n.startswith("//"):
        n = "/" + n.lstrip("/")
    if joined.endswith("/") and not n.endswith("/"):
        n += "/"
    return n


def _out(b: bytes) -> str:
    # Bun's Buffer.toString(): UTF-8 with U+FFFD for bad bytes, and no newline
    # translation (text mode would turn a CRLF spec.md diff into LF).
    return b.decode("utf-8", errors="replace")


def _git(args: list[str], cwd: str) -> str | None:
    try:
        result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return js_trim(_out(result.stdout))


def effective_mtime(path: str) -> float:
    """Uncommitted changes: filesystem mtime (accurate). Clean/committed file:
    the file's last commit time (immune to checkout resetting mtime). Not a
    git repo, or file untracked: filesystem mtime."""
    dirty = _git(["status", "--porcelain", "--", path], ".")
    if not dirty:
        commit_epoch = _git(["log", "-1", "--format=%ct", "--", path], ".")
        if commit_epoch:
            return float(commit_epoch)
    return os.path.getmtime(path)


def spec_diff_since_tasks(spec_path: str, tasks_path: str) -> str | None:
    """spec.md's diff since the commit that last wrote tasks.md, uncommitted
    edits included. None when no trustworthy diff exists: no git, tasks.md dirty
    or never committed, spec.md untracked, or the diff is empty."""
    if _git(["status", "--porcelain", "--", tasks_path], ".") != "":
        return None
    if _git(["ls-files", "--error-unmatch", "--", spec_path], ".") is None:
        return None
    commit = _git(["log", "-1", "--format=%H", "--", tasks_path], ".")
    if not commit:
        return None
    try:
        r = subprocess.run(["git", "diff", commit, "--", spec_path], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    diff = _out(r.stdout)
    return diff if js_trim(diff) else None


def ask_jev(diff: str) -> dict:
    """Any failure (spawn error, timeout, unparseable output) is code -1, which
    the caller treats exactly like "no Jev"."""
    none = {"code": -1, "decision": None, "source": None, "record": None}
    try:
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jev.py")
        if not os.path.isfile(script):
            return none
        r = subprocess.run(
            [sys.executable, script, "spec-change", "--diff", "-"],
            input=diff.encode("utf-8"), capture_output=True, timeout=30,
        )
        line = js_trim(_out(r.stdout)).split("\n")[-1]
        out = json.loads(line)
        if not isinstance(out, dict):
            out = {}
        def s(k: str) -> str | None:
            v = out.get(k)
            return v if isinstance(v, str) else None
        return {"code": r.returncode, "decision": s("decision"), "source": s("source"), "record": s("record")}
    except Exception:
        return none


def resolve_feature_dir() -> str | None:
    """The branch is the authoritative source, matching spec_kit_resolve_feature
    in the git extension's git_common.py; `.specify/feature.json` is deliberately
    NOT consulted (issue #33)."""
    env_dir = os.environ.get("SPECIFY_FEATURE_DIRECTORY")
    if env_dir:
        return env_dir if env_dir.startswith("/") else node_join(os.getcwd(), env_dir)

    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], ".") or ""
    slug = os.environ.get("SPECIFY_FEATURE") or branch.rpartition("/")[2]

    if slug and slug != "HEAD":
        # Node path.join: concatenate, then normalise (an absolute slug stays under specs/).
        candidate = node_join("specs", slug)
        if os.path.isdir(candidate):
            return candidate

    print(
        f"stale-tasks-guard: could not resolve a feature directory for "
        f"{slug or '<unknown branch>'}; skipping guard",
        file=sys.stderr,
    )
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    feature_dir = resolve_feature_dir()
    if feature_dir is None:
        return 0

    spec_path = node_join(feature_dir, "spec.md")
    tasks_path = node_join(feature_dir, "tasks.md")
    if not os.path.isfile(spec_path) or not os.path.isfile(tasks_path):
        return 0

    spec_time = effective_mtime(spec_path)
    tasks_time = effective_mtime(tasks_path)

    if spec_time > tasks_time:
        delta_minutes = int((spec_time - tasks_time) / 60)
        diff = spec_diff_since_tasks(spec_path, tasks_path)
        jev = None if diff is None else ask_jev(diff)
        if jev is not None and jev["code"] == 0 and jev["decision"] == "wording":
            print(
                "stale-tasks-guard: spec.md changed after tasks.md, but only in wording — "
                f"proceeding ({jev['record'] if jev['record'] is not None else 'jev spec-change'})",
                file=sys.stderr,
            )
            return 0
        print("STALE TASKS DETECTED")
        print(f"   spec.md was modified {delta_minutes}m after tasks.md was last generated.")
        print("   Run /speckit-tasks to reconcile, then re-run /speckit-implement.")
        print("   To bypass: /speckit-implement --force")
        if jev is not None and jev["source"] == "jev" and jev["record"]:
            print(f"   {jev['record']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
