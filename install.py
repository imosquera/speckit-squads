#!/usr/bin/env python3
# Install every extension and preset in this repo into a Spec Kit project via
# `specify ... add --dev`. --dev COPIES the directory (no symlink), so edits here
# are not live: re-run with --force after changing anything to refresh the target.
#
# Every extension and every language-neutral preset always installs. The language
# presets are opt-in: --ts installs the TypeScript ones (`X`), --ios the Swift
# (`X-ios`) ones, --go the Go (`X-go`) ones, and any combination those sets (a mixed
# project, e.g. an Xcode app with a TypeScript backend); see select_presets() in
# scripts/manifest.py.
#
# Usage: ./install.py [--force] [--ts] [--ios] [--go] <project-dir>
import os
import re
import subprocess
import sys

MIN_PYTHON = (3, 11)
if sys.version_info < MIN_PYTHON:
    sys.stderr.write(
        "error: install.py needs Python >= 3.11 (running %d.%d at %s)\n"
        % (sys.version_info[0], sys.version_info[1], sys.executable)
    )
    sys.exit(1)

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
# No __pycache__/ beside manifest.py (a consumer commits .specify/).
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(REPO_DIR, "scripts"))
from manifest import KINDS, LANGUAGE_FLAGS, LANGUAGES, manifests, plan_python, preset_flag, preset_priority, select_presets, yaml_target  # noqa: E402

sys.path.insert(0, os.path.join(REPO_DIR, "extensions/autopilot/scripts/py"))
from install_stamp import STAMP, node_homedir, parse_stamp, stamp_text, tildify, update_stamp  # noqa: E402

# Child processes share our stdout; keep our own lines in order with theirs.
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PY = sys.executable
ME = os.path.basename(sys.argv[0] if sys.argv and sys.argv[0] else "install.py")
USAGE = f"""usage: {ME} [--force|-f] [--ts] [--ios] [--go] <project-dir>
  --ts        install the TypeScript presets
  --ios       install the Swift presets (X-ios)
  --go        install the Go presets (X-go)
  any combination installs those sets, for a mixed project
  none        only the language-neutral extensions and presets
  --force also removes the unselected members of each language group that has a
  selected member (--ts --force removes tdd-ios and tdd-go)"""


def usage_error(msg):
    print(f"error: {msg}", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


force = False
languages = set()  # selected stacks: a subset of LANGUAGES
project_arg = ""
for arg in sys.argv[1:]:
    if arg in ("-h", "--help"):
        print(USAGE)
        sys.exit(0)
    elif arg in ("-f", "--force"):
        force = True
    elif arg in ("--ts", "--ios", "--go"):
        languages.add(arg[2:])
    elif arg.startswith("-"):
        usage_error(f"unknown flag: {arg}")
    else:
        if project_arg:
            usage_error("only one project-dir may be given")
        project_arg = arg
if not project_arg:
    print(USAGE, file=sys.stderr)
    sys.exit(2)

if not os.path.isdir(os.path.join(project_arg, ".specify")):
    print(f"error: {project_arg} is not a Spec Kit project (.specify/ missing)", file=sys.stderr)
    sys.exit(1)
PROJECT_DIR = os.path.abspath(project_arg)
os.chdir(PROJECT_DIR)

# This file already runs under a new enough Python, but the installed command files
# invoke a bare `python3`: say so loudly when that one is older or missing.
try:
    _path_py_ok = (
        subprocess.run(
            ["python3", "-c", "import sys; raise SystemExit(sys.version_info < (3, 11))"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )
except OSError:
    _path_py_ok = False
if not _path_py_ok:
    print(
        "warning: `python3` on PATH is missing or older than 3.11 — the installed commands run their scripts with it and will fail.\n"
        f"  fix: put Python >= 3.11 first on PATH as python3 (this install itself runs under {PY})",
        file=sys.stderr,
    )

# No flag installs only the language-neutral items: every extension, and the
# presets that are not a member of a TypeScript/Swift/Go group.
SELECTED = [lang for lang in LANGUAGES if lang in languages]
print(f"==> stack: {'+'.join(SELECTED) if SELECTED else 'language-neutral only (pass --ts, --ios and/or --go for the language presets)'}")

# Pre-flight: CLI verbs, script paths, Python syntax.
if subprocess.run([PY, os.path.join(REPO_DIR, "check-cli-usage.py")]).returncode != 0:
    sys.exit(1)


# ORDERING CONTRACT for /speckit-implement (issue #25). `specify` resolves a command
# by (priority ASC, id ASC); the highest-precedence `wrap` composes outermost, and
# the nearest `replace` is the base. explicit-task-dependencies (the `replace`
# executor) must sort last, or it swallows the wrappers. Load-bearing numbers:
#   5 worktree-isolation (the cd precedes every write), 7 progress-report,
#   8 implement-prelude-skills, 9 parse-dont-validate (also orders the
#   /speckit-constitution pair), 11 tdd, 20 explicit-task-dependencies.
# Everything else installs at the CLI default of 10. An `X-ios` or `X-go` preset
# takes X's number (preset_priority), so tdd-ios/tdd-go are 11 and
# parse-dont-validate-ios/-go are 9.
PRIORITY = {
    "worktree-isolation": 5,
    "progress-report": 7,
    "implement-prelude-skills": 8,
    "ponytail-plan": 8,  # speckit.plan only: outside library-research (10) and parse-dont-validate (9)
    "parse-dont-validate": 9,
    "tdd": 11,  # Red-Green-Refactor hugs the implementation, inside pdv
    "explicit-task-dependencies": 20,
}

GONE = re.compile(r"not installed|not found|unknown", re.I | re.ASCII)  # JS /i: no ſ→s, K→k folding


def specify(args):
    """`yes | specify <args> 2>&1`: combined output and specify's own exit code."""
    r = subprocess.run(["sh", "-c", 'yes | "$@" 2>&1', "sh", "specify", *args], stdout=subprocess.PIPE)
    out = r.stdout.decode("utf-8", "replace").rstrip("\n")
    return out, (r.returncode if r.returncode >= 0 else 1)


def indent_err(out):
    """Indent specify's output 4 spaces, to stderr."""
    sys.stderr.write("\n".join(f"    {l}" for l in out.split("\n")) + "\n")
    sys.stderr.flush()


# Items this run actually copied, counterparts it removed, and installed items it
# left alone (key -> the flags that select them): the install stamp (issue #146)
# records the source commit for the first, and an unknown one for the last.
stamped = []
unstamped = []
kept = {}
run_flags = [LANGUAGE_FLAGS[lang] for lang in SELECTED]


def install_one(kind, name, src, priority=None):
    prio = [] if priority is None else ["--priority", str(priority)]
    out, rc = specify([kind, "add", "--dev", src, *prio])
    if rc == 0:
        print("  installed")
        stamped.append(f"{kind}s/{name}")
        return True
    if "already installed" not in out:
        print("  FAILED:")
        indent_err(out)
        return False
    if not force:
        # A --dev registration is a stale snapshot with whatever priority it had.
        print("  already installed (stale snapshot; use --force to refresh)")
        kept[f"{kind}s/{name}"] = run_flags
        return True
    out, rc = specify([kind, "remove", name])
    if rc != 0 and not GONE.search(out):
        print("  FAILED during remove:")
        indent_err(out)
        return False
    out, rc = specify([kind, "add", "--dev", src, *prio])
    if rc == 0:
        print("  reinstalled (--force refresh)")
        stamped.append(f"{kind}s/{name}")
        return True
    print("  FAILED during re-add:")
    indent_err(out)
    return False


def remove_counterpart(other):
    """--force only: de-register an unselected member of a language group if it is
    installed, so switching stacks never leaves two wrappers of one command in place.
    A no-op when it is not installed (another member already removed it)."""
    if not os.path.isdir(os.path.join(".specify/presets", other)):
        return True
    out, rc = specify(["preset", "remove", other])
    if rc == 0 or GONE.search(out):
        print(f"  removed {other} (other stack's counterpart)")
        unstamped.append(f"presets/{other}")
        return True
    print(f"  FAILED removing {other}:")
    indent_err(out)
    return False


exit_code = 0
skipped = set()  # presets of unselected stacks: no post-install either
warned = set()  # unselected members already warned about (one warning per preset)
for kind, manifest in KINDS:
    ids = [m["id"] for m in manifests(REPO_DIR, kind, manifest)]
    if kind == "extensions":
        for i in ids:
            print(f"==> extension: {i}")
            if not install_one("extension", i, os.path.join(REPO_DIR, kind, i) + "/"):
                exit_code = 1
        continue
    sel = select_presets(ids, languages)
    install, skip, counterparts = sel["install"], sel["skip"], sel["counterparts"]
    skipped.update(skip)
    # Each unselected language's presets are skipped; all three flags skip nothing.
    if skip:
        print(f"==> skipping presets (stack {'+'.join(SELECTED) or 'none'}): {', '.join(skip)}")
    # A skip never uninstalls: language presets from an earlier --ts/--ios/--go run
    # stay, as the stale snapshot they are, until an install with the flag refreshes
    # them — unless --force removes them below as an unselected group member.
    # Under --force, the members removed below are not "left as is": leave them out.
    doomed = {o for i in install for o in counterparts.get(i, [])} if force else set()
    stale = [i for i in skip if i not in doomed and os.path.isdir(os.path.join(".specify/presets", i))]
    if stale:
        print(f"  note: already installed, left as is and not refreshed: {', '.join(stale)} (pass --ts/--ios/--go to refresh)")
    for i in stale:
        kept[f"presets/{i}"] = [preset_flag(i, ids)]
    for i in install:
        prio = preset_priority(PRIORITY, i)
        print(f"==> preset: {i} (priority {prio})")
        if not install_one("preset", i, os.path.join(REPO_DIR, kind, i) + "/", prio):
            exit_code = 1
        for other in counterparts.get(i, []):
            if force:
                if not remove_counterpart(other):
                    exit_code = 1
            elif other not in warned and os.path.isdir(os.path.join(".specify/presets", other)):
                warned.add(other)
                print(f"  warning: {other} (unselected stack) is also installed; re-run with --force to remove it")

# Harness wiring `specify` cannot do (.claude/settings.json, CLAUDE.md): any item
# may ship scripts/py/post-install.py <project-dir>. Auto-discovered.
for kind, _ in KINDS:
    d = os.path.join(REPO_DIR, kind)
    ids = sorted(n for n in os.listdir(d) if not n.startswith(".") and os.path.isdir(os.path.join(d, n))) if os.path.exists(d) else []
    for i in ids:
        post = os.path.join(d, i, "scripts/py/post-install.py")
        if not os.path.exists(post) or (kind == "presets" and i in skipped):
            continue
        print(f"==> post-install: {i}")
        if subprocess.run([PY, post, PROJECT_DIR]).returncode != 0:
            exit_code = 1

# Command names do not predict script names, and a consumer agent cannot read this
# repo's CLAUDE.md, so the command -> script index is generated into the project.
if subprocess.run([PY, os.path.join(REPO_DIR, "scripts/gen-agent-index.py"), REPO_DIR, PROJECT_DIR]).returncode != 0:
    exit_code = 1


# Install stamp (issue #146): which source commit each item was copied from, so the
# autopilot preflight (install-stamp.py) can say when this project is behind. The
# source is the main checkout, not a worktree that may be gone by the next check,
# with $HOME as `~`: consumers commit `.specify/`.
def git_out(args):
    try:
        r = subprocess.run(["git", "-C", REPO_DIR, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError:
        return None  # no git on PATH: the install itself still worked
    return r.stdout.decode("utf-8", "replace").rstrip("\n") if r.returncode == 0 else None


def read_text(p):
    try:
        with open(p, encoding="utf-8", errors="replace", newline="") as fh:
            return fh.read()
    except OSError:
        return None


commit = git_out(["rev-parse", "HEAD"])
status = git_out(["status", "--porcelain"])
common = git_out(["rev-parse", "--path-format=absolute", "--git-common-dir"])
if commit and status is not None and (stamped or unstamped or kept):
    # Node's basename/dirname: a trailing slash is ignored.
    c = (common or "").rstrip("/")
    source = tildify(os.path.dirname(c) if common and os.path.basename(c) == ".git" else REPO_DIR, node_homedir())
    old = read_text(STAMP)
    prev = parse_stamp(old) if old is not None else None
    nxt = update_stamp(prev, source, {"commit": commit, "dirty": status != "", "flags": run_flags}, stamped, unstamped, kept)
    text = stamp_text(nxt)
    if text != (old or ""):
        with open(f"{STAMP}.tmp", "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(f"{STAMP}.tmp", STAMP)
        unknown = sum(1 for e in nxt["items"].values() if not e["commit"])
        print(
            f"==> {STAMP}: {len(stamped)} item(s) at {commit[:7]}{' (source tree dirty)' if status else ''}"
            f"{f', {unknown} with no recorded commit (--force records them)' if unknown else ''}"
        )


# Core /speckit-plan composes preset templates with Python + PyYAML, and nothing else
# checks for it: setup-plan dies mid-run, and a hand-copied template drops every
# plan-phase preset (issue #129). A warning, not a failure: the install itself worked.
def runs(py, code):
    try:
        return subprocess.run([py, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False  # not on PATH


# So install it, into the user site: Homebrew and other PEP 668 Pythons refuse a plain
# install, and --user never touches the distribution's own site-packages. A pip too old
# for --break-system-packages gets a second try without it.
if not plan_python(os.environ, runs):
    yaml_py = yaml_target(os.environ, runs)
    if yaml_py:
        print(f"\n==> PyYAML missing for {yaml_py}: installing (pip install --user pyyaml)")

        def pip(extra):
            try:
                return subprocess.run([yaml_py, "-m", "pip", "install", "--user", "--quiet", *extra, "pyyaml"]).returncode == 0
            except OSError:
                return False  # no pip: the warning below names the fix

        pip(["--break-system-packages"]) or pip([])

if not plan_python(os.environ, runs):
    print(
        "\nwarning: no Python 3 with PyYAML — /speckit-plan cannot compose preset templates and every plan-phase preset is dropped.\n"
        "  fix: python3 -m pip install pyyaml   (or: uv pip install --system pyyaml; or point SPECKIT_PYTHON_EXECUTABLE at a Python that has it)"
    )

print(f"\nDone. Target: {PROJECT_DIR}")
sys.exit(exit_code)
