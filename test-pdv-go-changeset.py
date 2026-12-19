#!/usr/bin/env python3
"""Check for parse_dont_validate.py, the Go parse-don't-validate gate:
  1. the scan anchors at the git worktree root, even from a subdirectory;
  2. --new-only subtracts findings that already reproduce on the base ref;
  3. a scan that examined ZERO files never exits like a clean pass (issue #50):
     bad flag, empty path, non-repo cwd and empty change set each exit non-zero;
  4. vendored `.specify/`, `vendor/`, `testdata/` and `_test.go` files are never
     reported as the project's;
  5. the Go scanner reports exact rule/line findings for every rule, ignores
     comments and string/raw-string/rune literals, skips type-parameter lists
     and constraint elements, honours waivers, parser modules (package or file
     name) and generated files, and fails loudly on source it cannot lex;
  6. no Go toolchain is needed: the scan runs with `go` off PATH.
Usage: python3 test-pdv-go-changeset.py   (exit 0 pass, 1 fail)
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.abspath(__file__))
PRESET = os.path.join(ROOT, "presets/parse-dont-validate-go")
SCRIPT = os.path.join(PRESET, "scripts/py/parse_dont_validate.py")
TMP = tempfile.mkdtemp(prefix="test-pdv-go-changeset-")
GOF = tempfile.mkdtemp(prefix="test-pdv-go-")
NOGO = tempfile.mkdtemp(prefix="test-pdv-nogo-")


@atexit.register
def _cleanup() -> None:
    for d in (TMP, GOF, NOGO):
        shutil.rmtree(d, ignore_errors=True)


fail = 0


def indent(s: str) -> str:
    return "\n".join(f"       {l}" for l in re.sub(r"\n+$", "", s).split("\n"))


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


def run(cmd: list[str], cwd: str = TMP, env: dict | None = None) -> tuple[str, int]:
    """Run a command; stdout and stderr together."""
    p = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, env=env)
    out = p.stdout.decode("utf-8", errors="replace") + p.stderr.decode("utf-8", errors="replace")
    return out, p.returncode


def pdv(args: list[str], cwd: str = TMP, env: dict | None = None) -> tuple[str, int]:
    return run([sys.executable, SCRIPT, *args], cwd, env)


def git(*args: str) -> None:
    out, st = run(["git", *args])
    if st != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{out}")


def write(rel: str, text: str, base: str = TMP) -> None:
    dest = os.path.join(base, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        return fh.read()


git("init", "-q", "-b", "main", ".")
git("config", "user.email", "t@t")
git("config", "user.name", "t")
# pre-existing finding on main
write("pkg/old.go", "package pkg\n\nfunc Handle(x any) {}\n")
git("add", "-A")
git("commit", "-qm", "base")

git("checkout", "-qb", "feature")
# new finding, committed, in a subdirectory
write("cmd/app/new.go", "package main\n\nfunc Added(y any) {}\n")
# and a new finding touching the pre-existing file
with open(os.path.join(TMP, "pkg/old.go"), "a", encoding="utf-8", newline="") as fh:
    fh.write("func Later(z any) {}\n")
# vendored / fixture / test code is never the project's finding
write(".specify/presets/x/tool.go", "package x\n\nvar V any\n")
write("vendor/lib/lib.go", "package lib\n\nvar V any\n")
write("pkg/testdata/fixture.go", "package fixture\n\nvar V any\n")
write("pkg/old_test.go", "package pkg\n\nvar V any\n")
git("add", "-A")
git("commit", "-qm", "work")

print("test-pdv-go-changeset")
SUB = os.path.join(TMP, "cmd")

out, st = pdv(["scan", "--base", "main"], SUB)
check("scan from a subdirectory sees the whole change set", 1, st, out)
for f in ["cmd/app/new.go", "pkg/old.go"]:
    if f not in out:
        bad(f"missing {f} in scan output", out)
for skipped in [".specify/", "vendor/", "testdata/", "_test.go"]:
    if skipped in out:
        bad(f"scan reported {skipped} code", out)

out, st = pdv(["scan", "--base", "main", "--new-only"], SUB)
check("--new-only still fails on findings this branch added", 1, st, out)
if "func Added" not in out:
    bad("--new-only dropped a new finding", out)
if "func Handle" in out:
    bad("--new-only kept a pre-existing finding", out)
if "func Later" not in out:
    bad("--new-only dropped a new finding in a pre-existing file", out)
if "ignored 1 pre-existing" not in out:
    bad("no pre-existing count reported", out)

# a branch that only shifts a pre-existing finding down: still reported by
# scan, still clean under --new-only (fingerprints ignore line numbers).
git("checkout", "-q", "main")
git("checkout", "-qb", "shuffle")
write("pkg/old.go", "package pkg\n\n// a comment\nfunc Handle(x any) {}\n")
git("commit", "-qam", "shuffle")
out, st = pdv(["scan", "--base", "main"])
check("plain scan reports the shifted pre-existing finding", 1, st, out)
out, st = pdv(["scan", "--base", "main", "--new-only"])
check("--new-only is clean when the branch only moved existing code", 0, st, out)

# --- a scan that examined nothing is never a clean pass (issue #50)
git("checkout", "-q", "main")
git("checkout", "-qb", "empty")
write("docs/readme.md", "hello\n")
write("tools/gen.ts", "export const a: any = 1;\n")
write("App/View.swift", "let v: Any = 1\n")
write("pkg/only_test.go", "package pkg\n\nvar W any\n")
git("add", "-A")
git("commit", "-qm", "docs")

out, st = pdv(["scan", "--base", "main", "--nwe-only"])
check("a typo'd flag is a usage error, not a clean scan", 2, st, out)
if "unknown option" not in out:
    bad("typo'd flag not named", out)

out, st = pdv(["scan", "--base"])
check("--base with no ref is a usage error", 2, st, out)

out, st = pdv(["scan", "--base", "--new-only"])
check("--base followed by another option is a usage error", 2, st, out)
if "needs a ref argument" not in out:
    bad("--base misuse not named", out)

out, st = pdv(["scan", "--base=", "--new-only"])
check("--base= with an empty ref is a usage error", 2, st, out)

out, st = pdv(["scan", "nosuch.go"])
check("paths that resolve to nothing are a hard error", 3, st, out)

out, st = pdv(["scan", "tools/gen.ts", "App/View.swift"])
check("TypeScript and Swift paths are not scanned (other gates own them)", 3, st, out)

out, st = pdv(["scan", "pkg/only_test.go"])
check("a _test.go path is never scanned", 3, st, out)

out, st = pdv(["scan"], "/")
check("no change set outside a git worktree is a hard error", 3, st, out)

out, st = pdv(["scan", "--base", "main"])
check("a change set with no Go (only TS, Swift, _test.go) exits 4, not 0", 4, st, out)
if "not a clean scan" not in out:
    bad("empty change set not called out", out)

# no Go toolchain needed: the scanner is pure Python
out, st = pdv(["scan", "pkg/old.go"], env={**os.environ, "PATH": NOGO})
check("the scan runs with no `go` on PATH", 1, st, out)
if "PDV001" not in out:
    bad("no finding without go on PATH", out)

# --- the Go scanner: one case per rule, exact rule/line set
print("Go scanner")
GO_FIXTURE = '''package svc

import (
\t"encoding/json"
\t"encoding/xml"
\tyml "gopkg.in/yaml.v3"
\tk8syaml "sigs.k8s.io/yaml"
)

// comment: var a any; json.Unmarshal(x); v := x.(T); /* "
type Box[T any] struct {
\tV    T
\tX    any
\tBag  map[string]interface{}
\tFn   func(x any) error
}

type Payload = interface{}
type Shape interface{ Area() float64 }
type Number interface{ ~int | ~float64 }

var cache map[string]any

func Map[K comparable, V any](m map[K]V) []V { return nil }

func Handle(p any) (interface{}, error) {
\tvar raw map[string]any
\t_ = json.Unmarshal([]byte(p.(string)), &raw)
\t_ = json.NewDecoder(nil).Decode(&raw)
\t_ = xml.Unmarshal(nil, &raw)
\t_ = yml.Unmarshal(nil, &raw)
\t_ = k8syaml.Unmarshal(nil, &raw)
\t_, _ = json.Marshal(raw)
\ts := "json.Unmarshal any x.(T) \\" any"
\tr := `raw any
\t\tx.(T) json.Unmarshal`
\tq := '"'
\tv, ok := p.(int)
\tif w, ok2 := p.(string); ok2 {
\t\t_ = w
\t}
\tswitch t := p.(type) {
\tdefault:
\t\t_ = t
\t}
\targs := []any{s, r, q}
\tcb := func(x any) bool { return x != nil }
\t_, _, _, _ = v, ok, args, cb
\treturn nil, nil
}

func IsValidEmail(s string) bool { return true }
func ValidateAge(b []byte) bool  { return true }
func checkLabels(m map[string]string) (ok bool) { return true }
func hasKey(v ...string) bool { return true }
func IsEnabled() bool { return true }
func IsValidPort(n int) bool { return true }
func Validate(s string) error { return nil }
func Isolate(s string) bool { return true }
func IsValidPair(s string) (bool, error) { return true, nil }

func waived(p any) { // parse-dont-validate: allow PDV001 (boundary)
\t// parse-dont-validate: allow PDV004 (test fixture)
\t_ = p.(string)
\t_ = p.(int)
}
'''
# Outside parser modules every rule fires; inside one (a package named
# parser/codec/dto/wire/parse, or a *_parse.go / *_codec.go file) only PDV003
# (bool validators) still does.
VALIDATORS = "52:PDV003 53:PDV003 54:PDV003 55:PDV003"
GO_WANTS: list[tuple[str, str, str]] = [
    ("service.go", "svc", "13:PDV001 14:PDV001 15:PDV001 18:PDV001 22:PDV001 "
     "26:PDV001 27:PDV001 28:PDV002 28:PDV004 29:PDV002 30:PDV002 31:PDV002 32:PDV002 "
     "47:PDV001 " + VALIDATORS + " 65:PDV004"),
    ("user_parse.go", "svc", VALIDATORS),
    ("user_codec.go", "svc", VALIDATORS),
    ("payload.go", "codec", VALIDATORS),
    ("wire.go", "wire", VALIDATORS),
    ("anything.go", "parser", VALIDATORS),
]
LINE_RE = re.compile(r"^[^ ]+\.go:([0-9]+): (PDV[0-9]+)")


def findings_of(out: str) -> str:
    return " ".join(f"{m.group(1)}:{m.group(2)}" for m in (LINE_RE.match(l) for l in out.split("\n")) if m)


for f, pkg, want in GO_WANTS:
    d = f"{pkg}-{f.replace('.go', '')}"
    write(os.path.join(d, f), GO_FIXTURE.replace("package svc", f"package {pkg}", 1), GOF)
    out = pdv(["scan", os.path.join(d, f)], GOF)[0]
    got = findings_of(out)
    if got == want:
        print(f"  ok   {f} (package {pkg}) findings match the expected rule/line set")
    else:
        bad(f"{f} (package {pkg}) findings", f"want: {want}\ngot:  {got}\n{out}")

# a well-formed design is clean: defined types with unexported fields, a
# ParseX constructor returning (X, error), generics, and a wire package.
write("clean/email.go", '''package user

import "errors"

type UserID string

type Email struct{ raw string }

func ParseEmail(s string) (Email, error) {
\tfor _, r := range s {
\t\tif r == '@' {
\t\t\treturn Email{raw: s}, nil
\t\t}
\t}
\treturn Email{}, errors.New("not an email")
}

func (e Email) String() string { return e.raw }
func (e Email) IsZero() bool    { return e.raw == "" }

type (
\tPair[K comparable, V any] struct{ k K; v V }
\tSet[T interface{ comparable }] map[T]struct{}
)

func First[T any](xs []T) (T, bool) {
\tvar zero T
\tif len(xs) == 0 {
\t\treturn zero, false
\t}
\treturn xs[0], true
}

func (p *Pair[K, V]) Key() K { return p.k }
''', GOF)
write("clean/wire/user.go", '''package wire

import "encoding/json"

type userDTO struct {
\tEmail string         `json:"email"`
\tExtra map[string]any `json:"extra"`
}

func decode(b []byte) (userDTO, error) {
\tvar d userDTO
\terr := json.Unmarshal(b, &d)
\treturn d, err
}
''', GOF)
out, st = pdv(["scan", "clean"], GOF)
check("a clean design (ParseX constructor + generics + wire package) passes", 0, st, out)
if "scanned 2 file(s)" not in out:
    bad("directory walk did not scan both files", out)

write("gen/gen.go", "// Code generated by tool; DO NOT EDIT.\n\npackage gen\n\nvar V any\n\nfunc IsValid(s string) bool { return true }\n", GOF)
out, st = pdv(["scan", "gen/gen.go"], GOF)
check("a generated file yields no findings", 0, st, out)

for name, src, what in [
    ("unterminated string", 'package b\n\nvar s = "never closed\nvar t = 1\n', "string literal"),
    ("unterminated raw string", "package b\n\nvar s = `never closed\n", "raw string"),
    ("unterminated block comment", "package b\n\n/* never closed\n", "block comment"),
    ("unbalanced braces", "package b\n\nfunc f() {\n\tif x {\n}\n", "never closed"),
]:
    write("broken/b.go", src, GOF)
    out, st = pdv(["scan", "broken/b.go"], GOF)
    check(f"an {name} is a scan failure, not a clean file", 3, st, out)
    if "cannot lex Go source" not in out or what not in out:
        bad(f"{name} not named", out)

# --- review fixes, one case each
print("review fixes")


def scan_src(rel: str, src: str) -> tuple[str, int, str]:
    write(rel, src, GOF)
    out, st = pdv(["scan", rel], GOF)
    return out, st, findings_of(out)


# 1. gofmt's `} else if v, ok := x.(T); ok {` is comma-ok, not an unchecked assertion
out, st, got = scan_src("fix1/a.go", """package a

func f(x any) {
\tif x == nil {
\t} else if s, ok := x.(string); ok {
\t\t_ = s
\t}
}
""")
if got == "3:PDV001":
    print("  ok   `} else if v, ok := x.(T); ok {` is not PDV004")
else:
    bad("`} else if` comma-ok", f"want: 3:PDV001\ngot:  {got}\n{out}")

# 2. `any` in an interface method's signature is flagged; a type-set element is not
out, st, got = scan_src("fix2/a.go", """package a

type Store interface {
\tGet() any
\tM(k string) map[string]interface{}
\tPut(v any) error
}

type Getter interface{ Get() any }

type Constraint interface {
\t~int | any
}
""")
want = "4:PDV001 5:PDV001 6:PDV001 9:PDV001"
if got == want:
    print("  ok   interface method results/params are PDV001, type-set elements are not")
else:
    bad("interface method specs", f"want: {want}\ngot:  {got}\n{out}")

# 3. the plan wrapper owns a per-language H2 and never nests in a shared one
plan = read(os.path.join(PRESET, "commands/speckit.plan.md"))
if "`## Parse Boundaries — Go`" in plan and "### Go" not in plan:
    print("  ok   the plan wrapper owns `## Parse Boundaries — Go`, no nested `### Go`")
else:
    bad("plan wrapper heading")

# 4. Unmarshal… methods are parsers; a handler decoding a body is still flagged
out, st, got = scan_src("fix4/a.go", """package user

import (
\t"encoding/json"
\t"net/http"
\tyaml "gopkg.in/yaml.v2"
)

func (e *Email) UnmarshalJSON(b []byte) error {
\tvar s string
\tif err := json.Unmarshal(b, &s); err != nil {
\t\treturn err
\t}
\treturn nil
}

func (e *Email) UnmarshalYAML(unmarshal func(interface{}) error) error {
\tvar raw []byte
\treturn yaml.Unmarshal(raw, e)
}

func Handle(w http.ResponseWriter, r *http.Request) {
\tvar e Email
\t_ = json.NewDecoder(r.Body).Decode(&e)
}
""")
if got == "24:PDV002":
    print("  ok   decoding inside Unmarshal… methods is allowed; a handler's decode is PDV002")
else:
    bad("Unmarshal… method exemption", f"want: 24:PDV002\ngot:  {got}\n{out}")

# 5. an unreadable file is a scan that could not run, never a clean pass
write("fix5/a.go", "package a\n", GOF)
os.chmod(os.path.join(GOF, "fix5/a.go"), 0)
try:
    if os.access(os.path.join(GOF, "fix5/a.go"), os.R_OK):
        print("  skip unreadable-file case (running as a user who can read mode 000)")
    else:
        out, st = pdv(["scan", "fix5/a.go"], GOF)
        check("an unreadable file exits 3, not 0", 3, st, out)
        if "cannot read" not in out:
            bad("unreadable file not named", out)
finally:
    os.chmod(os.path.join(GOF, "fix5/a.go"), 0o644)

# 6. --new-only with explicit cwd-relative and absolute paths resolves the base
#    copy by its repo-root-relative path
git("checkout", "-q", "main")
git("checkout", "-qb", "explicit")
with open(os.path.join(TMP, "pkg/old.go"), "a", encoding="utf-8", newline="") as fh:
    fh.write("func Newer(w any) {}\n")
git("commit", "-qam", "explicit")
for label, arg in [("cwd-relative", "old.go"), ("absolute", os.path.join(TMP, "pkg/old.go"))]:
    out, st = pdv(["scan", "--base", "main", "--new-only", arg], os.path.join(TMP, "pkg"))
    check(f"--new-only with a {label} path still fails on the new finding", 1, st, out)
    if "func Handle" in out or "ignored 1 pre-existing" not in out or "func Newer" not in out:
        bad(f"--new-only with a {label} path did not subtract the pre-existing finding", out)

# --- the prompt's exit contract is internally consistent
cmd_lines = read(os.path.join(PRESET, "commands/speckit.implement.md")).split("\n")


def has(regex: re.Pattern[str]) -> bool:
    return any(regex.search(l) for l in cmd_lines)


def cmd_rule(name: str, pattern: str) -> None:
    if has(re.compile(pattern, re.IGNORECASE)):
        print(f"  ok   {name}")
    else:
        bad(f"{name} (no line matching /{pattern}/ in speckit.implement.md)")


cmd_rule("the rerun loop names exit 4", "exits zero, or exits .4.")
cmd_rule("the failure policy names the exit-4 exception", "exit-.4. exception")
if has(re.compile(r"\bgo run\b|exit .5.|`5`")):
    bad("speckit.implement.md still describes the retired go/ast helper or exit 5")
else:
    print("  ok   speckit.implement.md needs no Go toolchain")

# --- the constitution layer coexists with its TypeScript and Swift siblings
con = read(os.path.join(PRESET, "commands/speckit.constitution.md"))
if "### I. Parse, Don't Validate — Go (MANDATORY)" in con:
    print("  ok   the constitution principle is titled `— Go`")
else:
    bad("constitution principle title")
for sibling in ["Parse, Don't Validate (MANDATORY)", "Parse, Don't Validate — Swift (MANDATORY)"]:
    if f"`{sibling}`" in con:
        print(f"  ok   the constitution layer names the sibling title {sibling!r} as not its own")
    else:
        bad(f"constitution does not name sibling {sibling!r}")

print("test-pdv-go-changeset: PASS" if fail == 0 else "test-pdv-go-changeset: FAIL")
sys.exit(fail)
