#!/usr/bin/env python3
# git extension: clean.py
# Clean up a feature: discard uncommitted work, close its issue, remove its
# worktree and delete its branch. Gated by verify-landed.py, which must prove
# the work is on the base; the gate fails closed (issue #49).
#
# Usage: clean.py [--force|-f] [--base <ref>] [--worktree <path>] [--spec <path>] [--issue <number>] [target]
#        clean.py --all [--dry-run] [--base <ref>]   sweep every worktree worktree-audit.py calls `landed` (issue #100)
from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
from typing import NamedTuple, NoReturn

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ inside a consumer's committed .specify/
sys.path.insert(0, SCRIPT_DIR)
from git_common import _WS, js_parse, node_basename, node_dirname, resolve_feature  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

HELP = """Usage: clean.py [--force|-f] [--base <ref>] [--worktree <path>] [--spec <path>] [--issue <number>] [target]
       clean.py --all [--dry-run] [--base <ref>]

Targets may be a worktree path, a spec directory, or an issue number.

Refuses to clean unless verify-landed.py proves the branch's work is on the
base (default main) — a squash merge leaves no ancestry, so content is what is
checked. A detached HEAD is verified by its commit sha; if the check cannot run
at all (no resolvable HEAD, or no verify-landed.py) it refuses too.
--force overrides, discarding whatever the branch still holds.

--all sweeps the repo: it runs worktree-audit.py and cleans only the worktrees
whose verdict is 'landed', each through this same single-target path, and lists
every worktree it declined and why. --dry-run lists without cleaning. --force
is refused with --all: a sweep never deletes work that is not proven landed.
--no-fetch skips verify-landed.py's fetch of the base (the sweep passes it: the
audit has just fetched)."""


def fail(msg: str) -> NoReturn:
    print(f"[clean] {msg}", file=sys.stderr)
    sys.exit(1)


def _dec(b: bytes | None) -> str:
    return (b or b"").decode("utf-8", errors="replace")


def _strip_nl(s: str) -> str:
    return re.sub(r"\n+\Z", "", s)


def _exit_code(rc: int) -> int:
    return rc if rc >= 0 else 1


def _flush() -> None:
    sys.stdout.flush()
    sys.stderr.flush()


force = False
base_branch = ""
target_worktree = ""
target_spec = ""
target_issue = ""
all_ = False
dry_run = False
no_fetch = False
# Read before the chdir below, and only --all needs it: --all must never sweep the
# checkout it was started from. "" = unreadable (the shell's cwd was just deleted).
invoked_from = ""
positional: list[str] = []

argv = sys.argv[1:]
i = 0
while i < len(argv):
    a = argv[i]

    def nxt(what: str) -> str:
        global i
        if i + 1 >= len(argv):
            fail(f"{a} requires {what}")
        i += 1
        return argv[i]

    if a in ("--force", "-f"):
        force = True
    elif a == "--base":
        base_branch = nxt("a ref")
    elif a == "--worktree":
        target_worktree = nxt("a path")
    elif a == "--spec":
        target_spec = nxt("a path")
    elif a == "--issue":
        target_issue = nxt("a number")
    elif a == "--all":
        all_ = True
    elif a == "--dry-run":
        dry_run = True
    elif a == "--no-fetch":
        no_fetch = True
    elif a in ("--help", "-h"):
        print(HELP)
        sys.exit(0)
    else:
        positional.append(a)
    i += 1

if len(positional) > 1:
    fail("only one positional target may be given")
pos = positional[0] if positional else ""
if not target_worktree and not target_spec and not target_issue and pos:
    if re.fullmatch(r"#?[0-9]+", pos):
        target_issue = re.sub(r"^#", "", pos)
    elif pos.startswith("specs/") or "/specs/" in pos:
        target_spec = pos
    else:
        target_worktree = pos
if len([x for x in (target_worktree, target_spec, target_issue) if x]) > 1:
    fail("pick exactly one of --worktree, --spec, or --issue")


def find_project_root(d: str) -> str | None:
    while d != "/":
        if os.path.isdir(f"{d}/.specify") or os.path.isdir(f"{d}/.git"):
            return d
        d = node_dirname(d)
    return None


if all_:
    try:
        invoked_from = os.getcwd()
    except OSError:
        pass
_anchor = find_project_root(SCRIPT_DIR)
if _anchor is None:
    _anchor = os.getcwd()
os.chdir(_anchor)


class Git(NamedTuple):
    ok: bool
    out: str


def git(*args: str) -> Git:
    try:
        r = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return Git(False, "")
    return Git(r.returncode == 0, _strip_nl(_dec(r.stdout)))


def must(*args: str) -> None:
    """A step bash ran under `set -e`: output shown, failure aborts."""
    _flush()
    r = subprocess.run(["git", *args])
    if r.returncode != 0:
        sys.exit(_exit_code(r.returncode))


def prefixed(text: str, prefix: str) -> str:
    return "\n".join(prefix + ln for ln in _strip_nl(text).split("\n"))


if not shutil.which("git"):
    fail("git not found")
if not git("rev-parse", "--is-inside-work-tree").ok:
    fail("not a git repository")

# Repo-wide sweep (issue #100). The audit decides; each landed worktree is then
# cleaned by this script's own single-target path, which re-runs the landed gate
# and the dirty check at deletion time. Never with --force.
if all_ or dry_run:
    if not all_:
        fail("--dry-run only applies to --all")
    if force:
        fail("--force is not allowed with --all: a sweep only cleans worktrees proven landed; clean a specific one with --force --worktree <path>")
    if target_worktree or target_spec or target_issue:
        fail("--all takes no target")
    if not invoked_from:
        fail("--all: the current directory is unreadable, so the worktree this runs from cannot be excluded; cd into the repo and retry")
    base_args = ["--base", base_branch] if base_branch else []
    _flush()
    audit = subprocess.run(
        [sys.executable, f"{SCRIPT_DIR}/worktree-audit.py", "--repo", os.getcwd(), *base_args],
        cwd=invoked_from,
        stdout=subprocess.PIPE,
    )
    if audit.returncode != 0:
        fail("--all: worktree-audit.py could not run; nothing was cleaned")
    # Parse every record before the first deletion: one unreadable line aborts the sweep.
    records = []
    for line in [ln for ln in _dec(audit.stdout).split("\n") if ln]:
        try:
            r = js_parse(line)
        except (ValueError, RecursionError):
            r = None
        o = r if isinstance(r, dict) else {}
        path, verdict = o.get("path"), o.get("verdict")
        if not isinstance(path, str) or not path or not isinstance(verdict, str):
            fail(f"--all: unreadable audit record; nothing was cleaned: {line}")
        branch, reason = o.get("branch"), o.get("reason")
        records.append(
            {
                "path": path,
                "verdict": verdict,
                "branch": branch if isinstance(branch, str) else "?",
                "reason": reason if isinstance(reason, str) else "",
            }
        )
    cleaned = 0
    failed = 0
    for r in [x for x in records if x["verdict"] == "landed"]:
        if dry_run:
            print(f"[clean] would clean {r['path']} [{r['branch']}]: {r['reason']}")
            continue
        print(f"[clean] --all: cleaning {r['path']} [{r['branch']}]: {r['reason']}")
        # --no-fetch: the audit fetched seconds ago, and a second fetch would stamp a refused worktree as in use.
        _flush()
        one = subprocess.run([sys.executable, f"{SCRIPT_DIR}/clean.py", "--worktree", r["path"], "--no-fetch", *base_args])
        if one.returncode == 0:
            cleaned += 1
        else:
            failed += 1
            print(f"[clean] --all: {r['path']} was NOT cleaned (see above)", file=sys.stderr)
    declined = [x for x in records if x["verdict"] != "landed"]
    for r in declined:
        print(f"[clean] declined {r['path']} [{r['branch']}]: {r['verdict']} — {r['reason']}")
    landed_count = len(records) - len(declined)
    print(
        f"[clean] --all --dry-run: {landed_count} would be cleaned, {len(declined)} declined; nothing was changed"
        if dry_run
        else f"[clean] --all: cleaned {cleaned}, failed {failed}, declined {len(declined)}"
    )
    sys.exit(1 if failed else 0)

if target_worktree:
    worktree_root = target_worktree
elif target_spec and os.path.isdir(target_spec) and node_basename(node_dirname(target_spec)) == "specs":
    worktree_root = node_dirname(node_dirname(target_spec))
else:
    worktree_root = git("rev-parse", "--show-toplevel").out
if not os.path.isdir(worktree_root):
    fail(f"cannot enter {worktree_root}: no such directory")
worktree_root = os.path.abspath(worktree_root)

feature_json = f"{worktree_root}/.specify/feature.json"
branch_name = git("-C", worktree_root, "branch", "--show-current").out

# Worktree and spec dir come from git, never a file (issue #33); only source_issue is read from feature.json.
feature_directory = ""
source_issue = ""
feature = resolve_feature(worktree_root)
if feature:
    feature_directory = feature.directory
    source_issue = feature.source_issue
else:
    slug = re.sub(r"^.*/", "", branch_name)
    if slug and os.path.isdir(f"{worktree_root}/specs/{slug}"):
        feature_directory = f"specs/{slug}"
    try:
        with open(feature_json, encoding="utf-8", errors="replace", newline="") as f:
            m = re.search(f'"source_issue"{_WS}*:{_WS}*([0-9]+)', f.read())
        source_issue = m.group(1) if m else ""
    except OSError:
        pass

if target_issue:
    if not source_issue:
        fail(f"no source_issue recorded in {feature_json}; cannot match issue #{target_issue}")
    if source_issue != target_issue:
        fail(f"recorded source_issue #{source_issue} does not match requested issue #{target_issue}")
if not feature_directory and not target_spec and not target_worktree and not target_issue:
    fail(
        f"cannot derive a feature from branch '{branch_name or '?'}' in {worktree_root} (no matching specs/ directory); pass --worktree, --spec, or --issue to identify the feature"
    )

# Nothing below is reversible, so the landed question is answered once, by
# verify-landed.py. Fail closed: a detached HEAD is verified by sha, and an
# unrunnable check refuses rather than skips.
base_name = base_branch or "main"
verify_target = branch_name
verify_what = f"branch '{branch_name}'"
if not verify_target:
    verify_target = git("-C", worktree_root, "rev-parse", "--verify", "--quiet", "HEAD").out
    verify_what = f"detached HEAD {verify_target[:8]}"
verifier = f"{SCRIPT_DIR}/verify-landed.py"
blocked = ""
if not verify_target:
    blocked = f"no branch and no resolvable HEAD in {worktree_root}"
elif not os.path.exists(verifier):
    blocked = f"verify-landed.py is missing at {verifier}"

if blocked:
    if not force:
        fail(f"refusing to clean {worktree_root}: {blocked} — the landed check cannot run, so nothing proves this work is on {base_name} (use --force to override)")
    print(f"[clean] --force: {blocked}; cleaning without the landed check", file=sys.stderr)
else:
    vargs = [verify_target, "--repo", worktree_root, *(["--base", base_branch] if base_branch else []), *(["--no-fetch"] if no_fetch else [])]
    r = subprocess.run([sys.executable, verifier, *vargs], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = prefixed(_dec(r.stdout) + _dec(r.stderr), "[clean] ")
    if r.returncode == 0:
        print(out)
    else:
        print(out, file=sys.stderr)
        if not force:
            fail(f"refusing to clean {verify_what}: its work is not provably on {base_name} (use --force to override)")
        print(f"[clean] --force: cleaning {verify_what} anyway; the work above is being discarded", file=sys.stderr)

# Scrub commit_exclude churn first, so a background rebuild does not block the clean (issues #62, #55).
_flush()
subprocess.run([sys.executable, f"{SCRIPT_DIR}/scrub-commit-exclude.py", "--repo", worktree_root])

status = subprocess.run(["git", "-C", worktree_root, "status", "--porcelain", "--untracked-files=all"], stdout=subprocess.PIPE)
if status.returncode != 0:
    sys.exit(_exit_code(status.returncode))
status_files = _strip_nl(_dec(status.stdout))
if status_files:
    if not force:
        print(f"[clean] refusing to discard uncommitted changes in {worktree_root} (use --force to override):", file=sys.stderr)
        print(prefixed(status_files, "[clean]   "), file=sys.stderr)
        sys.exit(1)
    print(f"[clean] --force: discarding uncommitted changes in {worktree_root}", file=sys.stderr)
    must("-C", worktree_root, "reset", "--hard")
    must("-C", worktree_root, "clean", "-fd")

if source_issue:
    if not shutil.which("gh"):
        print(f"[clean] gh CLI not found; skipping issue close (#{source_issue})", file=sys.stderr)
    elif subprocess.run(["gh", "issue", "view", source_issue], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        _flush()
        close = subprocess.run(["gh", "issue", "close", source_issue, "-c", f"Feature cleaned up from {feature_directory or worktree_root}."])
        if close.returncode != 0:
            print(f"[clean] warning: failed to close issue #{source_issue}", file=sys.stderr)
        print(f"[clean] closed issue #{source_issue}")
    else:
        print(f"[clean] issue #{source_issue} not visible to gh; skipping close", file=sys.stderr)

primary_line = next((ln for ln in git("worktree", "list", "--porcelain").out.split("\n") if ln.startswith("worktree ")), None)
primary = (primary_line[len("worktree ") :] if primary_line else "") or worktree_root

if worktree_root != primary and os.path.isdir(worktree_root):
    print(f"[clean] removing worktree {worktree_root}")
    must("-C", primary, "worktree", "remove", "--force", worktree_root)
elif worktree_root == primary:
    print("[clean] target is the primary checkout; worktree removal skipped")

if branch_name and git("-C", primary, "show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}").ok:
    _flush()
    delete = subprocess.run(["git", "-C", primary, "branch", "-D", branch_name])
    if delete.returncode == 0:
        print(f"[clean] deleted branch {branch_name}")
    else:
        print(f"[clean] warning: branch {branch_name} could not be deleted", file=sys.stderr)

print(f"[clean] cleaned feature {feature_directory}" if feature_directory else f"[clean] cleaned worktree {worktree_root}")
