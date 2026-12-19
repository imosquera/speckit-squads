#!/usr/bin/env python3
# Do the files this issue asks us to change live in the repo this run is bound to?
# Usage: check-target-repo.py [--repo-root <dir>] <path>...
#        check-target-repo.py [--repo-root <dir>] --kind
# Prints INSIDE:/FOREIGN:/OUTSIDE: per target, then (iOS and Go repos only) the repo's
# iOS target and Go modules, then a verdict the skill reads:
#   KIND: workspace|project|package <relpath>   (omitted when there is none, so a
#                                                web/Node/Python repo's output is unchanged)
#   KIND: go <relpath to go.mod> [GOWORK=off]   (one line per Go module, any depth;
#                                                GOWORK=off: under a go.work that doesn't `use` it)
#   OK: N target(s) inside <repo>           exit 0
#   BLOCKED: N of N target(s) not in <repo>  exit 1   (usage/env errors: exit 2)
# Repo identity is the git COMMON dir, not the toplevel: autopilot runs in a
# worktree, whose toplevel differs from the main repo's (issue #34).
#
# `--kind` prints only the KIND lines, or `KIND: none` (exit 0 when an iOS target or
# a Go module was found, 1 for `none`), which is how the skill picks `xcodebuild
# -workspace`/`-project` vs `swift build`/`swift test` for its iOS gates and adds
# `go vet ./... && go test ./...` in each Go module's directory — or, on `none`,
# keeps only the web/Node/Python gates. A mixed repo gets one line per stack: the
# iOS line first (at most one), then every go.mod, shallowest first. iOS
# preference: an .xcworkspace (it carries the SPM/CocoaPods wiring) over an
# .xcodeproj over a Package.swift; shallowest first, then by name. Bundles are not descended into, so the .xcworkspace every
# .xcodeproj embeds never counts, and build/vendor dirs are skipped, as is Go's
# `testdata/` (a go.mod there is a fixture the go tool ignores).
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import shutil
import subprocess
import sys
import unicodedata

# bun writes UTF-8 whatever the locale; never crash on an unencodable character.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

RESOLVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resolve-path.py")


def git(d, *args):
    r = subprocess.run(["git", "-C", d, *args], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return r.returncode == 0, r.stdout.rstrip("\n")


def repo_id(d):
    return git(d, "rev-parse", "--path-format=absolute", "--git-common-dir")[1]


def toplevel(d, fallback):
    ok, out = git(d, "rev-parse", "--show-toplevel")
    return out if ok else fallback


SKIP_DIRS = {".git", ".build", ".swiftpm", "build", "DerivedData", "Pods", "Carthage", "node_modules", "vendor", "testdata"}
RANK = {"workspace": 0, "project": 1, "package": 2}


# The name tiebreak orders paths the way a locale-aware comparison does (ICU's
# root collation, which the TypeScript `localeCompare` used): letters compare
# case- and accent-blind first, then by accent, then lowercase before uppercase;
# punctuation sorts before digits, digits before letters.
_PUNCT = " _-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$"


def _name_key(path):
    prim, sec, ter = [], [], []
    for ch in path:
        base = unicodedata.normalize("NFD", ch)
        b = base[0]
        if b.isalpha():
            prim.append((3, b.casefold()))
        elif b.isdigit():
            prim.append((2, b))
        elif b in _PUNCT:
            prim.append((0, _PUNCT.index(b)))
        else:
            prim.append((1, ord(b)))
        sec.append(base[1:])
        ter.append(0 if b == b.lower() else 1)
    return prim, sec, ter


GO_SKIP = {"vendor", "testdata", "node_modules"}


def go_use_dirs(work):
    """The module dirs a go.work's `use` directives name, normalized relative to its dir."""
    try:
        text = open(work, encoding="utf-8", errors="replace").read()
    except OSError:
        return set()
    dirs, block = set(), False
    for line in text.splitlines():
        line = line.split("//", 1)[0].strip()
        if block:
            if line == ")":
                block = False
            elif line:
                dirs.add(os.path.normpath(line.strip('"')))
        elif line == "use (":
            block = True
        elif line.startswith("use "):
            dirs.add(os.path.normpath(line[4:].strip().strip('"')))
    return dirs


def go_modules(root):
    """[(relpath of go.mod, gowork_off)] for every go.mod git knows about (tracked or
    untracked-not-ignored), at any depth. Not the depth-3 walk: Go monorepos nest
    deeper (services/<team>/<svc>), and install-deps sees the same list. A module
    under a go.work that does not `use` it fails `go vet ./...` in workspace mode
    ("directory prefix . does not contain modules listed in go.work"), so it is
    marked to run with GOWORK=off."""
    ok, out = git(root, "-c", "core.quotePath=false", "ls-files", "--cached", "--others",
                  "--exclude-standard", "--", "go.mod", "*/go.mod", "go.work", "*/go.work")
    if not ok:
        return []
    paths = sorted({p for p in out.split("\n") if p and not GO_SKIP & set(p.split("/")[:-1])})
    works = [os.path.dirname(p) for p in paths if p.endswith("go.work")]
    mods = []
    for p in (p for p in paths if p.endswith("go.mod")):
        d = os.path.dirname(p)
        governing = max((w for w in works if w == "" or d == w or d.startswith(w + "/")), key=len, default=None)
        off = governing is not None and os.path.relpath(d or ".", governing or ".") not in go_use_dirs(
            os.path.join(root, governing, "go.work"))
        mods.append((p, off))
    mods.sort(key=lambda m: (m[0].count("/"), _name_key(m[0])))
    return mods


def detect_kinds(root, max_depth=3):
    """(the repo's iOS target or None, [(go.mod relpath, gowork_off)]); iOS searched to depth 3."""
    found = []

    def walk(d, depth):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            p = os.path.join(d, e.name)
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                if e.name.endswith(".xcworkspace"):
                    found.append(("workspace", p, depth))
                elif e.name.endswith(".xcodeproj"):
                    found.append(("project", p, depth))
                elif depth < max_depth and e.name not in SKIP_DIRS and not e.name.startswith("."):
                    walk(p, depth + 1)
            elif e.name == "Package.swift":
                found.append(("package", p, depth))

    walk(root, 0)
    found.sort(key=lambda f: (RANK[f[0]], f[2], _name_key(f[1])))
    ios = (found[0][0], os.path.relpath(found[0][1], root)) if found else None
    return ios, go_modules(root)


def kind_lines(root):
    """One KIND line per stack found (iOS first, then each Go module); [] for none."""
    ios, gomods = detect_kinds(root)
    return ([f"KIND: {ios[0]} {ios[1]}"] if ios else []) + [f"KIND: go {g}{' GOWORK=off' if off else ''}" for g, off in gomods]


def main():
    args = sys.argv[1:]
    repo_root = ""
    while args and args[0] == "--repo-root":
        if len(args) < 2 or not args[1]:
            sys.stderr.write("[autopilot] Error: --repo-root needs a path\n")
            sys.exit(1)
        repo_root = args[1]
        args = args[2:]

    if args and args[0] == "--kind":
        d = repo_root or os.getcwd()
        lines = kind_lines(toplevel(d, d))
        print("\n".join(lines) if lines else "KIND: none")
        sys.exit(0 if lines else 1)

    if not args:
        sys.stderr.write("[autopilot] Usage: check-target-repo.py [--repo-root <dir>] <path>... | --kind\n")
        sys.exit(2)
    if not shutil.which("git"):
        sys.stderr.write("[autopilot] Error: git not found\n")
        sys.exit(2)

    ours_dir = repo_root or os.getcwd()
    ours = repo_id(ours_dir)
    if not ours:
        sys.stderr.write(f"[autopilot] Error: {ours_dir} is not inside a git repository\n")
        sys.exit(2)
    ours_name = toplevel(ours_dir, ours_dir)

    bad = 0
    for target in args:
        # resolve-path.py: ~ and symlinks resolved; a not-yet-existing file maps to its
        # deepest existing ancestor, the directory it would be created in.
        r = subprocess.run([sys.executable, RESOLVE, target], stdout=subprocess.PIPE,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            sys.exit(r.returncode if r.returncode > 0 else 1)
        real = r.stdout.rstrip("\n")
        probe = real if os.path.isdir(real) else os.path.dirname(real)

        theirs = repo_id(probe)
        if not theirs:
            print(f"OUTSIDE: {target} → no git repo", flush=True)
            bad += 1
        elif theirs == ours:
            print(f"INSIDE: {target} → {ours_name}", flush=True)
        else:
            print(f"FOREIGN: {target} → {toplevel(probe, theirs)}", flush=True)
            bad += 1

    # Only iOS/Go targets are reported here; `KIND: none` would just be noise ahead of the
    # verdict for a web repo. The verdict stays the last line and alone sets the exit code.
    for line in kind_lines(ours_name):
        print(line)

    if bad == 0:
        print(f"OK: {len(args)} target(s) inside {ours_name}")
        sys.exit(0)
    print(f"BLOCKED: {bad} of {len(args)} target(s) not in {ours_name}")
    sys.exit(1)


main()
