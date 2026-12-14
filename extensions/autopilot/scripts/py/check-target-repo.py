#!/usr/bin/env python3
# Do the files this issue asks us to change live in the repo this run is bound to?
# Usage: check-target-repo.py [--repo-root <dir>] <path>...
#        check-target-repo.py [--repo-root <dir>] --kind
# Prints INSIDE:/FOREIGN:/OUTSIDE: per target, then (iOS repos only) the repo's iOS
# target, then a verdict the skill reads:
#   KIND: workspace|project|package <relpath>   (omitted when there is none, so a
#                                                web/Node/Python repo's output is unchanged)
#   OK: N target(s) inside <repo>           exit 0
#   BLOCKED: N of N target(s) not in <repo>  exit 1   (usage/env errors: exit 2)
# Repo identity is the git COMMON dir, not the toplevel: autopilot runs in a
# worktree, whose toplevel differs from the main repo's (issue #34).
#
# `--kind` prints only the KIND line, `KIND: none` included (exit 0 when an iOS
# target was found, 1 for `none`), which is how the skill picks `xcodebuild
# -workspace`/`-project` vs `swift build`/`swift test` for its gates — or, on `none`,
# keeps the web/Node/Python gates. Preference: an .xcworkspace (it carries the
# SPM/CocoaPods wiring) over an .xcodeproj over a Package.swift; shallowest first,
# then by name. Bundles are not descended into, so the .xcworkspace every
# .xcodeproj embeds never counts, and build/vendor dirs are skipped.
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


SKIP_DIRS = {".git", ".build", ".swiftpm", "build", "DerivedData", "Pods", "Carthage", "node_modules", "vendor"}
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


def detect_kind(root, max_depth=3):
    """The repo's iOS target, searched to depth 3 below `root`."""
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
    if not found:
        return None
    kind, path, _ = found[0]
    return kind, os.path.relpath(path, root)


def kind_line(k):
    return f"KIND: {k[0]} {k[1]}" if k else "KIND: none"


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
        k = detect_kind(toplevel(d, d))
        print(kind_line(k))
        sys.exit(0 if k else 1)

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

    # Only an iOS target is reported here; `KIND: none` would just be noise ahead of the
    # verdict for a web repo. The verdict stays the last line and alone sets the exit code.
    kind = detect_kind(ours_name)
    if kind:
        print(kind_line(kind))

    if bad == 0:
        print(f"OK: {len(args)} target(s) inside {ours_name}")
        sys.exit(0)
    print(f"BLOCKED: {bad} of {len(args)} target(s) not in {ours_name}")
    sys.exit(1)


main()
