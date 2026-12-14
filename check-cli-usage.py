#!/usr/bin/env python3
# Install pre-flight. Exit 1 on any failure (install.py aborts on it).
#   1. every `specify <verb> [<subverb>]` inside a fenced block of a command file
#      exists in the installed CLI (skipped with a warning when specify is absent)
#   2. scripts/check-script-paths.py: declared scripts exist; every script path a
#      command file references resolves and is declared; the core
#      `.specify/scripts/bash/` tree is flat; no bare $CLAUDE_PROJECT_DIR in a bash
#      block (issue #59); no reference to a retired scripts/bash/*.sh or
#      scripts/ts/*.ts of ours, nor to `bun <...>.ts`
#   3. every .py in this repo compiles (a syntax error fails the install)
#
# Usage: ./check-cli-usage.py
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import re
import shutil
import subprocess
import sys
import warnings

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
# No __pycache__/ beside manifest.py (a consumer commits .specify/).
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(REPO_DIR, "scripts"))
from manifest import command_files  # noqa: E402

os.chdir(REPO_DIR)
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def out(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", "replace")


def verbs_of(*args):
    """Command names from a `specify ... --help` Commands panel (rich box drawing)."""
    verbs = []
    in_panel = False
    for line in out(["specify", *args, "--help"]).split("\n"):
        # sed -n '/Commands/,/╰/p': the end pattern is only tested after the start line.
        if not in_panel:
            if "Commands" not in line:
                continue
            in_panel = True
        elif "╰" in line:
            in_panel = False
        m = re.match(r"│ ([a-z][a-z-]*)", line)
        if m:
            verbs.append(m.group(1))
    return verbs


skip_cli = False
if shutil.which("specify") is None:
    print("warn: specify CLI not on PATH — skipping CLI surface check", file=sys.stderr)
    skip_cli = True
top_verbs = [] if skip_cli else verbs_of()
if not skip_cli and not top_verbs:
    print("warn: could not parse `specify --help` — skipping CLI surface check", file=sys.stderr)
    skip_cli = True

files = sorted(command_files("extensions")) + sorted(command_files("presets"))
if not files:
    sys.exit(0)

fail = False

WS = r"[ \t\r\n\f\v]"
INV = re.compile(rf"(^|[^A-Za-z0-9_./-])specify{WS}+[a-z][a-z-]*({WS}+[a-z][a-z-]*)?")
FENCE = re.compile(rf"{WS}*```")


def scan():
    """file, line, verb, subverb for each `specify` invocation inside a ``` fence."""
    in_fence = False  # like the awk it replaces: not reset between files
    for file in files:
        with open(file, encoding="utf-8", errors="replace", newline="") as fh:
            text = fh.read().split("\n")
        if text and text[-1] == "":
            text.pop()
        for i, raw in enumerate(text):
            if FENCE.match(raw):
                in_fence = not in_fence
                continue
            if not in_fence:
                continue
            line = raw
            m = INV.search(line)
            while m:
                line = line[m.end():]
                w = re.split(rf"{WS}+", re.sub(r"^[^s]*", "", m.group(0)))
                yield file, i + 1, (w[1] if len(w) > 1 else ""), (w[2] if len(w) > 2 else "")
                m = INV.search(line)


if not skip_cli:
    sub_cache = {}
    for file, line, verb, sub in scan():
        if not verb:
            continue
        if verb not in top_verbs:
            print(f"{file}:{line}: unknown `specify {verb}` — not a CLI command", file=sys.stderr)
            fail = True
            continue
        if not sub:
            continue
        if verb not in sub_cache:
            sub_cache[verb] = verbs_of(verb)
        subverbs = sub_cache[verb]
        # A verb with no subcommand panel takes free-form args; nothing to check.
        if not subverbs:
            continue
        if sub not in subverbs:
            print(f"{file}:{line}: unknown `specify {verb} {sub}` — valid: {' '.join(subverbs)} ", file=sys.stderr)
            fail = True

sys.stdout.flush()
if subprocess.run([sys.executable, "scripts/check-script-paths.py"]).returncode != 0:
    fail = True


def py_files():
    """Every .py in this checkout, hidden dirs, node_modules and __pycache__ skipped."""
    found = []
    for root, dirs, names in os.walk("."):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__"))
        for n in names:
            if n.endswith(".py"):
                found.append(os.path.join(root, n)[2:])
    return sorted(found)


# Syntax check instead of a typecheck: compile() in memory, so no __pycache__ is
# written into the checkout and nothing beyond the interpreter is needed.
bad = 0
checked = py_files()
for path in checked:
    try:
        with open(path, "rb") as fh:
            src = fh.read()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(src, path, "exec", dont_inherit=True)
    except SyntaxError as e:
        print(f"{path}:{e.lineno}: SyntaxError: {e.msg}", file=sys.stderr)
        bad += 1
    except (OSError, ValueError) as e:
        print(f"{path}: cannot compile: {e}", file=sys.stderr)
        bad += 1
if bad:
    print(f"error: Python syntax check failed ({bad} of {len(checked)} files)", file=sys.stderr)
    fail = True
else:
    print(f"python syntax: ok ({len(checked)} files)")

if fail:
    print("error: pre-flight checks failed", file=sys.stderr)
    sys.exit(1)
print(f"CLI surface check: ok ({len(files)} command files)")
