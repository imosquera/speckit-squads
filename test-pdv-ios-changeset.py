#!/usr/bin/env python3
"""Check for parse_dont_validate.py, the Swift parse-don't-validate gate:
  1. the scan anchors at the git worktree root, even from a subdirectory;
  2. --new-only subtracts findings that already reproduce on the base ref;
  3. a scan that examined ZERO files never exits like a clean pass (issue #50):
     bad flag, empty path, non-repo cwd and empty change set each exit non-zero;
  4. vendored `.specify/` and `Pods/` code is never reported as the project's;
  5. the Swift scanner reports exact rule/line findings for every rule, ignores
     comments and string literals (but not interpolations), honours waivers and
     parser scopes, and fails loudly on source it cannot lex.
Usage: python3 test-pdv-ios-changeset.py   (exit 0 pass, 1 fail)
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
SCRIPT = os.path.join(ROOT, "presets/parse-dont-validate-ios/scripts/py/parse_dont_validate.py")
TMP = tempfile.mkdtemp(prefix="test-pdv-ios-changeset-")
SWF = tempfile.mkdtemp(prefix="test-pdv-swift-")


@atexit.register
def _cleanup() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.rmtree(SWF, ignore_errors=True)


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


def run(cmd: list[str], cwd: str = TMP) -> tuple[str, int]:
    """Run a command; stdout and stderr together, as `2>&1` gave the bash test."""
    p = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True)
    out = p.stdout.decode("utf-8", errors="replace") + p.stderr.decode("utf-8", errors="replace")
    return out, p.returncode


def pdv(args: list[str], cwd: str = TMP) -> tuple[str, int]:
    return run([sys.executable, SCRIPT, *args], cwd)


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
write("Pkg/Old.swift", "func handle(_ x: Any) {}\n")
git("add", "-A")
git("commit", "-qm", "base")

git("checkout", "-qb", "feature")
# new finding, committed, in a subdirectory
write("App/Sources/New.swift", "func added(_ y: Any) {}\n")
# and a new finding touching the pre-existing file
with open(os.path.join(TMP, "Pkg/Old.swift"), "a", encoding="utf-8", newline="") as fh:
    fh.write("func later(_ z: Any) {}\n")
# Spec Kit's installed tooling and CocoaPods are vendored, never the project's findings
write(".specify/presets/x/Tool.swift", "let v: Any = 1\n")
write("Pods/Lib/Lib.swift", "let v: Any = 1\n")
git("add", "-A")
git("commit", "-qm", "work")

print("test-pdv-ios-changeset")
SUB = os.path.join(TMP, "App")

out, st = pdv(["scan", "--base", "main"], SUB)
check("scan from a subdirectory sees the whole change set", 1, st, out)
for f in ["App/Sources/New.swift", "Pkg/Old.swift"]:
    if f not in out:
        bad(f"missing {f} in scan output", out)
if ".specify/" in out:
    bad("scan reported vendored .specify/ tooling", out)
if "Pods/" in out:
    bad("scan reported vendored Pods/ code", out)

out, st = pdv(["scan", "--base", "main", "--new-only"], SUB)
check("--new-only still fails on findings this branch added", 1, st, out)
if "func added" not in out:
    bad("--new-only dropped a new finding")
if "func handle" in out:
    bad("--new-only kept a pre-existing finding")
if "func later" not in out:
    bad("--new-only dropped a new finding in a pre-existing file")
if "ignored 1 pre-existing" not in out:
    bad("no pre-existing count reported", out)

# a branch that only shifts a pre-existing finding down: still reported by
# scan, still clean under --new-only (fingerprints ignore line numbers).
git("checkout", "-q", "main")
git("checkout", "-qb", "shuffle")
old = read(os.path.join(TMP, "Pkg/Old.swift"))
write("Pkg/Old.swift", "// a comment\n" + re.sub(r"\n+$", "", old))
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

out, st = pdv(["scan", "--base=", "--new-only"])
check("--base= with an empty ref is a usage error", 2, st, out)

out, st = pdv(["scan", "NoSuchFile.swift"])
check("paths that resolve to nothing are a hard error", 3, st, out)

out, st = pdv(["scan", "tools/gen.ts"])
check("a non-Swift path is not scanned (TypeScript is out of scope)", 3, st, out)

out, st = pdv(["scan"], "/")
check("no change set outside a git worktree is a hard error", 3, st, out)

out, st = pdv(["scan", "--base", "main"])
check("a change set with no Swift exits 4, not 0", 4, st, out)
if "not a clean scan" not in out:
    bad("empty change set not called out", out)

# --- the Swift scanner: one case per rule, exact rule/line set
print("Swift scanner")
SWIFT_FIXTURE = r'''import Foundation
// comment: let a: Any = 1; x as! T; try! f(); JSONSerialization
/* block /* nested as! */ try! Any */
protocol Delegate: AnyObject {}
final class Box<T: AnyObject> { weak var d: (Delegate & AnyObject)? }
func handle(_ payload: [String: Any]) -> AnyObject? { nil }
let s = "as! try! Any JSONSerialization \(try! load())"
let r = #"raw "quoted" as! \(x) Any"#
let obj = try JSONSerialization.jsonObject(with: data)
let plist = try PropertyListSerialization.propertyList(from: data, format: nil)
let bag = try JSONDecoder().decode([String: String].self, from: data)
let user = try JSONDecoder().decode(User.self, from: data)
func isValidEmail(_ s: String) -> Bool { s.contains("@") }
func validate() throws -> Bool { true }
func checkValidAge<T>(_ v: T) async -> Swift.Bool { true }
func isValidMaybe() -> Bool? { nil }
func isEnabled() -> Bool { true }
let e = thing as! Email
let f = thing as? Email
let m = """
  multi as! try! Any
  \(value as! Int)
  """
let w = thing as! Email // parse-dont-validate: allow PDV004 (boundary)
// parse-dont-validate: allow PDV005 (test fixture)
let t = try! loadFixture()
let u = try! load()
struct User: Decodable {
  let name: String
  init(from decoder: Decoder) throws {
    let json = try JSONSerialization.jsonObject(with: Data()) as! [String: Any]
    name = json["n"] as! String
    let bad = try! other()
  }
}
struct Email {
  let raw: String
  init?(parsing s: Any) { raw = s as! String }
  func isValidX() -> Bool { true }
}
enum UserParser { static func run(_ d: Data) -> Any { d as! Any } }
'''
# Outside parser scopes every rule fires; inside (Decodable body, init(parsing:)
# params + body, *Parser* type) only PDV003 (validators) and PDV005 (try!) still do.
COMMON = "7:PDV005 13:PDV003 14:PDV003 15:PDV003 27:PDV005 33:PDV005 39:PDV003"
SWIFT_WANTS: list[tuple[str, str]] = [
    ("Service.swift", "6:PDV001 7:PDV005 9:PDV002 10:PDV002 11:PDV002 "
     "13:PDV003 14:PDV003 15:PDV003 18:PDV004 22:PDV004 27:PDV005 33:PDV005 39:PDV003"),
    # a parser-named file is a parser scope throughout
    ("UserParser.swift", COMMON),
]
write("Service.swift", SWIFT_FIXTURE, SWF)
write("UserParser.swift", SWIFT_FIXTURE, SWF)
LINE_RE = re.compile(r"^[^ ]+\.swift:([0-9]+): (PDV[0-9]+)")
for f, want in SWIFT_WANTS:
    got = " ".join(
        f"{m.group(1)}:{m.group(2)}"
        for m in (LINE_RE.match(l) for l in pdv(["scan", f], SWF)[0].split("\n"))
        if m
    )
    if got == want:
        print(f"  ok   {f} findings match the expected rule/line set")
    else:
        bad(f"{f} findings", f"want: {want}\ngot:  {got}")

# a well-formed parser module is clean: failable/throwing inits and Decodable
# return domain types; untrusted Data and [String: Any] stay inside the parser.
write("Profile.swift", '''import Foundation

struct Email: Hashable {
  let raw: String
  init(parsing raw: String) throws {
    guard raw.contains("@") else { throw ParseError.invalidEmail(raw) }
    self.raw = raw
  }
}

struct UserID: RawRepresentable, Hashable { let rawValue: String }

struct Profile: Decodable {
  let id: UserID
  let email: Email
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = UserID(rawValue: try c.decode(String.self, forKey: .id))
    email = try Email(parsing: try c.decode(String.self, forKey: .email))
  }
  private enum CodingKeys: String, CodingKey { case id, email }
}

enum LegacyProfileParser {
  static func parse(_ data: Data) throws -> Profile {
    guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
          let email = json["email"] as? String else { throw ParseError.malformed }
    _ = json as! [String: Any]
    return try JSONDecoder().decode(Profile.self, from: data)
  }
}

final class ProfileStore {
  func load(_ data: Data) throws -> Profile { try LegacyProfileParser.parse(data) }
}
''', SWF)
out, st = pdv(["scan", "Profile.swift"], SWF)
check("a clean parser module (Decodable + init(parsing:) + *Parser* type) passes", 0, st, out)

write("Broken.swift", 'let a = "never closed\nlet b = 1\n', SWF)
out, st = pdv(["scan", "Broken.swift"], SWF)
check("an unterminated string is a scan failure, not a clean file", 3, st, out)
if "cannot lex Swift source" not in out:
    bad("lex failure not named", out)
write("Unbalanced.swift", "struct A {\n  func f() {\n}\n", SWF)
out, st = pdv(["scan", "Unbalanced.swift"], SWF)
check("unbalanced braces are a scan failure, not a clean file", 3, st, out)

# The lexer measures source in UTF-16 code units, as the TypeScript scanner did:
# a blanked emoji is two spaces wide, so the fixed-width lookahead windows
# (199 units after a validator's `)`, 8 after `AnyObject`) cover the same text.
write("EmojiWindow.swift", "func isValidX() // " + "\U0001F600" * 120 + "\n    -> Bool { true }\n", SWF)
out, st = pdv(["scan", "EmojiWindow.swift"], SWF)
check("a return type past the 199-unit window (emoji = 2 units) is not seen", 0, st, out)
write("EmojiAmp.swift", "var x: AnyObject/*\U0001F600\U0001F600\U0001F600*/& P\n", SWF)
out, st = pdv(["scan", "EmojiAmp.swift"], SWF)
check("an `&` past the 8-unit window after AnyObject (emoji = 2 units) is not a constraint", 1, st, out)
if "EmojiAmp.swift:1: PDV001" not in out:
    bad("AnyObject outside the 8-unit window not flagged", out)

# --- the prompt's exit contract is internally consistent
# Every place that states the exit contract must carry the verified exit-4
# carve-out, or a docs-only run cannot satisfy all instructions at once.
cmd_lines = read(os.path.join(ROOT, "presets/parse-dont-validate-ios/commands/speckit.implement.md")).split("\n")


def has(regex: re.Pattern[str]) -> bool:
    return any(regex.search(l) for l in cmd_lines)


def cmd_rule(name: str, pattern: str) -> None:
    if has(re.compile(pattern, re.IGNORECASE)):
        print(f"  ok   {name}")
    else:
        bad(f"{name} (no line matching /{pattern}/ in speckit.implement.md)")


if has(re.compile(r"Re-run `scan --new-only` until it exits zero\.")):
    bad("the rerun loop still demands exit zero with no exit-4 carve-out")
else:
    print("  ok   the rerun loop admits the verified exit-4 case")
cmd_rule("the rerun loop names exit 4", "exits zero, or exits .4.")
cmd_rule("the failure policy names the exit-4 exception", "exit-.4. exception")
if has(re.compile(r"^- Whether the parse-don.t-validate scan ran and that it exited zero\.$")):
    bad("the completion report still requires reporting a zero exit only")
else:
    print("  ok   the completion report admits the verified exit-4 case")

print("test-pdv-ios-changeset: PASS" if fail == 0 else "test-pdv-ios-changeset: FAIL")
sys.exit(fail)
