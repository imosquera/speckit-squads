#!/usr/bin/env python3
"""Detect changed files for code review — the single source of review scope for
/speckit-review-run. Modes: A feature branch (merge-base + uncommitted),
B working directory, C pull request (--pr <N>, via gh).

Usage: detect-changed-files.py [--json] [--pr <N>]
Exit: 0 changes found, 1 error, 2 no changes. The coordinator branches on these.
JSON carries every key in every mode so the shape is stable; graphify-out/ is
NOT filtered here (the coordinator drops it).

iOS/Xcode noise: tool-generated or binary churn (project.pbxproj, asset
catalogs, xcuserdata, workspace plumbing, snapshot-test reference images) is
moved from changed_files to ignored_files — it is not reviewable source, but it
is still reported so the coordinator can name it. Package.swift, Package.resolved,
Info.plist, *.entitlements, *.xcconfig, storyboards/xibs and string catalogs stay
reviewable: they carry dependencies, ATS/entitlement and build settings, and UI.

Go vendoring: files under a module's vendor/ directory are ignored too, but only
when that same vendor/modules.txt is in the change set: `go mod vendor` always
rewrites it, so its presence marks the batch as regenerated third-party code. A
hand patch to a vendored file with no modules.txt change stays reviewable.
go.mod and go.sum are never ignored: they are the reviewable half of a bump.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
from typing import NoReturn

HELP = """Usage: detect-changed-files.py [--json] [--pr <N>]

Detect changed files for code review.

  Mode A  feature branch: merge-base with the default branch + staged/unstaged/untracked
  Mode B  default branch: staged/unstaged/untracked working-directory changes
  Mode C  --pr <N>: the PR's files (gh pr diff), diff_base = merge-base of
          origin/<base> and the PR head sha. checkout=worktree when a local
          worktree has the head branch checked out, else checkout=none (read the
          head via `git show <head>:<path>`).

Xcode noise (*.pbxproj, *.xcassets/, xcuserdata/, *.xcworkspace/ plumbing,
__Snapshots__/ reference images, .DS_Store) is listed under ignored_files, not
changed_files. Package.swift and Package.resolved are always reviewable.
So is a Go module's vendor/ tree when its vendor/modules.txt changed with it
(`go mod vendor` output); go.mod and go.sum are always reviewable.

OPTIONS:
  --json        Output in JSON format
  --pr <N>      Review pull request N (requires gh)
  --help, -h    Show this help message

EXIT CODES:
  0  Changed files detected successfully
  1  Error (git/gh unavailable, not a git repository, PR or its head unobtainable)
  2  No changes detected
"""

json_mode = False
pr_number = ""


def esc(s: str) -> str:
    """Matches the bash json_escape byte for byte (only \\ " tab LF CR)."""
    return (s.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t")
            .replace("\n", "\\n").replace("\r", "\\r"))


def error_exit(message: str, code: int = 1) -> NoReturn:
    if json_mode:
        print(f'{{"error":"{esc(message)}"}}')
    else:
        print(f"Error: {message}", file=sys.stderr)
    sys.exit(code)


def run(cmd: list[str], raw: bool = False) -> tuple[bool, str, str]:
    """stdout/stderr with trailing newlines stripped, like $(...)."""
    try:
        r = subprocess.run(cmd, capture_output=True)
    except OSError as e:
        return False, "", str(e)
    # Bun's Buffer.toString(): UTF-8 with U+FFFD for bad bytes and no newline
    # translation (text mode would turn a \r inside a -z path into \n).
    stdout = r.stdout.decode("utf-8", errors="replace")
    out = stdout if raw else stdout.rstrip("\n")
    return r.returncode == 0, out, r.stderr.decode("utf-8", errors="replace").rstrip("\n")


def git(*args: str) -> tuple[bool, str, str]:
    return run(["git", *args])


def git_out(*args: str) -> str:
    ok, out, _ = git(*args)
    return out if ok else ""


def git_ok(*args: str) -> bool:
    return git(*args)[0]


def git_z(*args: str) -> list[str]:
    return run(["git", *args], raw=True)[1].split("\0")


def is_xcode_noise(f: str) -> bool:
    """Generated/binary Xcode churn: never reviewable source. Matched per path segment."""
    segs = f.split("/")
    base = segs[-1]
    if base == ".DS_Store" or base.endswith(".pbxproj"):
        return True
    return any(
        d.endswith(".xcassets") or d == "xcuserdata" or d.endswith(".xcworkspace") or d == "__Snapshots__"
        for d in segs[:-1]
    )


changed: list[str] = []
ignored: list[str] = []


def add_unique(files: list[str]) -> None:
    for f in files:
        if not f or f in changed or f in ignored:
            continue
        (ignored if is_xcode_noise(f) else changed).append(f)


def vendor_root(f: str) -> str:
    """'<prefix>vendor/' for a path inside a Go vendor tree, else ''."""
    segs = f.split("/")
    if "vendor" not in segs[:-1]:
        return ""
    return "/".join(segs[: segs.index("vendor") + 1]) + "/"


def move_go_vendor() -> None:
    """Regenerated Go vendor trees: every file under a vendor/ whose modules.txt changed."""
    roots = {vendor_root(f) for f in changed if f.endswith("vendor/modules.txt") and vendor_root(f)}
    roots = {r for r in roots if f"{r}modules.txt" in changed}
    for f in list(changed):
        if vendor_root(f) in roots:
            changed.remove(f)
            ignored.append(f)


def main() -> None:
    global json_mode, pr_number
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    # Arguments as bun sees them: UTF-8 with U+FFFD for undecodable bytes.
    argv = [os.fsencode(a).decode("utf-8", errors="replace") for a in sys.argv[1:]]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            json_mode = True
        elif a == "--pr":
            n = argv[i + 1] if i + 1 < len(argv) else ""
            if not n or n.startswith("--"):
                print("ERROR: --pr requires a pull request number", file=sys.stderr)
                sys.exit(1)
            pr_number = n
            i += 1
        elif a.startswith("--pr="):
            pr_number = a[5:]
        elif a in ("--help", "-h"):
            sys.stdout.write(HELP)
            sys.exit(0)
        else:
            print(f"ERROR: Unknown option '{a}'", file=sys.stderr)
            sys.exit(1)
        i += 1
    if pr_number and not re.fullmatch(r"[0-9]+", pr_number):
        print(f"ERROR: --pr expects a numeric pull request number, got '{pr_number}'", file=sys.stderr)
        sys.exit(1)

    if not shutil.which("git"):
        error_exit("git is not available. The review extension requires git to identify changed files.")
    if not git_ok("rev-parse", "--git-dir"):
        error_exit("Not a git repository. The review extension requires git to identify changed files.")

    current_branch = git_out("branch", "--show-current")
    # Absolute root of THIS worktree, so a reviewer never inherits another checkout's cwd.
    repo_root = git_out("rev-parse", "--show-toplevel")
    # A base, not a range: two-dot `git diff <base>` reaches staged/unstaged work.
    diff_base = ""
    pr_url = pr_title = head_sha = checkout = ""

    default_branch = ""
    symref = git_out("symbolic-ref", "refs/remotes/origin/HEAD")
    if symref:
        default_branch = re.sub(r"^refs/remotes/origin/", "", symref, count=1)
    if not default_branch and git_ok("rev-parse", "--verify", "origin/main"):
        default_branch = "main"
    if not default_branch and git_ok("rev-parse", "--verify", "origin/master"):
        default_branch = "master"

    mode = ""

    if pr_number:
        if not shutil.which("gh"):
            error_exit(f"gh is not available. --pr {pr_number} needs the GitHub CLI to read the pull request.")
        # One field per line, title last (the only free text); stderr kept apart.
        ok, vout, verr = run(["gh", "pr", "view", pr_number,
                              "--json", "number,headRefName,headRefOid,baseRefName,url,title,isCrossRepository",
                              "--jq", ".number, .headRefName, .headRefOid, .baseRefName, .url, .isCrossRepository, .title"])
        if not ok:
            error_exit(f"gh pr view {pr_number} failed: {verr}")
        f = vout.split("\n")
        field = lambda k: f[k] if k < len(f) else ""  # noqa: E731
        head_ref = field(1)
        head_sha = field(2)
        base_ref = field(3)
        pr_url = field(4)
        cross_repo = field(5)
        pr_title = field(6)
        if not head_ref or not head_sha or not base_ref:
            error_exit(f"gh pr view {pr_number} returned no head/base (got: {vout})")

        # The head commit must exist locally: every reviewer reads through it.
        def have_head() -> bool:
            return git_ok("cat-file", "-e", f"{head_sha}^{{commit}}")
        if not have_head():
            if not git_ok("fetch", "-q", "origin", f"pull/{pr_number}/head"):
                git_ok("fetch", "-q", "origin", head_ref)
        if not have_head():
            error_exit(f"PR #{pr_number} head {head_sha} is not in this repository and could not be fetched "
                       f"(tried origin pull/{pr_number}/head and origin {head_ref})")

        # A stale origin/<base> is tolerated, a missing one is not.
        git_ok("fetch", "-q", "origin", f"+refs/heads/{base_ref}:refs/remotes/origin/{base_ref}")
        if not git_ok("rev-parse", "--verify", "-q", f"refs/remotes/origin/{base_ref}"):
            error_exit(f"PR #{pr_number} base origin/{base_ref} is not available locally and could not be fetched")
        diff_base = git_out("merge-base", f"refs/remotes/origin/{base_ref}", head_sha)
        if not diff_base:
            error_exit(f"no merge-base between origin/{base_ref} and PR #{pr_number} head {head_sha}")

        # gh is authoritative for membership; deletions (absent from head) are dropped like ACMR.
        ok, dout, derr = run(["gh", "pr", "diff", pr_number, "--name-only"])
        if not ok:
            error_exit(f"gh pr diff {pr_number} --name-only failed: {derr}")
        for line in dout.split("\n"):
            if line and git_ok("cat-file", "-e", f"{head_sha}:{line}"):
                add_unique([line])

        # Head branch checked out in a local worktree? A fork's branch name says nothing.
        checkout = "none"
        if cross_repo != "true":
            wt = ""
            for line in git_out("worktree", "list", "--porcelain").split("\n"):
                if line.startswith("worktree "):
                    wt = line[9:]
                elif line == f"branch refs/heads/{head_ref}" and wt and os.path.isdir(wt):
                    repo_root = wt
                    checkout = "worktree"
                    break

        current_branch = head_ref
        default_branch = base_ref
        mode = f"Pull request #{pr_number} ({base_ref}...{head_ref} @ {head_sha[:12]}), checkout: {checkout}"
    elif current_branch and default_branch and current_branch != default_branch:
        merge_base = git_out("merge-base", f"origin/{default_branch}", "HEAD")
        if merge_base:
            add_unique([
                *git_z("diff", "--name-only", "-z", "--diff-filter=ACMR", f"{merge_base}...HEAD"),
                *git_z("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"),
                *git_z("diff", "--name-only", "-z", "--diff-filter=ACMR"),
                *git_z("ls-files", "--others", "--exclude-standard", "-z"),
            ])
            diff_base = merge_base
            mode = (f"Feature branch diff ({default_branch}...HEAD) + uncommitted changes "
                    "(staged + unstaged + untracked)")
        else:
            default_branch = ""  # fall through to Mode B

    if not mode:
        add_unique([
            *git_z("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"),
            *git_z("diff", "--name-only", "-z", "--diff-filter=ACMR"),
            *git_z("ls-files", "--others", "--exclude-standard", "-z"),
        ])
        mode = "Working directory changes (staged + unstaged + untracked)"
        if not default_branch:
            default_branch = "(unknown)"

    move_go_vendor()

    def json_list(xs: list[str]) -> str:
        return "[" + ",".join(f'"{esc(x)}"' for x in xs) + "]"

    def emit_json(extra: str = "") -> None:
        print(f'{{"branch":"{esc(current_branch)}","default_branch":"{esc(default_branch)}",'
              f'"repo_root":"{esc(repo_root)}","diff_base":"{esc(diff_base)}","mode":"{esc(mode)}",'
              f'"pr":"{esc(pr_number)}","pr_url":"{esc(pr_url)}","pr_title":"{esc(pr_title)}",'
              f'"head":"{esc(head_sha)}","checkout":"{esc(checkout)}",'
              f'"changed_files":{json_list(changed)},"ignored_files":{json_list(ignored)}{extra}}}')

    if not changed:
        message = ("Only non-reviewable Xcode or Go vendor churn changed (see ignored_files). Nothing to review."
                   if ignored else "No changes detected. Nothing to review.")
        if json_mode:
            emit_json(f',"message":"{esc(message)}"')
        else:
            print("\n".join([message, *(f"  {x}" for x in ignored)]))
        sys.exit(2)

    if json_mode:
        emit_json()
    else:
        print("\n".join([
            f"BRANCH: {current_branch}", f"DEFAULT_BRANCH: {default_branch}", f"REPO_ROOT: {repo_root}",
            f"DIFF_BASE: {diff_base}", f"MODE: {mode}", f"PR: {pr_number}", f"PR_URL: {pr_url}",
            f"PR_TITLE: {pr_title}", f"HEAD: {head_sha}", f"CHECKOUT: {checkout}", "CHANGED_FILES:",
            *(f"  {x}" for x in changed),
            *(["IGNORED_FILES (Xcode/Go vendor churn):", *(f"  {x}" for x in ignored)] if ignored else []),
        ]))


if __name__ == "__main__":
    main()
