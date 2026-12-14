#!/usr/bin/env python3
"""Git extension: seed-graph.py — build a fresh worktree's knowledge graph.

Untracked graph -> graphify-out/ goes in info/exclude so a rebuild is never committed.
Tracked graph   -> left visible; earlier runs that hid it are healed.
No graph tracked and none in the main checkout -> skipped (the project keeps none).
Best effort: every path exits 0 (a missing tool is a warning, never a failed caller).

Usage: seed-graph.py <worktree-path>     Env: SPECKIT_SKIP_GRAPH=1 skips entirely
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))


def say(s: str) -> None:
    print(f"[specify] seed-graph: {s}", file=sys.stderr)


def read_lines(p: str):
    try:
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            return f.read().split("\n")
    except OSError:
        return None


def main() -> int:
    wt = sys.argv[1] if len(sys.argv) > 1 else ""

    def git(*args: str) -> str:
        r = subprocess.run(["git", "-C", wt, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", errors="replace")) if r.returncode == 0 else ""

    if not wt or not os.path.isdir(wt):
        say(f"no such worktree '{wt}'; skipping graph build")
        return 0
    if os.environ.get("SPECKIT_SKIP_GRAPH") == "1":
        say("SPECKIT_SKIP_GRAPH=1; skipping graph build")
        return 0
    if not shutil.which("graphify"):
        say("graphify not on PATH; skipping graph build")
        return 0

    # Only where the project keeps a graph: tracked at HEAD, or present in the main checkout (#118).
    m = re.match(r"worktree ([^\n\r  ]*)", git("worktree", "list", "--porcelain").split("\n")[0])
    main_checkout = m.group(1) if m else ""
    if not git("ls-files", "--", "graphify-out") and not os.path.isdir(f"{main_checkout}/graphify-out"):
        say("project keeps no graph; skipping graph build")
        return 0

    # ---- graphify-out and git (before the rebuild writes anything)
    common_rel = git("rev-parse", "--git-common-dir") if shutil.which("git") else ""
    if common_rel:
        common = os.path.normpath(os.path.join(os.path.abspath(wt), common_rel))
        exclude = f"{common}/info/exclude"

        def has_stanza() -> bool:
            return "graphify-out/" in (read_lines(exclude) or [])

        if not git("ls-files", "--", "graphify-out"):
            try:
                os.makedirs(f"{common}/info", exist_ok=True)
                if not has_stanza():
                    with open(exclude, "a", encoding="utf-8", newline="") as f:
                        f.write(
                            "\n# Local knowledge graph — rebuilt per worktree, not tracked by this repo.\n"
                            "# Excluded so a rebuild is never committed by accident.\ngraphify-out/\n"
                        )
            except OSError:
                pass
        else:
            # Heal: remove our own stanza, and skip-worktree bits in THIS worktree's index.
            if has_stanza():
                sys.stderr.flush()
                subprocess.run([sys.executable, f"{HERE}/unexclude-graph.py", exclude], stdout=sys.stderr.fileno())
            skipped = [l[2:] for l in git("ls-files", "-v", "--", "graphify-out").split("\n") if l.startswith("S ")]
            if skipped:
                r = subprocess.run(
                    ["git", "-C", wt, "update-index", "--no-skip-worktree", "--", *skipped],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if r.returncode != 0:
                    say("could not clear skip-worktree on tracked graphify-out files")
            say("graphify-out/ is tracked here — left tracked and visible (no exclude, no skip-worktree)")
            if git("ls-files", "--", "graphify-out/.graphify_root"):
                say("WARNING: graphify-out/.graphify_root is committed. It holds an absolute")
                print("  checkout path that graphify's post-commit/post-checkout hooks rebuild, so every checkout", file=sys.stderr)
                print("  rebuilds whichever worktree last committed it. Fix: `git rm --cached graphify-out/.graphify_root`", file=sys.stderr)
                print("  and add graphify-out/.graphify_root to .gitignore (graphify rewrites it on every build and", file=sys.stderr)
                print("  falls back to the checkout root when it is absent).", file=sys.stderr)

    say(f"building knowledge graph for {wt} ...")
    r = subprocess.run(["graphify", "update", wt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if r.returncode == 0:
        say(f"graph ready at {wt}/graphify-out")
    else:
        say(f"'graphify update {wt}' failed; run it by hand before navigating")
    return 0


if __name__ == "__main__":
    sys.exit(main())
