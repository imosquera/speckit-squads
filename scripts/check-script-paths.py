#!/usr/bin/env python3
"""Script-path check, run by check-cli-usage.py from the repo root (paths are
cwd-relative). See the numbered rules in check-cli-usage.py. Every script this
repo ships is `scripts/py/*.py` run with python3; any reference to a
`scripts/bash/*.sh` or `scripts/ts/*.ts` of ours, to `bun <...>.ts`, or to
`bun "$VAR"`, fails.
Core Spec Kit's own flat `scripts/bash/` (CORE_BASH) is upstream and allowed.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import glob
import os
import re
import sys

# No __pycache__/ beside manifest.py (a consumer commits .specify/).
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from manifest import KINDS, command_files, manifests, scripts_block  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

problems = []
declared = {}

# Core Spec Kit's scripts (`.specify/scripts/bash/`, or bare `scripts/bash/` in a
# preset's frontmatter). Not ours, so not ported.
CORE_BASH = {"check-prerequisites.sh", "common.sh", "create-new-feature.sh", "setup-plan.sh", "setup-tasks.sh"}
BASH_RETIRED = "bash is retired here; use scripts/py/<name>.py run with python3"
TS_RETIRED = "TypeScript/bun is retired here; use scripts/py/<name>.py run with python3"

# A `scripts/ts/*.ts` of ours (with any `bun ` and path prefix it carries), any
# `bun <...>.ts` call, or bun running a script held in a shell variable
# (`bun "$SCRIPT"`: the variable always names one of ours). One match per
# reference, so `bun scripts/ts/x.ts` reports once.
TS_REF = re.compile(
    r"(?:\bbun\s+\"?)?[A-Za-z0-9_./${}-]*scripts/ts/[A-Za-z0-9_./-]*\.ts\b"
    r"|\bbun\s+[^\s`'\"]*\.ts\b"
    r"|\bbun\s+\"?\$\{?[A-Za-z_][A-Za-z0-9_]*\}?\"?(?![\w/])"
)


def is_file(p):
    return os.path.isfile(p)


def read(path):
    # readFileSync(p, "utf8"): bad bytes are U+FFFD, never a crash.
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        return fh.read()


def lines(path):
    """File lines as Python's universal-newline iteration sees them."""
    out = re.split(r"\r\n|\r|\n", read(path))
    if out and out[-1] == "":
        out.pop()
    return out


def ts_refs(where, line):
    for m in TS_REF.finditer(line):
        problems.append(f"{where}: references {m.group(0)} — {TS_RETIRED}")


for kind, manifest in KINDS:
    for e in manifests("", kind, manifest):
        path, oid = e["path"], e["id"]
        text = read(path)
        block = scripts_block(text)
        files = set(m.group(1) for m in re.finditer(r"^\s*file:\s*[\"']?([^\"'\s]+)", block, re.M))
        declared[f"{kind}/{oid}"] = files
        # specify >=1.2 rejects any other name and lists the extension as Corrupted.
        for m in re.finditer(r"^\s*- name:\s*[\"']?([^\"'\s]+)", block, re.M):
            if not re.fullmatch(r"[a-z0-9-]+", m.group(1)):
                problems.append(f'{path}: script name "{m.group(1)}" must match ^[a-z0-9-]+$ (drop the extension: the file: path carries it)')
        for f in sorted(files):
            if f.endswith(".sh"):
                problems.append(f"{path}: declares a bash script: {f} — {BASH_RETIRED}")
            elif f.endswith(".ts"):
                problems.append(f"{path}: declares a TypeScript script: {f} — {TS_RETIRED}")
            elif not is_file(os.path.join(kind, oid, f)):
                problems.append(f"{path}: declared script does not exist: {f}")
        # Anywhere else in the manifest (hooks, comments): one report per reference,
        # skipping the `file:` lines already reported above.
        for i, line in enumerate(lines(path)):
            if re.match(r"\s*file:", line):
                continue
            ts_refs(f"{path}:{i + 1}", line)

REF = re.compile(
    r"\.specify/(extensions|presets)/([A-Za-z0-9_-]+)/(scripts/[A-Za-z0-9_./-]+)"
    r"|\.specify/scripts/(bash|powershell|python)/([A-Za-z0-9_./-]+)"
)

cmd_files = sorted(command_files("extensions") + command_files("presets"))
for cf in cmd_files:
    for i, line in enumerate(lines(cf)):
        lineno = i + 1
        for m in REF.finditer(line):
            whole, kind, oid, rel, tree, tail = m.group(0), *m.groups()
            if rel and (rel.endswith(".sh") or rel.endswith(".ts")):
                continue  # the bash / TypeScript rules below report it
            if kind and oid and rel:
                decl = declared.get(f"{kind}/{oid}")
                if not is_file(os.path.join(kind, oid, rel)):
                    problems.append(f"{cf}:{lineno}: path does not exist: {whole}")
                elif decl is None:
                    problems.append(f"{cf}:{lineno}: unknown {kind[:-1]} id '{oid}'")
                elif rel not in decl:
                    problems.append(
                        f"{cf}:{lineno}: {rel} is not declared in {kind}/{oid}/"
                        f"{'extension.yml' if kind == 'extensions' else 'preset.yml'} "
                        f"(add it under provides.scripts)"
                    )
                elif rel.endswith(".py") and "sys.version_info < (3, 11)" not in read(os.path.join(kind, oid, rel)):
                    # A python3 older than 3.11 (macOS ships 3.9) must refuse, not crash
                    # with an exit code its caller reads as a verdict.
                    problems.append(f"{cf}:{lineno}: {kind}/{oid}/{rel} has no Python 3.11 guard — copy the one in scripts/jev.py")
            elif tree and tail and "/" in tail:
                # Core tree: flat by construction. A subdirectory here is the
                # `.specify/scripts/bash/<extension-id>/` mistake.
                problems.append(
                    f"{cf}:{lineno}: `.specify/scripts/{tree}/` is the FLAT core "
                    f"tree — it has no '{tail.split('/')[0]}/' subdirectory. Extension "
                    f"scripts live at .specify/extensions/<id>/scripts/{tree}/"
                )

# Any scripts/bash/*.sh reference is ours (and retired) unless it names a core
# script, either in the flat core tree or bare (a frontmatter `sh:` line).
BASH_REF = re.compile(r"scripts/bash/([A-Za-z0-9_./-]*\.sh)\b")
# Frontmatter `sh:`/`ps:` value, optionally run via python3 (or the retired bun);
# relative to the item root.
FM_SCRIPT = re.compile(r"\s*(?:sh|ps):\s*(?:(?:python3|bun)\s+)?(scripts/[A-Za-z0-9_./-]+)")
for cf in cmd_files:
    kind, oid = cf.split("/")[:2]
    allr = lines(cf)
    fm_end = -1
    if allr and allr[0].strip() == "---":
        fm_end = next((i for i, l in enumerate(allr) if i > 0 and l.strip() == "---"), -1)
    for i, line in enumerate(allr):
        for m in BASH_REF.finditer(line):
            name = m.group(1)
            before = line[: m.start()]
            core = name in CORE_BASH and (before.endswith(".specify/") or not re.search(r"[A-Za-z0-9_./$}-]$", before))
            if not core:
                problems.append(f"{cf}:{i + 1}: references bash script {m.group(0)} — {BASH_RETIRED}")
        ts_refs(f"{cf}:{i + 1}", line)
        fm = FM_SCRIPT.match(line) if i < fm_end else None
        rel = fm.group(1) if fm else None
        if not rel or rel.endswith(".sh") or rel.endswith(".ps1") or rel.endswith(".ts"):
            continue  # bash / TypeScript covered above; ps1 is core
        if not is_file(os.path.join(kind, oid, rel)):
            problems.append(f"{cf}:{i + 1}: frontmatter script does not exist: {kind}/{oid}/{rel}")
        elif rel not in declared.get(f"{kind}/{oid}", set()):
            problems.append(
                f"{cf}:{i + 1}: {rel} is not declared in {kind}/{oid}/"
                f"{'extension.yml' if kind == 'extensions' else 'preset.yml'} (add it under provides.scripts)"
            )

BARE_CPD = re.compile(r"\$(?:CLAUDE_PROJECT_DIR\b|\{CLAUDE_PROJECT_DIR\})")
for cf in cmd_files:
    in_bash = False
    for i, line in enumerate(lines(cf)):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_bash = stripped[3:].strip() == "bash" if not in_bash else False
            continue
        if in_bash and BARE_CPD.search(line):
            problems.append(
                f"{cf}:{i + 1}: bare $CLAUDE_PROJECT_DIR in a bash block — it is empty "
                f"in an interactive session (issue #59). Use "
                'PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}" '
                f"in this block and reference $PROJECT_DIR"
            )

# Each item that asks Jev ships its own copy of scripts/jev.py (items install
# independently); a copy that drifts from the canonical one is a second place
# for a question to change unreviewed.
copies = sorted(glob.glob("extensions/*/scripts/py/jev.py") + glob.glob("presets/*/scripts/py/jev.py"))
try:
    with open("scripts/jev.py", "rb") as fh:
        jev = fh.read()
except OSError:
    jev = None
    if copies:
        problems.append("scripts/jev.py: canonical Jev helper is missing")
if jev is not None:
    for copy in copies:
        with open(copy, "rb") as fh:
            if fh.read() != jev:
                problems.append(f"{copy}: differs from scripts/jev.py — cp scripts/jev.py {copy}")

for p in problems:
    print(p, file=sys.stderr)
if problems:
    print("error: command files reference script paths that do not resolve", file=sys.stderr)
    sys.exit(1)
total = sum(len(v) for v in declared.values())
print(f"script path check: ok ({total} declared scripts, {len(cmd_files)} command files)")
