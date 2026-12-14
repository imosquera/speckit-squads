#!/usr/bin/env python3
# progress-report preset: selftest-progress-report.py
# Drives progress_report.py through every phase/substep transition against a
# throwaway dashboard (AGENT_OS_DASHBOARD and HOME both point into a temp dir,
# so neither ~/Code/agent-os nor the real autopilot log is touched) and checks
# exit codes, stdout/stderr, and the generated card.
#
# Usage: python3 presets/progress-report/scripts/py/selftest-progress-report.py
#   PROGRESS_REPORT_CMD="<cmd> <writer>"  run the cases against another writer
#   SELFTEST_RECORD_DIR=<dir>             also dump each step's normalized
#                                         rc/stdout/stderr/card for diffing
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

WRITER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "progress_report.py")
CMD = os.environ["PROGRESS_REPORT_CMD"].split(" ") if "PROGRESS_REPORT_CMD" in os.environ else [sys.executable, WRITER]
RECORD = os.environ.get("SELFTEST_RECORD_DIR")
WORK = tempfile.mkdtemp(prefix="selftest-progress-report-")
DASH = os.path.join(WORK, "dash")
BRANCHES = os.path.join(DASH, "branches")
HOME = os.path.join(WORK, "home")
os.makedirs(HOME, exist_ok=True)
failures = 0
step = 0


def report(ok: bool, name: str, detail: str) -> None:
    global failures
    if ok:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} — {detail}")
        failures += 1


def norm(s: str) -> str:
    """Everything that legitimately varies between runs is normalized away."""
    s = s.replace(WORK, "<work>")
    s = re.sub(r"^updated: \d{4}-\d\d-\d\d \d\d:\d\d$", "updated: <stamp>", s, count=1, flags=re.M)
    s = re.sub(r"progress_report\.(py|ts)", "progress_report", s)
    return re.sub(r"(--items-json is not valid JSON:).*", r"\1 <detail>", s, count=1)


def read(path: str) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def run(args: list, branch: str = "feat/my-cool_feature", slug: str = "feat-my-cool_feature") -> dict:
    global step
    full = args if "--branch" in args or any(a.startswith("--branch=") for a in args) else [*args, "--branch", branch]
    p = subprocess.run([*CMD, *full], cwd=WORK, env={**os.environ, "HOME": HOME, "AGENT_OS_DASHBOARD": DASH},
                       capture_output=True, encoding="utf-8", errors="replace")
    card_path = os.path.join(BRANCHES, slug + ".yaml")
    card = read(card_path) if os.path.exists(card_path) else ""
    r = {"code": p.returncode, "out": norm(p.stdout), "err": norm(p.stderr), "card": norm(card)}
    if RECORD:
        os.makedirs(RECORD, exist_ok=True)
        step += 1
        with open(os.path.join(RECORD, f"{step:02d}.txt"), "w", encoding="utf-8", newline="") as f:
            f.write(f"$ {' '.join(full)}\nrc={r['code']}\n--- stdout\n{r['out']}--- stderr\n{r['err']}--- card\n{r['card']}")
    return r


def sig(card: str) -> str:
    """"specify:done plan:active ... | code:done arch:active ..." from a card."""
    def get(k: str, indent: str) -> str:
        m = re.search(f"^{indent}{k}:\\n    status: (\\w+)", card, re.M)
        return m.group(1) if m else "?"
    phases = " ".join(f"{p}:{get(p, '  ')}" for p in ["specify", "plan", "tasks", "implement", "review"])
    m = re.search(r"    substeps:\n((?:      \w+: \w+\n)+)", card)
    ss = m.group(1) if m else ""
    subs = " ".join(line.strip().replace(": ", ":", 1) for line in ss.strip().split("\n"))
    return f"{phases} | {subs}"


def P(s: str) -> str:
    out = f"specify:{s[0]} plan:{s[1]} tasks:{s[2]} implement:{s[3]} review:{s[4]}"
    for a, b in ((":d", ":done"), (":a", ":active"), (":p", ":pending"), (":b", ":blocked")):
        out = out.replace(a, b)
    return out


def Sx(s: str) -> str:
    names = {"d": "done", "a": "active", "p": "pending", "b": "blocked", "s": "skipped"}
    keys = ["code", "arch", "comments", "tests", "errors", "types", "simplify", "pr"]
    return " ".join(f"{k}:{names.get(s[i] if i < len(s) else 'p')}" for i, k in enumerate(keys))


WROTE = "progress_report: {v} -> <work>/dash/branches/feat-my-cool_feature.yaml\n"


def expect(name: str, args: list, code: int = 0, phases: "str | None" = None, subs: "str | None" = None,
           out: "str | None" = None, err: "str | re.Pattern | None" = None, card: "list | None" = None) -> None:
    r = run(args)
    problems = []
    if r["code"] != code:
        problems.append(f"rc {r['code']} != {code}")
    if out is not None and r["out"] != out:
        problems.append(f"stdout {json.dumps(r['out'])}")
    if code == 0 and out is None and r["out"] != WROTE.replace("{v}", args[0] if args else ""):
        problems.append(f"stdout {json.dumps(r['out'])}")
    if err is None:
        err_bad = r["err"] != ""
    elif isinstance(err, str):
        err_bad = r["err"] != err
    else:
        err_bad = not err.search(r["err"])
    if err_bad:
        problems.append(f"stderr {json.dumps(r['err'])}")
    if phases:
        got = sig(r["card"])
        expected = f"{P(phases)} | {Sx(subs or 'pppppppp')}"
        if got != expected:
            problems.append(f"card\n    got  {got}\n    want {expected}")
    for rx in card or []:
        if not re.search(rx, r["card"], re.M):
            problems.append(f"card lacks {rx}")
    report(not problems, name, "; ".join(problems))


# ------------------------------------------------------------------ cases ----
expect("no dashboard is a no-op", ["enter", "specify"],
       out="progress_report: no dashboard at <work>/dash/branches — skipping (not an error)\n")
report(not os.path.exists(BRANCHES), "no dashboard: nothing created", "branches/ was created")
os.makedirs(BRANCHES, exist_ok=True)

FIRST_CARD = """branch: feat/my-cool_feature
title: My Cool Feature
spec: my-cool_feature
updated: <stamp>
note: ""

phases:
  specify:
    status: active
    summary: ""
    description: ""
  plan:
    status: pending
    summary: ""
    description: ""
  tasks:
    status: pending
    summary: ""
  implement:
    status: pending
    summary: ""
  review:
    status: pending
    summary: ""
    substeps:
      code: pending
      arch: pending
      comments: pending
      tests: pending
      errors: pending
      types: pending
      simplify: pending
      pr: pending
"""
r = run(["enter", "specify"])
report(r["code"] == 0 and r["card"] == FIRST_CARD, "enter specify: exact fresh card", json.dumps(r["card"]))

expect("done specify with quoting, items and detail", [
    "done", "specify",
    "--summary", 'N reqs "quoted" \\back  spaced\nnewline',
    "--description", "Shape — ünïcode",
    "--items-json", '[{"id":"US1","title":"As a \\"user\\" I can","status":"done"},{"title":"no id","description":"d  x","status":"weird"},{"id":0,"title":true},"skip",{"id":"US3"}]',
], phases="dpppp", card=[
    r'^    summary: "N reqs \\"quoted\\" \\\\back spaced newline"$',
    r'^    description: "Shape — ünïcode"$',
    r'^      - id: US1\n        title: "As a \\"user\\" I can"\n        status: done$',
    r'^      - title: "no id"\n        description: "d x"\n        status: pending$',
    r'^      - title: "True"\n        status: pending$',
    r'^      - id: US3\n        title: ""\n        status: pending$',
])
expect("enter plan keeps specify items", ["enter", "plan"], phases="dappp", card=[r"id: US1"])
expect("done plan", ["done", "plan", "--summary", "arch"], phases="ddppp")
expect("enter tasks", ["enter", "tasks"], phases="ddapp")
expect("done tasks with items", ["done", "tasks", "--summary", "tasks", "--items-json", '[{"id":"T001","title":"a"},{"id":"T002","title":"b","status":"pending"}]'], phases="dddpp", card=[r"id: T002"])
expect("enter implement", ["enter", "implement", "--summary", "0/2"], phases="dddap")
expect("set implement touches no status", ["set", "implement", "--items-json", '[{"id":"T001","title":"a","status":"done"},{"id":"T002","title":"b","status":"active"}]'], phases="dddap")
expect("done implement adds description", ["done", "implement", "--summary", "shipped", "--description", "impl desc"], phases="ddddp", card=[r'^  implement:\n    status: done\n    summary: "shipped"\n    description: "impl desc"$'])
expect("enter review", ["enter", "review"], phases="dddda")
expect("substep code=active", ["substep", "code=active"], phases="dddda", subs="a")
expect("substep code=done arch=active", ["substep", "code=done", "arch=active"], phases="dddda", subs="da")
expect("unknown substep is a hard exit", ["substep", "bogus=done"],
       code=1, out="", err="error: unknown substep 'bogus' (want: code, arch, comments, tests, errors, types, simplify, pr)\n")
expect("substep without = is a hard exit", ["substep", "noeq"], code=1, out="", err="error: substep needs k=v, got 'noeq'\n")
expect("invalid substep status is a hard exit and writes nothing", ["substep", "tests=done", "comments=weird"],
       code=1, out="", err="error: unknown substep status 'weird' for 'comments' (want: done, active, pending, blocked, skipped)\n")
expect("substep tests=done; --note", ["substep", "tests=done", "--note", "a note"],
       phases="dddda", subs="dapd", card=[r'^note: "a note"$'])
expect("done review", ["done", "review", "--summary", "pass"], phases="ddddd", subs="dapd")
expect("substep after done leaves review done", ["substep", "pr=done"], phases="ddddd", subs="dapdpppd")
# issue #123: a pass that never ran is `skipped`, not `done` and not `pending`
expect("substep skipped is accepted and rendered as skipped", ["substep", "errors=skipped", "types=skipped"],
       phases="ddddd", subs="dapdsspd", card=[r"^      errors: skipped\n      types: skipped$"])
expect("skipped survives a rewrite", ["set", "review", "--summary", "pass"], phases="ddddd", subs="dapdsspd")
for bad in ["skiped", "skip", "SKIPPED", ""]:
    expect(f"misspelled substep status '{bad}' is a hard exit", ["substep", f"types={bad}"],
           code=1, out="", err=f"error: unknown substep status '{bad}' for 'types' (want: done, active, pending, blocked, skipped)\n")
expect("skipped is substep-only: an item reads pending", ["set", "review", "--items-json", '[{"title":"i","status":"skipped"}]'],
       phases="ddddd", subs="dapdsspd", card=[r'^      - title: "i"\n        status: pending$'])
expect("block plan", ["block", "plan", "--reason", 'gate "x"'], phases="dbddd", subs="dapdsspd",
       card=[r'^note: "gate \\"x\\""$', r'^  plan:\n    status: blocked\n    summary: "gate \\"x\\""$'])
expect("block without reason", ["block", "tasks"], phases="dbbdd", subs="dapdsspd", card=[r'^note: "blocked"$'])
expect("done-all with meta options; skipped stays skipped", ["done-all", "--title", "My Title", "--spec", "my-spec", "--issue", "https://github.com/o/r/issues/4", "--session", "sess 1"],
       phases="ddddd", subs="ddddssdd",
       card=[r'^title: My Title\nspec: my-spec\nissue: https://github.com/o/r/issues/4\nsession: "sess 1"\n'])
expect("unknown phase is a hard exit", ["enter", "badphase"], code=1, out="", err="error: unknown phase 'badphase' (want: specify, plan, tasks, implement, review)\n")
expect("phase verb without a phase", ["enter"], code=1, out="", err="error: 'enter' needs a phase name\n")
expect("non-list --items-json is ignored", ["set", "review", "--items-json", '{"a":1}'], phases="ddddd", subs="ddddssdd")
expect("invalid --items-json is a hard exit", ["set", "review", "--items-json", "not json"], code=1, out="", err="error: --items-json is not valid JSON: <detail>\n")
expect("set review items render before substeps", ["set", "review", "--items-json", '[{"title":"r"}]'], card=[r'^    items:\n      - title: "r"\n        status: pending\n    substeps:$'])
expect("unknown verb is a usage error", ["bogusverb"], code=2, out="", err=re.compile(r"error: argument verb: invalid choice: 'bogusverb'"))
expect("option missing its value", ["enter", "plan", "--summary"], code=2, out="", err=re.compile(r"error: argument --summary: expected one argument"))
expect("prefix and = options", ["set", "plan", "--summ", "prefix opt", "--not=eqnote"], card=[r'^note: "eqnote"$', r'^  plan:\n    status: done\n    summary: "prefix opt"$'])

# slugify / humanize
r = run(["enter", "plan"], "weird//Br@nch!!name--x", "weird-Br-nch-name-x")
report(r["code"] == 0 and bool(re.search(r"^title: Br@Nch!!Name X$", r["card"], re.M)) and bool(re.search(r"^spec: Br-nch-name-x$", r["card"], re.M)),
       "odd branch slug/title", r["card"] or r["out"] + r["err"])
r = run(["enter", "plan"], "///", "branch")
report(r["code"] == 0 and bool(re.search(r"^branch: ///\ntitle: ///\nspec: branch$", r["card"], re.M)), "all-slash branch falls back", r["card"] or r["out"] + r["err"])

# legacy .md card, hand-mangled so the YAML parser rejects it and the line reader runs
with open(os.path.join(BRANCHES, "legacy.md"), "w", encoding="utf-8", newline="") as f:
    f.write('branch: legacy\ntitle: "Legacy T"\nphases:\n  plan:\n    status: done\n    summary: "old \\"s\\""\n    items:\n      - id: X1\n        title: "t"\n        status: active\n  review:\n    status: pending\n    substeps:\n      code: skipped\n      arch: weird\n\tbad: [\n')
r = run(["enter", "tasks"], "legacy", "legacy")
report(
    r["code"] == 0 and not os.path.exists(os.path.join(BRANCHES, "legacy.md")) and bool(re.search(r"^title: Legacy T$", r["card"], re.M))
    and bool(re.search(r'^    summary: "old \\"s\\""\n    description: ""\n    items:\n      - id: X1\n        title: "t"\n        status: active$', r["card"], re.M))
    # the line reader keeps `skipped` and stays lenient: an unknown status reads pending
    and bool(re.search(r"^      code: skipped\n      arch: pending$", r["card"], re.M)),
    "legacy .md migrates via the line reader", r["card"] or r["out"] + r["err"])

# hand-edited cards a YAML parser reads in full: each must survive a `set` round trip
# with nothing dropped (the expected text is what the TS writer produced from it).
HAND_HEAD = "branch: hand\ntitle: Hand\nphases:\n"
HAND_TAIL = """  implement:
    status: pending
    summary: ""
  review:
    status: pending
    summary: ""
    substeps:
      code: pending
      arch: pending
      comments: pending
      tests: pending
      errors: pending
      types: pending
      simplify: pending
      pr: pending
"""
HAND_OUT_HEAD = 'branch: hand\ntitle: Hand\nspec: hand\nupdated: <stamp>\nnote: ""\n\nphases:\n'
HAND_CASES = [
    ("flow-mapping sequence item is kept",
     "  specify:\n    status: done\n    items:\n      - {id: US1, title: t, status: done}\n",
     '  specify:\n    status: done\n    summary: ""\n    description: ""\n    items:\n      - id: US1\n        title: "t"\n        status: done\n'
     '  plan:\n    status: pending\n    summary: ""\n    description: ""\n  tasks:\n    status: pending\n    summary: ""\n'),
    ("multi-line quoted scalars fold (double, single, escaped break)",
     "  plan:\n    status: active\n    summary: \"a long summary\n      that wraps\"\n    description: 'single\n      quoted'\n"
     "  tasks:\n    status: pending\n    summary: \"esc\\\n      aped\"\n",
     '  specify:\n    status: pending\n    summary: ""\n    description: ""\n'
     '  plan:\n    status: active\n    summary: "a long summary that wraps"\n    description: "single quoted"\n'
     '  tasks:\n    status: pending\n    summary: "escaped"\n'),
    ("value on the line after its key",
     '  plan:\n    status: done\n    summary:\n      "s on its own line"\n',
     '  specify:\n    status: pending\n    summary: ""\n    description: ""\n'
     '  plan:\n    status: done\n    summary: "s on its own line"\n    description: ""\n  tasks:\n    status: pending\n    summary: ""\n'),
]
for name, body, want in HAND_CASES:
    with open(os.path.join(BRANCHES, "hand.yaml"), "w", encoding="utf-8", newline="") as f:
        f.write(HAND_HEAD + body)
    r = run(["set", "plan"], "hand", "hand")
    expected = HAND_OUT_HEAD + want + HAND_TAIL
    report(r["code"] == 0 and r["card"] == expected, f"hand-edited card: {name}", json.dumps(r["card"]))

# ~ in --dashboard expands against $HOME
os.makedirs(os.path.join(HOME, "dash2", "branches"), exist_ok=True)
r = run(["enter", "plan", "--dashboard", "~/dash2"])
report(r["code"] == 0 and os.path.exists(os.path.join(HOME, "dash2", "branches", "feat-my-cool_feature.yaml")), "~ expands in --dashboard", r["out"] + r["err"])
report("SKIP no dashboard" in read(os.path.join(HOME, "Library/Logs/speckit-autopilot.log")), "log written under $HOME", "no SKIP line")

shutil.rmtree(WORK, ignore_errors=True)
print(f"\n{failures} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
