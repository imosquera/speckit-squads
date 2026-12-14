"""Git extension shared library (port of git-common.ts). Import with:

    sys.path.insert(0, "<...>/extensions/git/scripts/py")
    from git_common import resolve_feature

`.specify/feature.json` is per-worktree runtime state (gitignored). Our tooling
reads only `source_issue` from it; every other piece of feature identity comes
from git at call time (issue #33). `feature_directory` is written solely for core
Spec Kit's get_feature_paths(). Core overwrites the file wholesale, so
`source_issue` is mirrored into a sidecar in the worktree's private git dir and
recovered from there when it goes missing (issue #78).

TS export (git-common.ts)  -> Python name (this module)
  hasGit                   -> has_git
  effectiveBranchName      -> effective_branch_name
  checkFeatureBranch       -> check_feature_branch
  sourceIssueSidecar       -> source_issue_sidecar
  featureSourceIssue       -> feature_source_issue    (alias spec_kit_feature_source_issue)
  jsonEscape               -> json_escape
  featureNumFromBranch     -> feature_num_from_branch
  FeatureIdentity          -> FeatureIdentity (dataclass; sourceIssue -> source_issue)
  resolveFeature           -> resolve_feature         (alias spec_kit_resolve_feature)
  writeFeatureJson         -> write_feature_json      (alias spec_kit_write_feature_json)
  writeFeatureDirectory    -> write_feature_directory
  ignoreFeatureJson        -> ignore_feature_json
  resolveBaseRef           -> resolve_base_ref        (returns BaseRef(ref, fetch_failed))
  featureStartPoint        -> feature_start_point     (returns StartPoint(args, warning))
  commitExcludes           -> commit_excludes
  XCODE_ARTIFACTS          -> XCODE_ARTIFACTS (tuple)
  xcodeArtifactRoot        -> xcode_artifact_root
  pendingXcodeArtifacts    -> pending_xcode_artifacts
  (helper, not in TS)      -> js_stringify  (JSON.stringify-compatible compact dump)
  (helper, not in TS)      -> js_parse      (JSON.parse-strict: NaN/Infinity rejected)
  (helper, not in TS)      -> js_trim, JS_WS (String.prototype.trim and its literal char set)
  (helper, not in TS)      -> node_dirname, node_basename (node:path, trailing slashes ignored)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple

# JavaScript's `\s` (and String.prototype.trim) character set, so regexes match
# exactly what the TS ones did; Python's `\s` differs (e.g. \x1c-\x1f, ﻿).
_WS_CHARS = "\t\n\v\f\r    -     　﻿"
_WS = f"[{_WS_CHARS}]"
# The same set spelled out character by character (no `-` range), for
# str.strip(): `_WS_CHARS` is regex-class syntax only.
JS_WS = "\t\n\v\f\r \u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B)) + "\u2028\u2029\u202f\u205f\u3000\ufeff"


def js_trim(s: str) -> str:
    """String.prototype.trim."""
    return s.strip(JS_WS)


def node_dirname(p: str) -> str:
    """Node's posix path.dirname: trailing slashes are ignored ("a/b/" -> "a")."""
    if not p:
        return "."
    has_root = p[0] == "/"
    end = -1
    matched_slash = True
    for i in range(len(p) - 1, 0, -1):
        if p[i] == "/":
            if not matched_slash:
                end = i
                break
        else:
            matched_slash = False
    if end == -1:
        return "/" if has_root else "."
    if has_root and end == 1:
        return "//"
    return p[:end]


def node_basename(p: str) -> str:
    """Node's posix path.basename (no ext): trailing slashes are ignored ("a/b/" -> "b")."""
    start, end, matched_slash = 0, -1, True
    for i in range(len(p) - 1, -1, -1):
        if p[i] == "/":
            if not matched_slash:
                start = i + 1
                break
        elif end == -1:
            matched_slash = False
            end = i + 1
    return "" if end == -1 else p[start:end]
# JavaScript's `.` (no line terminators).
_DOT = "[^\n\r  ]"


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _git(cwd: str, *args: str) -> str | None:
    if not shutil.which("git"):
        return None
    try:
        r = subprocess.run(["git", "-C", cwd, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace"))


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return None


def _write_text(path: str, text: str, mode: str = "w") -> None:
    with open(path, mode, encoding="utf-8", newline="") as f:
        f.write(text)


def _first_line_match(text: str | None, pattern: str) -> str:
    """First capture of `pattern` on any line (sed -nE 's/…/\\1/p' | head -1). "" when none."""
    rx = re.compile(pattern)
    for line in (text or "").split("\n"):
        m = rx.search(line)
        if m and m.group(1) is not None:
            return m.group(1)
    return ""


def has_git(repo_root: str | None = None) -> bool:
    """True when `repo_root` has a `.git` (dir or file), git is installed, and it is a work tree."""
    root = repo_root if repo_root is not None else os.getcwd()
    return os.path.exists(f"{root}/.git") and _git(root, "rev-parse", "--is-inside-work-tree") is not None


def effective_branch_name(raw: str) -> str:
    """Strip one optional prefix segment ("feat/004-name" -> "004-name"); only for exactly two segments."""
    m = re.match(r"[^/]+/([^/]+)\Z", raw)
    return m.group(1) if m else raw


def check_feature_branch(raw: str, has_git_repo: bool) -> bool:
    """Validate a feature branch name (###-* with >=3 digits, or YYYYMMDD-HHMMSS-*).
    Prints the bash wording to stderr; returns False only on a bad name in a git repo."""
    if not has_git_repo:
        _err("[specify] Warning: Git repository not detected; skipped branch validation")
        return True
    b = effective_branch_name(raw)
    sequential = (
        re.match(r"[0-9]{3,}-", b) is not None
        and re.match(r"[0-9]{7}-[0-9]{6}-", b) is None
        and re.match(r"[0-9]{7,8}-[0-9]{6}\Z", b) is None
    )
    if not sequential and re.match(r"[0-9]{8}-[0-9]{6}-", b) is None:
        _err(f"ERROR: Not on a feature branch. Current branch: {raw}")
        _err("Feature branches should be named like: 001-feature-name, 1234-feature-name, or 20260319-143022-feature-name")
        return False
    return True


def source_issue_sidecar(root: str | None = None) -> str | None:
    """Path of the clobber-proof source_issue copy (`<git-dir>/speckit-source-issue`), or None outside git."""
    gitdir = _git(root if root is not None else os.getcwd(), "rev-parse", "--absolute-git-dir")
    return None if gitdir is None else f"{gitdir}/speckit-source-issue"


def feature_source_issue(root: str | None = None) -> str:
    """`source_issue` from `<root>/.specify/feature.json`, "" when none. When the key is
    gone but the sidecar has it, warns on stderr, heals the file, and returns it."""
    root = root if root is not None else os.getcwd()
    issue = _first_line_match(_read_text(f"{root}/.specify/feature.json"), f'{_DOT}*"source_issue"{_WS}*:{_WS}*([0-9]+)')
    if issue:
        return issue

    sidecar = source_issue_sidecar(root)
    if sidecar is None:
        return ""
    saved = _first_line_match(_read_text(sidecar), f"^{_WS}*([0-9]+)")
    if not saved:
        return ""
    _err(f"[specify] Warning: .specify/feature.json lost its source_issue (#{saved});")
    _err(f"[specify]   another writer overwrote the file. Restoring it from {sidecar}.")
    _merge_feature_json(root, saved, "")
    return saved


def _feature_directory_raw(root: str) -> str:
    """`feature_directory` still JSON-escaped as stored, so it can be re-emitted verbatim."""
    return _first_line_match(
        _read_text(f"{root}/.specify/feature.json"), f'{_DOT}*"feature_directory"{_WS}*:{_WS}*"((?:[^"\\\\]|\\\\{_DOT})*)"'
    )


def json_escape(s: str) -> str:
    """Escape backslashes and double quotes for a JSON string literal (same as the bash helper)."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def feature_num_from_branch(branch: str) -> str:
    """Feature number from a branch: "014-slug" -> "014", "20260319-143022-slug" -> "20260319-143022", else ""."""
    b = effective_branch_name(branch)
    m = re.match(r"([0-9]{8}-[0-9]{6})-", b) or re.match(r"([0-9]{3,})-", b)
    return m.group(1) if m else ""


@dataclass
class FeatureIdentity:
    branch: str  # raw current branch ("" when HEAD is unreadable)
    num: str  # sequential/timestamp prefix, or ""
    worktree: str  # absolute worktree root
    directory: str  # specs/<slug> relative to worktree, or "" when absent
    source_issue: str  # linked GitHub issue number, or ""


def resolve_feature(start: str | None = None) -> FeatureIdentity | None:
    """Full feature identity for the worktree containing `start`; None outside a git
    worktree. SPECIFY_FEATURE_DIRECTORY / SPECIFY_FEATURE (core overrides) win over the branch."""
    worktree = _git(start if start is not None else os.getcwd(), "rev-parse", "--show-toplevel")
    if worktree is None:
        return None
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD") or ""

    directory = ""
    env_dir = os.environ.get("SPECIFY_FEATURE_DIRECTORY")
    if env_dir:
        directory = env_dir
    else:
        slug = os.environ.get("SPECIFY_FEATURE") or effective_branch_name(branch)
        if slug and os.path.isdir(f"{worktree}/specs/{slug}"):
            directory = f"specs/{slug}"

    return FeatureIdentity(branch, feature_num_from_branch(branch), worktree, directory, feature_source_issue(worktree))


def _is_tracked(worktree: str, path: str) -> bool:
    return _git(worktree, "ls-files", "--error-unmatch", path) is not None


def write_feature_json(worktree: str, source_issue: str = "", feature_dir: str = "") -> bool:
    """The only writer of `.specify/feature.json`. Merges (omitting a value keeps the
    existing one), removes a TRACKED file first (inherited from the base branch,
    issue #33), mirrors source_issue to the sidecar, and gitignores the file.
    Returns False (after a stderr message) for a non-numeric source_issue."""
    path = f"{worktree}/.specify/feature.json"
    if source_issue and re.fullmatch(r"[0-9]+", source_issue) is None:
        _err(f"[specify] Refusing to write a non-numeric source_issue: {source_issue}")
        return False
    os.makedirs(f"{worktree}/.specify", exist_ok=True)

    if os.path.exists(path):
        # Check trackedness before ignore_feature_json's `git rm --cached` hides it.
        if _is_tracked(worktree, ".specify/feature.json"):
            _rm(path)
            _err("[specify] Removed inherited .specify/feature.json (it described the previous feature).")
        elif not source_issue:
            _err(
                f"[specify] Kept this worktree's existing .specify/feature.json (issue #{feature_source_issue(worktree)}); this run created no issue."
            )

    if source_issue or feature_dir:
        _merge_feature_json(worktree, source_issue, feature_dir)

    sidecar = source_issue_sidecar(worktree)
    if sidecar is not None:
        if source_issue:
            _write_text(sidecar, f"{source_issue}\n")
        # The purge above removed the linkage; the sidecar must not resurrect it.
        elif not os.path.exists(path):
            _rm(sidecar)

    ignore_feature_json(worktree)
    return True


def write_feature_directory(worktree: str, feature_dir: str) -> bool:
    """Write only `feature_directory`, preserving any existing source_issue."""
    return write_feature_json(worktree, "", feature_dir)


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


# --- JSON.parse / JSON.stringify fidelity -----------------------------------


def _reject_constant(name: str) -> None:
    raise ValueError(f"invalid JSON constant {name}")  # JSON.parse rejects NaN/Infinity


def _js_parse(text: str):
    # JSON.parse reads every number as a double.
    return json.loads(text, parse_int=float, parse_float=float, parse_constant=_reject_constant)


def js_parse(text: str):
    """JSON.parse: NaN/Infinity/-Infinity are a ValueError, every number a float."""
    return _js_parse(text)


def _js_number(x: float | int) -> str:
    """Number.prototype.toString for a finite double."""
    f = float(x)
    if f == 0:
        return "0"
    sign = "-" if f < 0 else ""
    # repr gives the shortest round-trip digits, as JS does.
    d = Decimal(repr(abs(f)))
    t = d.as_tuple()
    digits = "".join(map(str, t.digits)).rstrip("0") or "0"
    k = len(digits)
    n = len(t.digits) + t.exponent  # value = 0.digits * 10**n
    if k <= n <= 21:
        s = digits + "0" * (n - k)
    elif 0 < n <= 21:
        s = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        s = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        s = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + s


_ESC = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _js_string(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if ch in _ESC:
            out.append(_ESC[ch])
        elif o < 0x20 or 0xD800 <= o <= 0xDFFF:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


_ARRAY_INDEX = re.compile(r"(?:0|[1-9][0-9]*)\Z")


def _js_keys(obj: dict) -> list:
    """Own-key order of a JS object: array-index keys ascending first, then insertion order."""
    idx = [k for k in obj if _ARRAY_INDEX.match(k) and int(k) < 2**32 - 1]
    rest = [k for k in obj if k not in set(idx)]
    return sorted(idx, key=int) + rest


def js_stringify(value) -> str:
    """Compact JSON.stringify(value) for JSON-shaped Python data."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _js_number(value) if value == value and abs(value) != float("inf") else "null"
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(js_stringify(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{_js_string(k)}:{js_stringify(value[k])}" for k in _js_keys(value)) + "}"
    raise TypeError(f"not JSON-serialisable: {type(value).__name__}")


def _merge_feature_json(worktree: str, source_issue: str, feature_dir: str) -> None:
    """Merge keys into feature.json. A parseable file is merged as JSON (the bash jq
    path); otherwise the file is rebuilt from the line readers (the printf path)."""
    path = f"{worktree}/.specify/feature.json"
    text = _read_text(path)
    if text:
        try:
            obj = _js_parse(text)
            parsed = True
        except (ValueError, RecursionError):
            obj, parsed = None, False
        if parsed and (obj is None or isinstance(obj, dict)):
            merged = dict(obj or {})
            if source_issue:
                merged["source_issue"] = float(source_issue)
            if feature_dir:
                merged["feature_directory"] = feature_dir
            _write_text(path, f"{js_stringify(merged)}\n")
            return

    # Read the halves this call did not supply before truncating the file.
    issue = source_issue or feature_source_issue(worktree)
    dir_json = json_escape(feature_dir) if feature_dir else _feature_directory_raw(worktree)
    parts = []
    if issue:
        parts.append(f'"source_issue":{issue}')
    if dir_json:
        parts.append(f'"feature_directory":"{dir_json}"')
    _write_text(path, "{" + ",".join(parts) + "}\n")


def ignore_feature_json(worktree: str) -> None:
    """Gitignore `.specify/feature.json` and untrack it if an older layout committed it. Idempotent."""
    gitignore = f"{worktree}/.gitignore"
    pattern = ".specify/feature.json"
    current = _read_text(gitignore)

    if pattern not in (current or "").split("\n"):
        sep = "\n" if current and not current.endswith("\n") else ""
        _write_text(gitignore, f"{sep}# Per-worktree feature identity (regenerated by /speckit-git-feature).\n{pattern}\n", "a")

    if _is_tracked(worktree, pattern):
        _git(worktree, "rm", "--cached", "-q", pattern)
        _err(f"[specify] Untracked {pattern} (it is per-worktree state, not project config; see issue #33).")
        _err("[specify]   The removal is staged in this worktree and lands when this feature merges.")


class BaseRef(NamedTuple):
    ref: str | None
    fetch_failed: bool


def resolve_base_ref(root: str, base: str, fetch: bool) -> BaseRef:
    """`base` as a commit-ish in `root`, remote-tracking ref first: a GitHub squash
    merge moves origin/<base> and leaves the local branch where it was, so the
    local one is only the fallback (issue #49). `fetch` refreshes origin's copy
    first. `ref` is None when nothing resolves — callers refuse on it, never
    guess — and for a base starting with `-`, which git would read as an option.
    `fetch_failed` says the refresh was tried and did not happen, so `ref` may be
    a stale copy; a caller whose answer depends on the base's newest commits
    must not pass on it."""
    if base.startswith("-"):
        return BaseRef(None, False)
    bare = re.sub(r"^origin/", "", base)
    fetch_failed = (
        bool(fetch)
        and _git(root, "remote", "get-url", "origin") is not None
        and _git(root, "fetch", "--quiet", "origin", bare) is None
    )
    for c in (f"origin/{bare}", f"refs/remotes/origin/{bare}", base):
        if _git(root, "rev-parse", "--verify", "--quiet", f"{c}^{{commit}}") is not None:
            return BaseRef(c, fetch_failed)
    return BaseRef(None, fetch_failed)


class StartPoint(NamedTuple):
    args: list
    warning: str


def feature_start_point(root: str) -> StartPoint:
    """Where a new feature branch in `root` starts (issue #125): the freshly fetched
    origin/<current branch> when the local branch is behind or level with it, so a
    stale local `main` no longer seeds the feature with commits it must later rebase
    past. `[]` (branch from HEAD, as before) on a detached HEAD, with no origin copy,
    and when the local branch has commits origin lacks — local work is never dropped;
    `warning` says which. `--no-track`, so the feature does not adopt origin/main as
    its upstream."""
    base = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not base:
        return StartPoint([], "")
    ref, fetch_failed = resolve_base_ref(root, base, True)
    stale = f" (fetch failed; origin/{base} may be stale)" if fetch_failed else ""
    if not ref or ref == base:
        return StartPoint([], "")
    if _git(root, "merge-base", "--is-ancestor", "HEAD", ref) is None:
        return StartPoint([], f"local {base} has commits {ref} lacks; branching from local {base}{stale}")
    return StartPoint(["--no-track", ref], f"branching from {ref}{stale}" if stale else "")


_LIST_KEY = re.compile(f"^{_WS}*commit_exclude:{_WS}*\\Z")
_LIST_ITEM = re.compile(f"^{_WS}*-{_WS}*")
_LIST_END = re.compile(f"^{_WS}*[^{_WS_CHARS}-]")


def commit_excludes(root: str | None = None) -> list[str]:
    """`commit_exclude:` paths from `<root>/.specify/extensions/git/git-config.yml`
    (generated artifacts the auto-commit flow must never stage, issue #22).
    Root defaults to the cwd's git toplevel. [] when there is no config."""
    r = root if root is not None else (_git(os.getcwd(), "rev-parse", "--show-toplevel") or "")
    cfg = _read_text(f"{r}/.specify/extensions/git/git-config.yml")
    if cfg is None:
        return []

    out: list[str] = []
    in_list = False
    for line in cfg.split("\n"):
        if _LIST_KEY.search(line):
            in_list = True
        elif in_list and _LIST_ITEM.search(line):
            item = _LIST_ITEM.sub("", line, count=1)
            item = re.sub(f"{_WS}*#{_DOT}*\\Z", "", item, count=1)
            item = re.sub("^[\"']|[\"']\\Z", "", item)
            item = re.sub(f"{_WS}+\\Z", "", item, count=1)
            if item:
                out.append(item)
        elif in_list and _LIST_END.search(line):
            in_list = False
    return out


# Xcode / SwiftPM / CocoaPods build output and per-user IDE state. Never committed:
# initialize-repo writes these into a new project's .gitignore, and auto-commit
# holds any that are still untracked (or newly staged) out of its commit, so a project
# whose .gitignore misses one still never sweeps DerivedData/ onto a branch.
# Already-tracked paths are left alone (a team that commits Pods/ keeps doing so).
XCODE_ARTIFACTS = (
    "DerivedData/",
    ".build/",
    "xcuserdata/",
    "*.xcuserstate",
    ".swiftpm/xcode/xcuserdata/",
    "Pods/",
    "*.xcresult",
)

_ARTIFACT_DIRS = {"DerivedData", ".build", "xcuserdata", "Pods"}


def xcode_artifact_root(path: str) -> str | None:
    """The shortest prefix of `path` (repo-relative, `/`-separated) that is an
    XCODE_ARTIFACTS entry, e.g. "App/DerivedData/x/y.o" -> "App/DerivedData". None if none."""
    segs = [s for s in path.split("/") if s]
    for k, s in enumerate(segs):
        if s in _ARTIFACT_DIRS or s.endswith(".xcresult") or (k == len(segs) - 1 and s.endswith(".xcuserstate")):
            return "/".join(segs[: k + 1])
    return None


def _utf16_key(s: str) -> bytes:
    # Array.prototype.sort compares UTF-16 code units.
    return s.encode("utf-16-be", errors="surrogatepass")


def pending_xcode_artifacts(root: str) -> list[str]:
    """Xcode artifacts about to be swept up by `git add .` in `root`: untracked ones plus
    ones staged as new files, collapsed to their artifact root. A root with files already
    committed at HEAD is never listed."""
    untracked = (_git(root, "ls-files", "--others", "--exclude-standard", "-z") or "").split("\0")
    added = (_git(root, "diff", "--cached", "--name-only", "--diff-filter=A", "-z") or "").split("\0")
    roots = {xcode_artifact_root(p) for p in untracked + added if p}
    roots.discard(None)

    # A root HEAD already tracks (a team that commits Pods/) is that team's convention.
    def committed(r: str) -> bool:
        return bool(_git(root, "ls-tree", "-r", "--name-only", "HEAD", "--", r))

    return sorted((r for r in roots if r is not None and not committed(r)), key=_utf16_key)


_TRIM = re.compile(f"^{_WS}+|{_WS}+\\Z")


def ignore_xcode_artifacts(worktree: str) -> None:
    """Append any missing XCODE_ARTIFACTS lines to `<worktree>/.gitignore`. Idempotent."""
    gitignore = f"{worktree}/.gitignore"
    current = _read_text(gitignore) or ""
    have = {_TRIM.sub("", line) for line in current.split("\n")}
    missing = [p for p in XCODE_ARTIFACTS if p not in have]
    if not missing:
        return
    sep = "\n" if current and not current.endswith("\n") else ""
    _write_text(gitignore, f"{sep}# Xcode / SwiftPM / CocoaPods build output and per-user state.\n" + "\n".join(missing) + "\n", "a")


# Names the original bash library (git-common.sh) and CLAUDE.md use.
spec_kit_resolve_feature = resolve_feature
spec_kit_write_feature_json = write_feature_json
spec_kit_feature_source_issue = feature_source_issue
