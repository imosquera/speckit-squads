#!/usr/bin/env python3
"""Git extension: create-new-feature.py — create a feature branch + dedicated worktree,
numbered from its GitHub issue (created here, or bound via --source-issue).

Contract: stdout (--json object, or the KEY: lines), the branch/worktree naming and
the exit codes are read by the autopilot extension and /speckit-git-feature.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ inside a consumer's committed .specify/
sys.path.insert(0, SCRIPT_DIR)
from git_common import (  # noqa: E402
    _WS_CHARS,
    _js_number,
    _js_parse,
    effective_branch_name,
    feature_start_point,
    has_git,
    js_stringify,
    write_feature_json,
)

SELF = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else "create-new-feature.py"
USAGE = (
    f"Usage: {SELF} [--json] [--dry-run] [--allow-existing-branch] [--short-name <name>] "
    "[--number N] [--source-issue N] [--timestamp] <feature_description>"
)
_NONSPACE = f"[^{_WS_CHARS}]"


def bun_str(s: str) -> str:
    """argv/env as bun sees them: invalid UTF-8 is U+FFFD, not Python's lone surrogates
    (which also crashed the UTF-8 byte count of GIT_BRANCH_NAME)."""
    return s.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def err(s: str) -> None:
    print(s, file=sys.stderr)


def die(msg: str):
    err(msg)
    sys.exit(1)


class Run:
    def __init__(self, ok: bool, out: str, all_: str):
        self.ok, self.out, self.all = ok, out, all_


def run(cmd, env=None) -> Run:
    r = subprocess.run(cmd, capture_output=True, env={**os.environ, **env} if env else None)
    out = r.stdout.decode("utf-8", errors="replace")
    all_ = re.sub(r"\n+\Z", "", out + r.stderr.decode("utf-8", errors="replace"))
    return Run(r.returncode == 0, out, all_)


def git_out(*args: str) -> Run:
    return run(["git", *args])


_SHQ_ESC = {"\n": "\\n", "\t": "\\t", "\r": "\\r", "\\": "\\\\", "'": "\\'"}


def shq(s: str) -> str:
    """bash `printf %q` (the shapes a path or branch can take)."""
    if s == "":
        return "''"
    if re.search("[\x00-\x1f\x7f]", s):
        body = re.sub("[\x00-\x1f\x7f\\\\']", lambda m: _SHQ_ESC.get(m.group(0), f"\\{ord(m.group(0)):03o}"), s)
        return f"$'{body}'"
    return re.sub(r"[ \t'\"\\|&;()<>!{}*\[?\]^$`,]|^[~#]", lambda m: "\\" + m.group(0), s)


HELP = """{usage}

Options:
  --json              Output in JSON format
  --dry-run           Compute branch name without creating the branch
  --allow-existing-branch  Switch to branch if it already exists instead of failing
  --short-name <name> Provide a custom short name (2-4 words) for the branch
  --number N          Specify branch number manually (overrides auto-detection)
  --source-issue N    Bind to an EXISTING GitHub issue #N instead of creating a new
                      stub issue; N also drives numbering unless --number/--timestamp/
                      GIT_BRANCH_NAME already fix the branch name
  --timestamp         Use timestamp prefix (YYYYMMDD-HHMMSS) instead of sequential numbering
  --help, -h          Show this help message

Environment variables:
  GIT_BRANCH_NAME     Use this exact branch name, bypassing all prefix/suffix generation

Examples:
  {s} 'Add user authentication system' --short-name 'user-auth'
  {s} 'Implement OAuth2 integration for API' --number 5
  {s} --timestamp --short-name 'user-auth' 'Add user authentication'
  {s} --source-issue 90 --short-name 'automatic-arrival' 'Automatic arrival detection'
  GIT_BRANCH_NAME=my-branch {s} 'feature description'"""


# ---- numbering helpers
def highest_of(names) -> int:
    """Sequential prefix (>=3 digits), timestamp names skipped."""
    hi = 0
    for n in names:
        if not re.match("[0-9]{3,}-", n) or re.match("[0-9]{8}-[0-9]{6}-", n):
            continue
        hi = max(hi, int(re.match("[0-9]+", n).group(0)))
    return hi


def highest_from_specs(specs_dir: str) -> int:
    if not os.path.isdir(specs_dir):
        return 0
    names = [d for d in os.listdir(specs_dir) if not d.startswith(".") and os.path.isdir(os.path.join(specs_dir, d))]
    return highest_of(names)


def highest_from_branches() -> int:
    """Same text munging as `git branch -a | sed 's/^[* ]*//; s|^remotes/[^/]*/||'`."""
    r = git_out("branch", "-a")
    lines = r.out.split("\n") if r.ok else []
    return highest_of(re.sub(r"^remotes/[^/]*/", "", re.sub(r"^[* ]*", "", l)) for l in lines)


def highest_from_remote_refs() -> int:
    """ls-remote, no fetch (side-effect free, for --dry-run)."""
    hi = 0
    remotes = git_out("remote")
    for remote in [x for x in re.split(f"[{_WS_CHARS}]+", remotes.out) if x] if remotes.ok else []:
        r = run(["git", "ls-remote", "--heads", remote], {"GIT_TERMINAL_PROMPT": "0"})
        hi = max(hi, highest_of(re.sub(r"[^\n\r\u2028\u2029]*refs/heads/", "", l, count=1) for l in r.out.split("\n")))
    return hi


def next_free(specs_dir: str, skip_fetch: bool = False) -> int:
    if skip_fetch:
        hi_branch = max(highest_from_remote_refs(), highest_from_branches())
    else:
        run(["git", "fetch", "--all", "--prune"])
        hi_branch = highest_from_branches()
    return max(hi_branch, highest_from_specs(specs_dir)) + 1


def clean_branch_name(name: str) -> str:
    """GNU sed semantics (runs of '-' collapse); BSD sed ignored `\\+` and left them."""
    s = re.sub("-+", "-", re.sub("[^a-z0-9]", "-", name.lower()))
    return re.sub("-\\Z", "", re.sub("^-", "", s))


STOP = set(
    "i a an the to for of in on at by with from is are was were be been being have has had do does did will would "
    "should could can may might must shall this that these those my your our their want need add get set".split(" ")
)


def generate_branch_name(desc: str) -> str:
    words = [w for w in re.sub("[^a-z0-9]", " ", desc.lower()).split(" ") if w]

    def keep(w: str) -> bool:
        if w in STOP:
            return False
        if len(w) >= 3:
            return True
        # Short words survive only as an uppercase acronym in the description (grep -w).
        return re.search(f"(^|[^A-Za-z0-9_]){w.upper()}([^A-Za-z0-9_]|$)", desc) is not None

    meaningful = [w for w in words if keep(w)]
    if meaningful:
        return "-".join(meaningful[: 4 if len(meaningful) == 4 else 3])
    return "-".join([p for p in clean_branch_name(desc).split("-") if p][:3])


# ---- repo root: core common.sh's get_repo_root when core is installed, else git.
def find_project_root(d: str) -> str:
    while d != "/":
        if os.path.isdir(f"{d}/.specify") or os.path.isdir(f"{d}/.git"):
            return d
        d = os.path.dirname(d)
    return ""


def find_specify_root(d: str) -> str:
    prev = ""
    while d != prev:
        if os.path.isdir(f"{d}/.specify"):
            return d
        prev, d = d, os.path.dirname(d)
    return ""


def repo_root() -> str:
    project = find_project_root(SCRIPT_DIR)
    core = next(
        (p for p in (f"{project}/.specify/scripts/bash/common.sh", f"{project}/scripts/bash/common.sh") if project and os.path.exists(p)),
        None,
    )
    if core:
        init = os.environ.get("SPECIFY_INIT_DIR")
        if init:
            if not os.path.isdir(init):
                die(f"ERROR: SPECIFY_INIT_DIR does not point to an existing directory: {init}")
            ab = os.path.abspath(init)
            if not os.path.isdir(f"{ab}/.specify"):
                die(f"ERROR: SPECIFY_INIT_DIR is not a Spec Kit project (no .specify/ directory): {ab}")
            return ab
        return find_specify_root(os.getcwd()) or os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(core))))
    top = git_out("rev-parse", "--show-toplevel")
    if top.ok:
        return re.sub(r"\n+\Z", "", top.out)
    if project:
        return project
    die("Error: Could not determine repository root.")


def read(p: str):
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def main() -> int:
    # ---- args
    json_mode = dry_run = allow_existing = use_timestamp = False
    short_name = branch_number = source_issue = issue_url = ""
    issue_created_here = False
    rest = []
    argv = [bun_str(a) for a in sys.argv[1:]]

    def value(i: int, flag: str) -> str:
        if i >= len(argv) or argv[i].startswith("--"):
            die(f"Error: {flag} requires a value")
        return argv[i]

    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            json_mode = True
        elif a == "--dry-run":
            dry_run = True
        elif a == "--allow-existing-branch":
            allow_existing = True
        elif a == "--timestamp":
            use_timestamp = True
        elif a == "--short-name":
            i += 1
            short_name = value(i, a)
        elif a == "--number":
            i += 1
            branch_number = value(i, a)
            if not re.fullmatch("[0-9]+", branch_number):
                die("Error: --number must be a non-negative integer")
        elif a == "--source-issue":
            i += 1
            source_issue = re.sub("^#", "", value(i, a))
            if not re.fullmatch("[0-9]+", source_issue):
                die("Error: --source-issue must be a positive integer issue number")
        elif a in ("--help", "-h"):
            print(HELP.format(usage=USAGE, s=SELF))
            return 0
        else:
            rest.append(a)
        i += 1

    description = " ".join(rest)
    if not description:
        die(USAGE)
    # sed trims each line; $(...) drops trailing newlines.
    description = "\n".join(re.sub("^[ \t\r\v\f]+|[ \t\r\v\f]+\\Z", "", l) for l in description.split("\n"))
    description = re.sub(r"\n+\Z", "", description)
    if not description:
        die("Error: Feature description cannot be empty or contain only whitespace")

    REPO_ROOT = repo_root()
    HAS_GIT = has_git(REPO_ROOT)
    os.chdir(REPO_ROOT)
    SPECS_DIR = f"{REPO_ROOT}/specs"
    GIT_BRANCH_NAME = bun_str(os.environ.get("GIT_BRANCH_NAME", ""))

    # branch_numbering: timestamp in git-config.yml, then init-options.json.
    if not use_timestamp and not GIT_BRANCH_NAME:
        numbering = ""
        yaml = read(f"{REPO_ROOT}/.specify/extensions/git/git-config.yml")
        line = next((l for l in yaml.split("\n") if re.match("[ \t]*branch_numbering:", l)), None) if yaml is not None else None
        if line:
            v = re.sub("^[ \t]*branch_numbering:[ \t]*", "", line)
            v = re.sub("[ \t\r]*\\Z", "", v)
            v = re.sub('^"([^\n\r\u2028\u2029]*)"\\Z', r"\1", v)
            v = re.sub("^'([^\n\r\u2028\u2029]*)'\\Z", r"\1", v)
            numbering = v.lower()
        js = None if numbering else read(f"{REPO_ROOT}/.specify/init-options.json")
        if js is not None:
            try:
                parsed = _js_parse(js)
                v = parsed.get("branch_numbering") if isinstance(parsed, dict) else None
                if isinstance(v, str):
                    numbering = v.lower()
            except Exception:
                pass
        if numbering == "timestamp":
            use_timestamp = True

    # ---- branch name
    if GIT_BRANCH_NAME:
        branch_name = GIT_BRANCH_NAME
        m = re.match("[0-9]{8}-[0-9]{6}(?=-)", branch_name) or re.match("[0-9]+(?=-)", branch_name)
        feature_num = m.group(0) if m else branch_name
        branch_suffix = branch_name[len(m.group(0)) + 1 :] if m else branch_name
    else:
        branch_suffix = clean_branch_name(short_name) if short_name else generate_branch_name(description)

        if use_timestamp and branch_number:
            err("[specify] Warning: --number is ignored when --timestamp is used")
            branch_number = ""

        # The issue drives FEATURE_NUM so spec dir, branch and issue share one number.
        # `gh` is required unless the caller opted out (timestamp/number/source-issue/dry-run/env).
        def specs_next() -> int:
            return next_free(SPECS_DIR, dry_run) if HAS_GIT else highest_from_specs(SPECS_DIR) + 1

        if not use_timestamp and not branch_number and not source_issue and not dry_run and HAS_GIT:
            bypass = "[specify]   or pass --timestamp / --number / GIT_BRANCH_NAME to bypass issue creation."
            if not shutil.which("gh"):
                err("[specify] Error: `gh` is required for /speckit-git-feature but is not installed.")
                err("[specify]   Install GitHub CLI from https://cli.github.com/ and run `gh auth login`,")
                die(bypass)
            if not run(["gh", "auth", "status"]).ok:
                err("[specify] Error: `gh` is installed but not authenticated.")
                err("[specify]   Run `gh auth login`,")
                die(bypass)
            body = (
                f"Tracking issue for feature: {description}\n\nStub created by `/speckit-git-feature`. "
                "The full spec body will be filled in by `/speckit-specify`."
            )
            r = run(["gh", "issue", "create", "--title", description, "--body", body])
            if not r.ok:
                die(f"[specify] Error: `gh issue create` failed:\n{r.all}")
            m = re.search(f"https?://{_NONSPACE}+/issues/[0-9]+", r.all)
            issue_url = m.group(0) if m else ""
            m = re.search("[0-9]+\\Z", issue_url)
            source_issue = m.group(0) if m else ""
            if not source_issue:
                die(f"[specify] Error: created issue but could not parse number from gh output:\n{r.all}")
            issue_created_here = True
            err(f"[specify] Created GitHub issue #{source_issue}: {issue_url}")

            # An issue counter behind existing specs/branches would reuse a taken slot.
            nxt = specs_next()
            if int(source_issue) < nxt:
                err(
                    f"[specify] Issue #{source_issue} is behind next free spec number {nxt}; using {nxt} "
                    "for FEATURE_NUM (issue title will be updated to match)."
                )
                branch_number = str(nxt)
            else:
                branch_number = source_issue
        elif source_issue and not use_timestamp and not branch_number:
            nxt = specs_next()
            if int(source_issue) < nxt:
                err(f"[specify] Issue #{source_issue} is behind next free spec number {nxt}; using {nxt} for FEATURE_NUM.")
                branch_number = str(nxt)
            else:
                branch_number = source_issue

        if use_timestamp:
            feature_num = datetime.now().strftime("%Y%m%d-%H%M%S")
        else:
            if not branch_number:
                branch_number = str(next_free(SPECS_DIR, dry_run) if HAS_GIT else highest_from_specs(SPECS_DIR) + 1)
            feature_num = _js_number(float(int(branch_number))).rjust(3, "0")  # String(Number(n))
        branch_name = f"{feature_num}-{branch_suffix}"

    # GitHub's 244-byte branch limit.
    MAX = 244
    byte_len = len(branch_name.encode("utf-8"))
    if GIT_BRANCH_NAME and byte_len > MAX:
        die(f"Error: GIT_BRANCH_NAME must be 244 bytes or fewer in UTF-8. Provided value is {byte_len} bytes.")
    elif byte_len > MAX:
        truncated = re.sub("-\\Z", "", branch_suffix[: MAX - (len(feature_num) + 1)])
        original = branch_name
        branch_name = f"{feature_num}-{truncated}"
        err("[specify] Warning: Branch name exceeded GitHub's 244-byte limit")
        err(f"[specify] Original: {original} ({len(original)} bytes)")
        err(f"[specify] Truncated to: {branch_name} ({len(branch_name)} bytes)")

    def worktrees():
        """Porcelain `git worktree list` entries; the primary checkout is first."""
        r = git_out("worktree", "list", "--porcelain")
        out = []
        for l in r.out.split("\n") if r.ok else []:
            if l.startswith("worktree "):
                out.append({"path": l[9:], "branch": ""})
            elif l.startswith("branch ") and out:
                out[-1]["branch"] = l[7:]
        return out

    # Worktree path: <parent-of-primary>/<project>.worktrees/<branch>, project with a
    # trailing -main/-master/-trunk stripped. SPECKIT_WORKTREE_PATH / _PARENT override.
    worktree_path = ""
    if HAS_GIT and not dry_run:
        if os.environ.get("SPECKIT_WORKTREE_PATH"):
            worktree_path = os.environ["SPECKIT_WORKTREE_PATH"]
        else:
            wts = worktrees()
            primary = (wts[0]["path"] if wts else "") or REPO_ROOT
            project = re.sub(r"-(main|master|trunk)\Z", "", os.path.basename(primary))
            parent = os.environ.get("SPECKIT_WORKTREE_PARENT") or f"{os.path.dirname(primary)}/{project}.worktrees"
            os.makedirs(parent, exist_ok=True)
            worktree_path = f"{parent}/{branch_name}"

    if not dry_run:
        if HAS_GIT:
            # The primary checkout is never switched: branch without checkout, then a worktree.
            # Start from the fetched origin base, not a local base that may lag it (issue #125).
            if git_out("branch", "--list", branch_name).out.strip():
                start_args, start_warning = [], ""
            else:
                sp = feature_start_point(REPO_ROOT)
                start_args, start_warning = list(sp.args), sp.warning
            if start_warning:
                err(f"[specify] Warning: {start_warning}")
            b = git_out("branch", branch_name, *start_args)
            if not b.ok:
                if git_out("branch", "--list", branch_name).out.strip():
                    if not allow_existing:
                        die(
                            f"Error: Branch '{branch_name}' already exists. Rerun to get a new timestamp or use a different --short-name."
                            if use_timestamp
                            else f"Error: Branch '{branch_name}' already exists. Please use a different feature name or specify a different number with --number."
                        )
                else:
                    err(f"Error: Failed to create git branch '{branch_name}'.")
                    die(b.all or "Please check your git configuration and try again.")

            # Idempotent when the worktree already sits at the expected path on the expected branch.
            if any(w["path"] == worktree_path and w["branch"] == f"refs/heads/{branch_name}" for w in worktrees()):
                pass  # already there
            elif os.path.exists(worktree_path):
                err(f"Error: Worktree target path '{worktree_path}' already exists and is not the expected worktree.")
                die("       Resolve the collision (rm/mv the path, or pass SPECKIT_WORKTREE_PATH) and retry.")
            else:
                w = git_out("worktree", "add", worktree_path, branch_name)
                if not w.ok:
                    err(f"Error: Failed to create worktree at '{worktree_path}' for branch '{branch_name}'.")
                    if w.all:
                        err(w.all)
                    return 1
            # Best effort: seed the graph and install deps; neither can fail feature creation.
            for s in ("seed-graph.py", "install-deps.py"):
                if os.path.exists(f"{SCRIPT_DIR}/{s}"):
                    sys.stdout.flush()
                    sys.stderr.flush()
                    subprocess.run([sys.executable, f"{SCRIPT_DIR}/{s}", worktree_path])
        else:
            err(f"[specify] Warning: Git repository not detected; skipped branch + worktree creation for {branch_name}")

        # feature.json carries source_issue (absent -> purged, so /speckit-git-pr can't close
        # the previous feature's issue) plus feature_directory for core Spec Kit only.
        if HAS_GIT and worktree_path and os.path.isdir(worktree_path):
            write_feature_json(worktree_path, source_issue, f"specs/{effective_branch_name(branch_name)}")
            if source_issue:
                err(f"[specify] Linked worktree to issue #{source_issue} via .specify/feature.json.")

            # Only a stub this run created gets the "NNN: " title; a --source-issue title is a human's.
            if issue_created_here and source_issue and shutil.which("gh"):
                if not run(["gh", "issue", "edit", source_issue, "--title", f"{feature_num}: {description}"]).ok:
                    err(f"[specify] Warning: failed to prefix issue #{source_issue} title with '{feature_num}:'")

        err(f"# To persist: export SPECIFY_FEATURE={shq(branch_name)}")
        if worktree_path:
            err(f"# Worktree created at: {worktree_path}")
            err(f"# NEXT STEP: cd {shq(worktree_path)}")
        if issue_url:
            err(f"# Linked GitHub issue: {issue_url}")

    if json_mode:
        o = {"BRANCH_NAME": branch_name, "FEATURE_NUM": feature_num}
        if dry_run:
            o["DRY_RUN"] = True
        else:
            o["WORKTREE_PATH"] = worktree_path
            if source_issue:
                o["SOURCE_ISSUE"] = float(int(source_issue))  # Number(): a double, as JSON.stringify prints it
                o["ISSUE_URL"] = issue_url
        print(js_stringify(o))
    else:
        print(f"BRANCH_NAME: {branch_name}")
        print(f"FEATURE_NUM: {feature_num}")
        if not dry_run and worktree_path:
            print(f"WORKTREE_PATH: {worktree_path}")
        if source_issue:
            print(f"SOURCE_ISSUE: {source_issue}")
        if issue_url:
            print(f"ISSUE_URL: {issue_url}")
        if not dry_run:
            print(f"# To persist in your shell: export SPECIFY_FEATURE={shq(branch_name)}")
            if worktree_path:
                print(f"# NEXT STEP: cd {shq(worktree_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
