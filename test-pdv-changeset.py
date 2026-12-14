#!/usr/bin/env python3
"""Check for parse_dont_validate.py's change-set handling:
  1. the scan anchors at the git worktree root, even from a subdirectory;
  2. --new-only subtracts findings that already reproduce on the base ref;
  3. a scan that examined ZERO files never exits like a clean pass (issue #50):
     bad flag, empty path, non-repo cwd and empty change set each exit non-zero,
     and the scanner helper refuses a job it cannot use;
  4. vendored `.specify/` tooling is never reported as the project's findings;
  5. the tree-sitter TypeScript scanner reports exact rule/line findings, needs no
     `typescript` in the project, rejects syntax errors, and a many-file job
     matches a serial scan (issue #115).
Usage: python3 test-pdv-changeset.py   (exit 0 pass, 1 fail)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(ROOT, "presets/parse-dont-validate/scripts/py/parse_dont_validate.py")
TS_HELPER = os.path.join(ROOT, "presets/parse-dont-validate/scripts/py/pdv_ts_scan.py")
TMP = tempfile.mkdtemp(prefix="test-pdv-changeset-")
TSR = tempfile.mkdtemp(prefix="test-pdv-tsr-")
fail = 0


def indent(s: str) -> str:
    return "\n".join(f"       {l}" for l in s.rstrip("\n").split("\n"))


def bad(msg: str, extra: str | None = None) -> None:
    global fail
    print(f"  FAIL {msg}")
    if extra is not None:
        print(indent(extra))
    fail = 1


def check(name: str, want: int, got: int, extra: str) -> None:
    if want == got:
        print(f"  ok   {name}")
    else:
        bad(f"{name} (expected exit {want}, got {got})", extra)


def run(cmd: list[str], cwd: str = TMP, stdin: str | None = None,
        env: dict[str, str] | None = None) -> tuple[str, int]:
    """Run a command; stdout and stderr together, as `2>&1` gave the bash test."""
    p = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})},
                       input=stdin.encode() if stdin is not None else None,
                       stdin=subprocess.DEVNULL if stdin is None else None,
                       capture_output=True, check=False)
    return p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace"), p.returncode


# Python is scanned only with PDV_PYTHON=1 (TypeScript only for now); these
# fixtures mix both, so they opt in. The default is checked on its own below.
def pdv(args: list[str], cwd: str = TMP) -> tuple[str, int]:
    return run([sys.executable, SCRIPT, *args], cwd, None, {"PDV_PYTHON": "1"})


def pdv_default(args: list[str], cwd: str = TMP) -> tuple[str, int]:
    return run([sys.executable, SCRIPT, *args], cwd, None, {"PDV_PYTHON": ""})


def git(*args: str) -> None:
    out, st = run(["git", *args])
    if st != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{out}")


def write(rel: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.join(TMP, rel)), exist_ok=True)
    with open(os.path.join(TMP, rel), "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        return fh.read()


def main() -> int:
    git("init", "-q", "-b", "main", ".")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    # pre-existing finding on main
    write("pkg/old.py", "from typing import Any\ndef handle(x: Any) -> None: ...\n")
    git("add", "-A")
    git("commit", "-qm", "base")

    git("checkout", "-qb", "feature")
    # new finding, committed, in a subdirectory
    write("functions/src/new.py", "from typing import Any\ndef added(y: Any) -> None: ...\n")
    # and a new finding touching the pre-existing file
    with open(os.path.join(TMP, "pkg/old.py"), "a", encoding="utf-8") as fh:
        fh.write("def later(z: Any) -> None: ...\n")
    # Spec Kit's installed tooling is vendored, never the project's findings
    write(".specify/presets/x/scripts/ts/tool.ts", "export const v: any = 1;\n")
    git("add", "-A")
    git("commit", "-qm", "work")

    print("test-pdv-changeset")
    fn = os.path.join(TMP, "functions")

    out, st = pdv(["scan", "--base", "main"], fn)
    check("scan from a subdirectory sees the whole change set", 1, st, out)
    for f in ("functions/src/new.py", "pkg/old.py"):
        if f not in out:
            bad(f"missing {f} in scan output", out)
    if ".specify/" in out:
        bad("scan reported vendored .specify/ tooling")

    out, st = pdv(["scan", "--base", "main", "--new-only"], fn)
    check("--new-only still fails on findings this branch added", 1, st, out)
    if "def added" not in out:
        bad("--new-only dropped a new finding")
    if "def handle" in out:
        bad("--new-only kept a pre-existing finding")
    if "def later" not in out:
        bad("--new-only dropped a new finding in a pre-existing file")
    if "ignored 1 pre-existing" not in out:
        bad("no pre-existing count reported", out)

    # a branch that only shifts a pre-existing finding down: still reported by
    # scan, still clean under --new-only (fingerprints ignore line numbers).
    git("checkout", "-q", "main")
    git("checkout", "-qb", "shuffle")
    old = read(os.path.join(TMP, "pkg/old.py"))
    with open(os.path.join(TMP, "pkg/old.py"), "w", encoding="utf-8", newline="") as fh:
        fh.write("# a comment\n" + old.rstrip("\n"))
    git("commit", "-qam", "shuffle")
    out, st = pdv(["scan", "--base", "main"])
    check("plain scan reports the shifted pre-existing finding", 1, st, out)
    out, st = pdv(["scan", "--base", "main", "--new-only"])
    check("--new-only is clean when the branch only moved existing code", 0, st, out)

    # --- a scan that examined nothing is never a clean pass (issue #50)
    git("checkout", "-q", "main")
    git("checkout", "-qb", "empty")
    write("docs/readme.md", "hello\n")
    git("add", "-A")
    git("commit", "-qm", "docs")

    out, st = pdv(["scan", "--base", "main", "--nwe-only"])
    check("a typo'd flag is a usage error, not a clean scan", 2, st, out)
    if "unknown option" not in out:
        bad("typo'd flag not named")

    out, st = pdv(["scan", "--base"])
    check("--base with no ref is a usage error", 2, st, out)

    # `--base --new-only` used to consume the flag as the ref and exit 4.
    out, st = pdv(["scan", "--base", "--new-only"])
    check("--base followed by another option is a usage error", 2, st, out)
    if "needs a ref argument" not in out:
        bad("--base misuse not named", out)

    # an option is quoted the way Python's repr() quoted it, with no escaping
    # beyond backslashes and the quote: a tab stays a tab.
    out, st = pdv(["scan", "--x\ty"])
    check("an odd option is a usage error", 2, st, out)
    if "unknown option '--x\ty'." not in out:
        bad("the option is not quoted as the original driver quoted it", out)

    out, st = pdv(["scan", "--base=", "--new-only"])
    check("--base= with an empty ref is a usage error", 2, st, out)

    out, st = pdv(["scan", "nosuchfile.ts"])
    check("paths that resolve to nothing are a hard error", 3, st, out)

    out, st = pdv(["scan"], "/")
    check("no change set outside a git worktree is a hard error", 3, st, out)

    out, st = pdv(["scan", "--base", "main"])
    check("an empty change set exits 4, not 0", 4, st, out)
    if "not a clean scan" not in out:
        bad("empty change set not called out", out)

    out, st = run([sys.executable, TS_HELPER, "some/file.ts"], TMP, "")
    check("the scanner helper refuses file arguments", 2, st, out)
    if "[]" in out:
        bad("helper printed an empty findings list")
    out, st = run([sys.executable, TS_HELPER], TMP, "")
    check("the scanner helper refuses an empty job", 2, st, out)
    out, st = run([sys.executable, TS_HELPER], TMP, '{"files":[]}')
    check("the scanner helper refuses a zero-file job", 2, st, out)

    # --- the Python scanner (a tokenizer, not stdlib `ast`) keeps ast's rules
    # Each expected `<line>:<rule>` is what the retired stdlib-`ast` scanner reported.
    # Strings, comments, f-string literals and lambda params in defaults must not
    # trip it; an f-string *expression* must.
    print("Python scanner")
    pyf = os.path.join(TMP, "pyfix")
    os.makedirs(pyf, exist_ok=True)
    with open(os.path.join(pyf, "svc.py"), "w", encoding="utf-8") as fh:
        fh.write('''from typing import Any, cast
x: Any = 1
s: "Any" = "cast(int, y) json.loads(z)"  # Any cast(
def f(a: Any, cb=lambda p, q: Any, *r: typing.Any) -> bool: ...
def is_ok(v) -> (bool):
    return cast(int, v)
async def validate_it(v) -> bool: ...
def is_opt(v) -> Optional[bool]: ...
d = json.loads(raw); e = a.json.loads(raw)
g = (
    obj
    .cast(1)
)
h = f"{json.loads(raw)!r:>4} {{json.loads(no)}}"
if True: w: Any = 0
def cast(x): ...
k = cast(str, x)  # parse-dont-validate: allow PDV004 (boundary)
''')
    shutil.copyfile(os.path.join(pyf, "svc.py"), os.path.join(pyf, "user_schema.py"))
    wants = [
        ("svc.py", "2:PDV001 4:PDV001 5:PDV003 6:PDV004 7:PDV003 9:PDV002 11:PDV004 14:PDV002 15:PDV001"),
        ("user_schema.py", "2:PDV001 4:PDV001 5:PDV003 7:PDV003 15:PDV001"),
    ]
    for f, want in wants:
        got = " ".join(f"{m.group(1)}:{m.group(2)}" for l in pdv(["scan", f], pyf)[0].split("\n")
                       if (m := re.match(r"^[^ ]+\.py:([0-9]+): (PDV[0-9]+)", l)))
        if got == want:
            print(f"  ok   {f} findings match ast's rule/line set")
        else:
            bad(f"{f} findings", f"want: {want}\ngot:  {got}")
    with open(os.path.join(pyf, "bad.py"), "w", encoding="utf-8") as fh:
        fh.write("def broken(:\n  x = (1, 2\n")
    out, st = pdv(["scan", "bad.py"], pyf)
    check("unparseable Python is a scan failure, not a clean file", 3, st, out)
    if "cannot parse Python source" not in out:
        bad("parse failure not named")

    # By default (no PDV_PYTHON) Python is skipped, not scanned: a .py-only scan
    # examines nothing (exit 3 for given paths), and a mixed one sees only the .ts.
    out, st = pdv_default(["scan", "svc.py"], pyf)
    check("Python is skipped by default", 3, st, out)
    with open(os.path.join(pyf, "mixed.ts"), "w", encoding="utf-8") as fh:
        fh.write("export const a: any = 1;\n")
    out, st = pdv_default(["scan", "svc.py", "bad.py", "mixed.ts"], pyf)
    check("a mixed scan by default reports only the TypeScript", 1, st, out)
    if not re.search(r"mixed\.ts:1: PDV001", out) or "svc.py" in out:
        bad("default scan did not skip Python", out)

    # --- the prompt's exit contract is internally consistent
    # Every place that states the exit contract must carry the verified exit-4
    # carve-out, or a docs-only run cannot satisfy all instructions at once.
    cmd_lines = read(os.path.join(ROOT, "presets/parse-dont-validate/commands/speckit.implement.md")).split("\n")

    def has(pattern: str, flags: int = 0) -> bool:
        return any(re.search(pattern, l, flags) for l in cmd_lines)

    def cmd_rule(name: str, pattern: str) -> None:
        if has(pattern, re.IGNORECASE):
            print(f"  ok   {name}")
        else:
            bad(f"{name} (no line matching /{pattern}/ in speckit.implement.md)")

    if has(r"Re-run `scan --new-only` until it exits zero\."):
        bad("the rerun loop still demands exit zero with no exit-4 carve-out")
    else:
        print("  ok   the rerun loop admits the verified exit-4 case")
    cmd_rule("the rerun loop names exit 4", "exits zero, or exits .4.")
    cmd_rule("the failure policy names the exit-4 exception", "exit-.4. exception")
    if has(r"^- Whether the parse-don.t-validate scan ran and that it exited zero\.$"):
        bad("the completion report still requires reporting a zero exit only")
    else:
        print("  ok   the completion report admits the verified exit-4 case")

    # The TypeScript scanner parses with a pinned tree-sitter (issue #115): it
    # never resolves `typescript` from the scanned project, so TS 7, TS 5 or none
    # all scan alike. tree-sitter comes from the machine cache (filled on first
    # use), never from the project.
    print("TypeScript scanner")

    def ts_job(files: list[tuple[str, bool]]) -> str:
        return json.dumps({"files": [{"path": p, "isParser": ip} for p, ip in files]},
                          separators=(",", ":"))

    def ts_scan(files: list[tuple[str, bool]], cwd: str = TSR):
        """Run the helper on a job; the parsed findings, or None with the raw output."""
        p = subprocess.run([sys.executable, TS_HELPER], cwd=cwd, input=ts_job(files).encode(),
                           capture_output=True, check=False)
        out, err, st = p.stdout.decode(), p.stderr.decode(), p.returncode
        findings = None
        if st == 0:
            try:
                findings = json.loads(out)["findings"]
            except (ValueError, KeyError, TypeError):
                pass  # reported by caller
        return findings, st, out + err

    def line_rules(fs: list[dict], path: str) -> str:
        return " ".join(f"{f['line']}:{f['rule']}" for f in fs if f["path"] == path)

    ts_fixture = """export const a: any = 1;
const b = foo as any;
const c: Array<any> = [];
const d = JSON.parse(raw);
const e = JSON.parse(raw) as unknown;
const f: unknown = JSON.parse(raw);
function isEmail(v: string): boolean { return v.includes("@"); }
class K {
  isOk(): boolean { return true; }
  #isHidden(): boolean { return true; }
  'isQuoted'(): boolean { return true; }
  get isReady(): boolean { return true; }
  isCount(): number { return 1; }
  check(): boolean { return true; }
}
const o = { isThing(): boolean { return true; }, get isGot(): boolean { return true; } };
const isArrow = (v: unknown): boolean => v !== null;
function isOver(a: string): boolean;
function isOver(a: unknown): boolean { return true; }
const em = raw as Email;
const em2 = <Email>raw;
const el = node as HTMLElement;
const rec = raw as Record<string, unknown>;
const z = 1;\r\nconst y: any = 2;\u2028const w: any = 3;
"""
    ts_want_common = "1:PDV001 2:PDV001 3:PDV001 4:PDV002 7:PDV003 9:PDV003 16:PDV003 17:PDV003 18:PDV003 19:PDV003"
    ts_tail = "25:PDV001 26:PDV001"

    def write_ts(rel: str, text: str | bytes) -> None:
        os.makedirs(os.path.dirname(os.path.join(TSR, rel)), exist_ok=True)
        with open(os.path.join(TSR, rel), "wb") as fh:
            fh.write(text.encode() if isinstance(text, str) else text)

    write_ts("a.ts", ts_fixture)
    write_ts("schema.ts", ts_fixture)
    write_ts("view.tsx", """export const C = (p: any) => <div>{p.x}</div>;
const v = p as Email;
const isOn = (x: number): boolean => x > 0;
const el = <span title="as Email">{(p as HTMLElement).id}</span>;
""")
    ts_files = [("a.ts", False), ("schema.ts", True), ("view.tsx", False)]
    ts_wants = [
        ("a.ts", f"{ts_want_common} 20:PDV004 21:PDV004 {ts_tail}"),
        ("schema.ts", f"{ts_want_common} {ts_tail}"),
        ("view.tsx", "1:PDV001 2:PDV004 3:PDV003"),
    ]

    def expect_fixture(label: str, cwd: str) -> None:
        findings, st, out = ts_scan(ts_files, cwd)
        if findings is None:
            bad(f"{label}: scan did not succeed (exit {st})", out)
            return
        for f, want in ts_wants:
            got = line_rules(findings, f)
            if got == want:
                print(f"  ok   {label}: {f} findings match")
            else:
                bad(f"{label}: {f} findings", f"want: {want}\ngot:  {got}")

    # No `typescript` anywhere in the scanned project.
    expect_fixture("no typescript installed", TSR)
    # A TS 7 install ships no JS compiler API; the scanner must not care.
    write_ts("node_modules/typescript/package.json",
             '{"name":"typescript","version":"7.0.2","main":"index.js"}\n')
    write_ts("node_modules/typescript/index.js", 'module.exports = { version: "7.0.2" };\n')
    expect_fixture("fake TS 7 installed", TSR)

    write_ts("broken.ts", "export const = ;\nfunction (\n")
    out, st = run([sys.executable, TS_HELPER], TSR, ts_job([("a.ts", False), ("broken.ts", False)]))
    check("a TypeScript syntax error is a scan failure, not a clean file", 3, st, out)
    if not re.search(r"cannot parse", out):
        bad("the syntax error is not reported as 'cannot parse'", out)
    if '"findings"' in out:
        bad("a job with an unparseable file still printed findings", out)

    # Type-parameter variance is legal on a class, interface or type alias only;
    # on a function it stays a syntax error.
    write_ts("variance_ok.ts", "class C<in out T> {}\nconst K = class<out T> {};\n"
                               "interface I<out T> {}\ntype A<in T> = T;\n")
    findings, st, out = ts_scan([("variance_ok.ts", False)])
    check("variance on a class, interface and type alias scans", 0, st, out)
    for i, src in enumerate(["function g<out T>(): void {}\n", "const h = <in T,>(x: T) => x;\n",
                             "class M { m<in T>(): void {} }\n"]):
        write_ts(f"variance_bad{i}.ts", src)
        findings, st, out = ts_scan([(f"variance_bad{i}.ts", False)])
        check(f"variance on a function is a syntax error ({src.strip()})", 3, st, out)

    # Identifiers are compared by name, with \u escapes decoded.
    bs = "\\"
    write_ts("escapes.ts", f"const a = JSON.p{bs}u0061rse(s);\nconst b = x as Str{bs}u0069ng;\n"
                           f"const c = {bs}u{{4A}}SON.parse(s);\n")
    findings, st, out = ts_scan([("escapes.ts", False)])
    if findings is None:
        bad(f"escaped identifiers: scan did not succeed (exit {st})", out)
    elif line_rules(findings, "escapes.ts") == "1:PDV002 3:PDV002":
        print("  ok   escaped identifiers are compared by name")
    else:
        bad("escaped identifiers", f"want: 1:PDV002 3:PDV002\ngot:  {line_rules(findings, 'escapes.ts')}")
    write_ts("escaped_kw.ts", f"let q = x as {bs}u0061ny;\n")
    findings, st, out = ts_scan([("escaped_kw.ts", False)])
    check("an escaped keyword type is a syntax error", 3, st, out)

    # Valid TypeScript the parser must not reject.
    for i, src in enumerate(["class C { static accessor z = 2; }\n", "class C { abstract = 1; }\n",
                             f"type A = `a{bs}${{b}}`;\n", "let satisfies = 2;\n",
                             'import defer * as ns from "m";\n', 'import source s from "m";\n']):
        write_ts(f"valid{i}.ts", src)
        findings, st, out = ts_scan([(f"valid{i}.ts", False)])
        check(f"valid TypeScript scans ({src.strip()})", 0, st, out)

    # A many-file job must equal a serial scan, file by file, in job order.
    big = 150
    view = open(os.path.join(TSR, "view.tsx"), "rb").read()
    big_files: list[tuple[str, bool]] = []
    for i in range(big):
        rel = f"big/f{i:03d}.{'tsx' if i % 3 == 2 else 'ts'}"
        write_ts(rel, view if i % 3 == 2 else ts_fixture)
        big_files.append((rel, i % 5 == 0))
    whole, st, out = ts_scan(big_files)
    if whole is None:
        bad(f"{big}-file job did not succeed (exit {st})", out)
    else:
        serial: list[dict] = []
        serial_ok = True
        for f in big_files:
            r, st1, out1 = ts_scan([f])
            if r is None:
                bad(f"single-file scan of {f[0]} did not succeed", out1)
                serial_ok = False
                break
            serial.extend(r)
        if serial_ok:
            if whole == serial and serial:
                print(f"  ok   a {big}-file job matches {big} single-file jobs "
                      f"({len(serial)} findings, same order)")
            else:
                bad(f"{big}-file job differs from single-file jobs",
                    f"whole:  {len(whole)} findings\nserial: {len(serial)} findings")

    print("test-pdv-changeset: PASS" if fail == 0 else "test-pdv-changeset: FAIL")
    return fail


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(TSR, ignore_errors=True)
    sys.exit(code)
