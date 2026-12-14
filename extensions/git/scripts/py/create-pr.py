#!/usr/bin/env python3
# git extension: create-pr.py
# Open a GitHub PR for the current feature branch. With a source_issue in
# .specify/feature.json the title is prefixed `#N: `, the body carries
# `Closes #N`, and the issue's labels (minus autopilot:*) are copied onto the
# PR unless `pr_copy_labels: false`.
#
# Usage: create-pr.py [base_branch] [--draft] [--title <t>] [--body-file <path>]
#   base_branch defaults to "main". --draft opens it as a draft directly
#   (gh pr create --draft), never create-then-convert (issue #28).
#   --title replaces the spec H1 (the `#N: ` prefix still applies); --body-file
#   replaces the generated description, and `Closes #N` plus the session footer
#   are still appended. Both also update a PR that already exists (issue #124).
# Status lines go to stderr; stdout stays empty.
from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
from typing import NamedTuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ inside a consumer's committed .specify/
sys.path.insert(0, SCRIPT_DIR)
from git_common import _WS, _WS_CHARS, commit_excludes, node_dirname, resolve_base_ref, resolve_feature, source_issue_sidecar  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

USAGE = "[specify] Usage: create-pr.py [base_branch] [--draft] [--title <t>] [--body-file <path>]"
_TRAIL_WS = re.compile(f"{_WS}+\\Z")


def err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _dec(b: bytes | None) -> str:
    return (b or b"").decode("utf-8", errors="replace")


def _strip_nl(s: str) -> str:
    return re.sub(r"\n+\Z", "", s)


def _read_text(p: str) -> str | None:
    try:
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return None


base_branch = ""
draft = False
title_arg = ""
body_arg: str | None = None
argv = sys.argv[1:]
i = 0
while i < len(argv):
    a = argv[i]
    if a == "--draft":
        draft = True
    elif a in ("--title", "--body-file"):
        i += 1
        v = argv[i] if i < len(argv) else None
        if not v or v.startswith("--"):
            err(f"[specify] Error: {a} needs a value")
            err(USAGE)
            sys.exit(1)
        if a == "--title":
            title_arg = v
        else:
            # Read here: before the chdir below, and before anything is pushed or created.
            text = _read_text(v)
            if text is None:
                err(f"[specify] Error: cannot read --body-file: {v}")
                sys.exit(1)
            body_arg = _TRAIL_WS.sub("", text, count=1)
            if not body_arg:
                err(f"[specify] Error: --body-file is empty: {v}")
                sys.exit(1)
    elif a.startswith("-"):
        err(f"[specify] Error: unknown option: {a}")
        err(USAGE)
        sys.exit(1)
    else:
        if base_branch:
            err(f"[specify] Error: unexpected argument: {a}")
            sys.exit(1)
        base_branch = a
    i += 1
base_branch = base_branch or "main"


def find_project_root(d: str) -> str | None:
    while d != "/":
        if os.path.isdir(f"{d}/.specify") or os.path.isdir(f"{d}/.git"):
            return d
        d = node_dirname(d)
    return None


class Run(NamedTuple):
    ok: bool
    out: str
    both: str


def run(cmd: list[str]) -> Run:
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        return Run(False, "", "")
    out = _dec(r.stdout)
    return Run(r.returncode == 0, _strip_nl(out), _strip_nl(out + _dec(r.stderr)))


def git(*args: str) -> Run:
    return run(["git", *args])


def gh(*args: str) -> Run:
    return run(["gh", *args])


def _exit_code(rc: int) -> int:
    return rc if rc >= 0 else 1


def must(cmd: list[str], stdout: str = "inherit") -> str:
    """A step bash ran under `set -e`: output shown (stdout optionally hidden), failure aborts."""
    target = {"inherit": None, "ignore": subprocess.DEVNULL, "pipe": subprocess.PIPE}[stdout]
    sys.stdout.flush()
    sys.stderr.flush()
    r = subprocess.run(cmd, stdout=target)
    if r.returncode != 0:
        sys.exit(_exit_code(r.returncode))
    return _strip_nl(_dec(r.stdout)) if stdout == "pipe" else ""


if not shutil.which("git"):
    err("[specify] Error: git not found")
    sys.exit(1)
if not shutil.which("gh"):
    err("[specify] Error: gh CLI not found; install https://cli.github.com/")
    sys.exit(1)
# The caller's checkout, not the script's: run from a feature worktree through
# the main checkout's path, the script location is `main` (issue #124).
top = git("rev-parse", "--show-toplevel")
if not top.ok or not top.out:
    err("[specify] Error: not inside a git repository; cd into the checkout whose PR you mean")
    sys.exit(1)
root = top.out
# The mirror call is ambiguous and this script force-pushes: a script inside one
# linked worktree, run from a different checkout, could mean either.
script_root = find_project_root(SCRIPT_DIR)
if script_root and os.path.realpath(script_root) != os.path.realpath(root):
    dirs = git("-C", script_root, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir").out.split("\n")
    if len(dirs) == 2 and dirs[0] != dirs[1]:
        err(f"[specify] Error: this script belongs to the linked worktree {script_root}")
        err(f"[specify]   but was run from {root}. Refusing to guess; cd into the checkout you mean")
        err("[specify]   and run that checkout's own copy of the script.")
        sys.exit(1)
os.chdir(root)

current_branch = must(["git", "rev-parse", "--abbrev-ref", "HEAD"], "pipe")
err(f"[specify] Opening a PR from {root} (branch {current_branch})")
if current_branch == base_branch:
    err(f"[specify] Error: refuse to open a PR from {base_branch} into itself")
    sys.exit(1)

# Directory derived from the branch; only source_issue is read from feature.json.
feature = resolve_feature(root)
feature_dir = feature.directory if feature else ""
source_issue = feature.source_issue if feature else ""
has_issue = re.fullmatch(r"[0-9]+", source_issue) is not None

# Linked at creation but source_issue unrecoverable now: refuse a PR that closes nothing (issue #78).
if not has_issue:
    sidecar = source_issue_sidecar(root)
    size = 0
    if sidecar is not None:
        try:
            size = os.stat(sidecar).st_size
        except OSError:
            size = 0
    saved = _strip_nl(_read_text(sidecar) or "") if sidecar is not None and size > 0 else ""
    if saved:
        err(f"[specify] Error: this worktree was linked to issue #{saved} at creation,")
        err("[specify]   but .specify/feature.json no longer carries source_issue and it could not")
        err("[specify]   be recovered. Refusing to open a PR that closes nothing.")
        sys.exit(1)

title = title_arg
if not title and feature_dir:
    spec = _read_text(f"{root}/{feature_dir}/spec.md")
    if spec is not None:
        h1 = next((ln for ln in spec.split("\n") if re.match(f"#{_WS}*Feature Specification:", ln)), None)
        if h1:
            title = re.sub(f"^#{_WS}*Feature Specification:{_WS}*", "", h1, count=1)
title = title or current_branch
# Prefix, not a trailing `(#N)`: GitHub appends `(#<pr>)` on squash. Never double-prefix.
if has_issue and not re.match(f"#{source_issue}(?:[^0-9]|\\Z)", title):
    title = f"#{source_issue}: {title}"

if body_arg is not None:
    body = body_arg
elif feature_dir:
    body = f"Spec: `{feature_dir}/spec.md`\n\nSee plan, tasks, and quickstart under `{feature_dir}/`."
else:
    body = f"See branch `{current_branch}`."


def closes_issue(text: str) -> bool:
    """A supplied body keeps the linkage (issue #78) unless text GitHub would act on
    already closes this issue: not a fenced block, an HTML comment or inline code."""
    fenced = False
    kept = []
    for ln in text.split("\n"):
        fence = re.match(f"{_WS}*(?:```|~~~)", ln) is not None
        if fence:
            fenced = not fenced
        if not fence and not fenced:
            kept.append(ln)
    prose = "\n".join(kept)
    prose = re.sub(r"<!--[\s\S]*?(?:-->|\Z)", "", prose)
    prose = re.sub(r"`[^`\n]*`", "", prose)
    pattern = f"\\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?{_WS}+#{source_issue}\\b"
    return re.search(pattern, prose, re.IGNORECASE | re.ASCII) is not None


if has_issue and not closes_issue(body):
    body += f"\n\nCloses #{source_issue}"

config_text = _read_text(f"{root}/.specify/extensions/git/git-config.yml")


def config_scalar(key: str) -> str:
    """One scalar from git-config.yml, whitespace-stripped and lowercased; "" when absent."""
    if config_text is None:
        return ""
    line = next((ln for ln in config_text.split("\n") if re.match(f"{_WS}*{key}:", ln)), None)
    if line is None:
        return ""
    v = re.sub(f"^{_WS}*{key}:{_WS}*", "", line, count=1)
    return re.sub(f"[{_WS_CHARS}]", "", v).lower()


squash = config_scalar("squash_before_pr") == "true"
copy_labels = config_scalar("pr_copy_labels") != "false"


def sync_pr_labels(pr: str) -> None:
    """Labels go on after the PR exists: `gh pr create --label` rejects the whole
    create over one unknown label. autopilot:* is picker run-state, not a description."""
    if not copy_labels or not has_issue:
        return
    labels = [
        ln
        for ln in gh("issue", "view", source_issue, "--json", "labels", "-q", ".labels[].name").out.split("\n")
        if ln and not ln.startswith("autopilot:")
    ]
    if not labels:
        return
    args: list[str] = []
    for ln in labels:
        args += ["--add-label", ln]
    r = gh("pr", "edit", pr, *args)
    if r.ok:
        err(f"[specify] Copied {len(labels)} label(s) from #{source_issue} to the PR")
    else:
        err(f"[specify] Warning: could not copy labels from #{source_issue}: {r.both}")


# Provenance footer, read from the environment (never agent-supplied); off with pr_session_footer: false.
session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
if config_scalar("pr_session_footer") != "false" and session_id:
    who = git("config", "user.name").out
    email = git("config", "user.email").out
    if email:
        who = f"{who + ' ' if who else ''}<{email}>"
    body += f"\n\n---\n\n<!-- speckit:agent-session -->\n**Agent session** — resume this work locally:\n\n```\nclaude --resume {session_id}\n```\n"
    if who:
        body += f"\n- Author: {who}"
    bridge = os.environ.get("CLAUDE_CODE_BRIDGE_SESSION_ID", "")
    if bridge:
        body += f"\n- Web: https://claude.ai/code/{bridge}"

# origin/<base> freshly fetched, the local branch only without a remote copy:
# a local base behind origin puts the base's own commits into the squash (issue #124).
base_ref, fetch_failed = resolve_base_ref(root, base_branch, True)
if fetch_failed:
    err(f"[specify] Warning: could not fetch {base_branch} from origin; {base_ref if base_ref is not None else base_branch} may be stale")


# Where this branch's own work starts: of the fork points from origin's base and
# the local one, the later. origin's wins when the local base is behind; the
# local one wins when it carries commits origin lacks (unpushed, or origin is a
# stale fork), which are the base's work and not this feature's.
def fork_from(ref: str) -> str:
    r = git("merge-base", "HEAD", ref)
    return r.out if r.ok else ""


def is_ancestor(a: str, b: str) -> bool:
    return git("merge-base", "--is-ancestor", a, b).ok


merge_base = fork_from(base_ref) if base_ref else ""
local_ref = "refs/heads/" + re.sub(r"^origin/", "", base_branch)
local_fork = fork_from(local_ref) if git("rev-parse", "--verify", "--quiet", local_ref).ok else ""
if not merge_base or (local_fork and is_ancestor(merge_base, local_fork)):
    merge_base = local_fork or merge_base
elif local_fork and not is_ancestor(local_fork, merge_base):
    err(f"[specify] Warning: local {base_branch} has diverged from {base_ref}; using {base_ref} as the base")

# (a) Working tree: the shared handler (issues #55, #62).
sys.stdout.flush()
sys.stderr.flush()
subprocess.run([sys.executable, f"{SCRIPT_DIR}/scrub-commit-exclude.py", "--repo", root])

# (b) History: an excluded path committed on the branch is reset to the fork
# point (not the base's tip: the PR diff is three-dot, so a rebuild the base took
# since would itself show up), removed from the index first so branch-ADDED files go too.
reset_any = False
for ex in commit_excludes(root):
    if merge_base and not git("diff", "--quiet", merge_base, "HEAD", "--", ex).ok:
        err(f"[specify] Excluded artifact diverges from {base_branch}; resetting: {ex}")
        git("rm", "-rq", "--cached", "--ignore-unmatch", "--", ex)
        git("checkout", merge_base, "--", ex)
        reset_any = True
if reset_any and not git("diff", "--cached", "--quiet").ok:
    if not git("commit", "-q", "-m", f"chore: reset excluded generated artifacts to {base_branch}").ok:
        err("[specify] Warning: could not commit the artifact reset")

if squash:
    if not merge_base:
        err(f"[specify] Error: cannot compute merge-base with {base_branch}; aborting squash")
        sys.exit(1)
    try:
        count = int(git("rev-list", "--count", f"{merge_base}..HEAD").out)
    except ValueError:
        count = 0
    if count > 1:
        if not git("diff-index", "--quiet", "HEAD").ok or not git("diff", "--cached", "--quiet").ok:
            err("[specify] Error: working tree has uncommitted changes; commit or stash before squashing")
            sys.exit(1)
        err(f"[specify] Squashing {count} commits into one...")
        squash_body = git("log", "--reverse", "--format=- %s", f"{merge_base}..HEAD").out
        if has_issue:
            squash_body += f"\n\nCloses #{source_issue}"
        must(["git", "reset", "--soft", merge_base])
        must(["git", "commit", "-q", "-m", title, "-m", squash_body])
    elif count == 0:
        err(f"[specify] Warning: no commits between {base_branch} and HEAD; nothing to squash")

# Push (force-with-lease only when we squashed an already-pushed branch).
if not git("ls-remote", "--exit-code", "--heads", "origin", current_branch).ok:
    err(f"[specify] Pushing {current_branch} to origin...")
    must(["git", "push", "-u", "origin", current_branch], "ignore")
elif squash:
    err(f"[specify] Force-pushing squashed {current_branch} to origin...")
    must(["git", "push", "--force-with-lease", "origin", current_branch], "ignore")

if gh("pr", "view", current_branch).ok:
    url = gh("pr", "view", current_branch, "--json", "url", "-q", ".url").out
    if draft and gh("pr", "view", current_branch, "--json", "isDraft", "-q", ".isDraft").out == "false":
        err(f"[specify] Warning: existing PR is not a draft; convert it with `gh pr ready {url} --undo`")
    # Only what was asked for: a generated title/body never overwrites an existing PR's.
    if title_arg or body_arg is not None:
        edit = ["gh", "pr", "edit", current_branch]
        if title_arg:
            edit += ["--title", title]
        if body_arg is not None:
            edit += ["--body", body]
        r = run(edit)
        if not r.ok:
            err(f"[specify] Error: could not update the existing PR {url}: {r.both}")
            sys.exit(1)
        parts = [p for p in ("title" if title_arg else "", "body" if body_arg is not None else "") if p]
        err(f"[specify] Updated the existing PR's {' and '.join(parts)}")
    sync_pr_labels(current_branch)
    err(f"[OK] PR already exists: {url}")
    sys.exit(0)

args = ["gh", "pr", "create", "--base", base_branch, "--head", current_branch, "--title", title, "--body", body]
if draft:
    args.append("--draft")
url = must(args, "pipe")
sync_pr_labels(current_branch)
err(f"[OK] Draft PR created: {url}" if draft else f"[OK] PR created: {url}")
