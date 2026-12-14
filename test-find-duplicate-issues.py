#!/usr/bin/env python3
# Check the git extension's duplicate-issue scan (find-duplicate-issues.py):
# one search per distinctive token, scoring, and that it reads gh's output the
# way JSON.parse / JS regexes would. A fake `gh` first on PATH; nothing is sent.
#
# Usage: python3 test-find-duplicate-issues.py

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
FIND = os.path.join(HERE, "extensions/git/scripts/py/find-duplicate-issues.py")
TMP = tempfile.mkdtemp(prefix="test-find-duplicate-issues-")
atexit.register(shutil.rmtree, TMP, True)
fail = 0

os.mkdir(f"{TMP}/bin")
with open(f"{TMP}/bin/gh", "w", encoding="utf-8") as f:
    f.write(f"""#!{sys.executable}
import json, os, sys
a = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as f:
    f.write(json.dumps(a) + "\\n")
if a[:2] != ["issue", "list"]:
    sys.exit(1)
tok = a[a.index("--search") + 1].split(" ")[0]
raw = os.environ.get("GH_RAW")
if raw is not None:
    print(raw)
    sys.exit(0)
with open(os.environ["GH_DATA"]) as f:
    print(json.dumps(json.load(f).get(tok, [])))
""")
os.chmod(f"{TMP}/bin/gh", 0o755)
DATA = f"{TMP}/data.json"
LOG = f"{TMP}/log"


def issue(n: int, title: str, updated: str = "2026-01-02T00:00:00Z", state: str = "OPEN", labels=None) -> dict:
    return {"number": n, "title": title, "state": state, "labels": labels or [], "updatedAt": updated, "url": f"u{n}"}


with open(DATA, "w") as f:
    json.dump(
        {
            "saved": [issue(5, "Saved search broken", labels=[{"name": "bug"}]), issue(7, "Other thing")],
            "searches": [issue(5, "Saved search broken", labels=[{"name": "bug"}, {"name": "p1"}]), issue(9, "Saved searches list", "2026-02-02T00:00:00Z", "CLOSED")],
        },
        f,
    )


def check(what: str, want, got) -> None:
    global fail
    if want == got:
        print(f"  ok: {what}")
    else:
        print(f"  FAIL: {what} — expected {want!r}, got {got!r}", file=sys.stderr)
        fail = 1


def run(*args: str, env: dict | None = None):
    if os.path.exists(LOG):
        os.remove(LOG)
    e = {**os.environ, "PATH": f"{TMP}/bin:{os.environ.get('PATH', '')}", "GH_LOG": LOG, "GH_DATA": DATA, **(env or {})}
    r = subprocess.run([sys.executable, FIND, *args], env=e, capture_output=True, cwd=TMP)
    with open(LOG if os.path.exists(LOG) else os.devnull, encoding="utf-8", errors="replace") as f:
        calls = [json.loads(line) for line in f if line.strip()]
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"), calls


print("1. one search per distinctive token, best candidate first")
rc, out, err, calls = run("--title", "123: frontend(mock): the saved searches", "--min-score", "1")
check("exit code", 0, rc)
check("searches", ["searches in:title,body", "saved in:title,body"], [c[c.index("--search") + 1] for c in calls])
rows = [line.split("\t") for line in out.rstrip("\n").split("\n")]
check("ranking (score, then newest)", [["3", "9"], ["3", "5"], ["1", "7"]], [r[:2] for r in rows])
check("row cells", ["3", "5", "open", "bug,p1", "2026-01-02", "Saved search broken", "u5"], rows[1])
check("decorations stripped", True, 'for "the saved searches"' in err)

print("2. --exclude and --limit")
rc, out, err, calls = run("--title", "saved searches", "--min-score", "1", "--exclude", "#5", "--limit", "1")
check("exit code", 0, rc)
check("only #9", ["3\t9"], [line[:3] for line in out.rstrip("\n").split("\n")])

print("3. a NaN in gh's JSON is unparseable, as JSON.parse has it: no candidates, exit 0")
rc, out, err, calls = run("--title", "saved searches", "--min-score", "1", env={"GH_RAW": '[{"number":NaN,"title":"Saved","state":"OPEN","labels":[],"updatedAt":"x","url":"u"}]'})
check("exit code", 0, rc)
check("stdout empty", "", out)
check("no traceback", False, "Traceback" in err)
check("summary", True, "no similar issues" in err)

print("4. the layer-prefix strip is ASCII-only case-insensitive (JS /i): KELVIN SIGN is not k")
rc, out, err, calls = run("--title", "bacKend: saved searches", "--min-score", "1")
check("exit code", 0, rc)
check("prefix kept", True, 'for "bacKend: saved searches"' in err)
rc, out, err, calls = run("--title", "BACKEND: saved searches", "--min-score", "1")
check("ASCII prefix still stripped", True, 'for "saved searches"' in err)

print("5. nothing distinctive -> no search at all")
rc, out, err, calls = run("--title", "the a of")
check("exit code", 0, rc)
check("no gh call", [], calls)

if fail == 0:
    print("all cases passed")
else:
    print("FAILURES", file=sys.stderr)
sys.exit(fail)
