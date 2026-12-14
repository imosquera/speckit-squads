#!/usr/bin/env python3
"""Parse, Don't Validate — deterministic anti-pattern scanner (driver).

TypeScript files are scanned in-process by `pdv_ts_scan.py` (next to this
file), which walks a real syntax tree parsed by a pinned tree-sitter; Python
files (only with PDV_PYTHON=1, for now) are scanned in-process by a Python
tokenizer plus a statement-level structural pass (see "Python" below). Only
the standard library here.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

# Importing pdv_ts_scan (next to this file) must not leave __pycache__/ in a
# consumer's committed .specify/ tree.
sys.dont_write_bytecode = True

DOC = """Parse, Don't Validate — deterministic anti-pattern scanner.

Enforces the "parse, don't validate" discipline: push untrusted data through a
parser at the boundary that returns a *more precise type*, instead of scattering
re-validation (`isValid...`, defensive `if`s) across the call stack. A validator
says "this is fine, continue" and throws the proof away the instant it returns;
a parser returns either a precise type or a typed error and the type carries the
proof forward. This script gives the preset teeth: an implementer can't claim
"no validators left" while an `is_valid_user` / `isValidUser` still sits in the
diff.

Sources are analysed structurally, never by line regex:
  * TypeScript (`.ts/.tsx/.mts/.cts`) by `scripts/py/pdv_ts_scan.py` and a
    pinned `tree-sitter` + `tree-sitter-typescript` from the machine cache
    (never the project's), so no `typescript` install is needed — TS 7, TS 5
    or none all work. There is NO regex fallback: if the parser cannot be
    installed or loaded, or a source file cannot be parsed, the scan fails
    loudly (exit 3) rather than silently under-reporting.
  * Python (`.py/.pyi`) — only with PDV_PYTHON=1 for now; otherwise .py files
    are skipped, not scanned — by an in-process Python tokenizer (strings, f-string
    expressions, comments, brackets) and a statement-level pass that finds
    annotations, `def` headers and calls. Unbalanced brackets or unterminated
    strings fail the scan (exit 3).

Runs under python3 (3.11+); the standard library plus the pinned tree-sitter.

Subcommands
-----------
  checklist
      Print the discipline items an implementation audit must cover.

  scan [--base <ref>] [--new-only] [paths ...]
      Scan TypeScript sources (and Python, with PDV_PYTHON=1) for parse-don't-validate anti-patterns.
      With explicit paths, scans exactly those. With no paths, scans the git
      change set: the working tree PLUS work already committed on the current
      branch (diffed against `--base`, or an auto-detected base ref —
      origin/HEAD, then origin/main/master, then main/master). Including
      committed work means the gate still fires after a post-implement hook has
      staged and committed the changes. Exits non-zero when un-waived findings
      exist (1) or when the scan itself could not run (3).

      `--new-only` subtracts the findings that already reproduce in the base
      ref's copy of the same files, so only findings this branch introduced are
      reported. Findings are matched by (file, rule, source text), not line
      number.

      Change-set detection always anchors at the git worktree root, so a scan
      started from a subdirectory sees the whole diff rather than the untracked
      files below it.

      Exit codes: 0 clean, 1 findings, 2 bad invocation (unknown option, or
      `--base` with no ref), 3 the scan could not run (missing tool, given
      paths resolved to nothing, not a git worktree), 4 nothing was scanned
      because the change set holds no TypeScript (or Python, with PDV_PYTHON=1). A scan that examined
      zero files never exits 0 — an empty input is not a clean result.

Waivers
-------
Any finding can be suppressed with a trailing or preceding line comment
(`//` for TypeScript, `#` for Python):

      const raw = input as User; // parse-dont-validate: allow PDV004 (boundary)
      user = cast(User, raw)      # parse-dont-validate: allow PDV004 (boundary)

The rule id is required; the parenthetical reason is for humans. Waive at the
*parser boundary* — that is the one place a narrowing cast is legitimate. A
waiver that leaks outside a parser module is the bug this scheme exists to
prevent.
"""

# --- discipline items (language-general) ------------------------------------

CHECKLIST = (
    ("PDV001", "No dynamic-typing escape hatch",
     "TypeScript `any`/`as any` and Python `Any` erase the boundary. Untrusted "
     "input is `unknown` (TS) or a parsed model (Py), never `any`/`Any`."),
    ("PDV002", "Deserialization stays at a parser boundary",
     "`JSON.parse` / `json.loads` / `pickle.loads` are deserializers, not "
     "validators. Keep them inside a parser module that hands back a precise "
     "domain type; don't scatter raw deserialization through domain code."),
    ("PDV003", "No boolean validators at the boundary",
     "A `boolean`/`bool`-returning `isValid*`/`validate*` throws information "
     "away the instant it returns. Return a parsed, more-precise type (or a "
     "Result) instead."),
    ("PDV004", "Narrowing casts only inside parser modules",
     "TypeScript `x as Brand` and Python `cast(Brand, x)` are the one "
     "sanctioned lie — confine them to the parser at the boundary. A cast "
     "elsewhere forges trust the type system never granted."),
)

USAGE = "usage: parse_dont_validate.py scan [--base <ref>] [--new-only] [paths ...]"

# JS `\s` (the waiver regex was written for it): Unicode spaces, line
# terminators and U+FEFF; `\d` is ASCII.
_JS_WS = "\t\n\v\f\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
WAIVER_RE = re.compile(rf"parse-dont-validate:[{_JS_WS}]*allow[{_JS_WS}]+(PDV[0-9]{{3}})",
                       re.IGNORECASE | re.ASCII)

# A parser boundary module — the sanctioned home for narrowing casts and raw
# deserialization. Covers TS parser/schema idioms and Python model/schema ones.
PARSER_FILE_RE = re.compile(r"(parse|parser|schema|schemas|codec|decoder|brand|model|models)",
                            re.IGNORECASE | re.ASCII)

TS_EXTENSIONS = frozenset([".ts", ".tsx", ".mts", ".cts"])
PY_EXTENSIONS = frozenset([".py", ".pyi"])
# TypeScript only for now: Python is scanned only when PDV_PYTHON=1. Off, a
# .py file is not a target at all — skipped, never flagged — so a Python-only
# change set is an empty input (exit 4). The scanner and its tests stay.
PYTHON = os.environ.get("PDV_PYTHON") == "1"
EXTENSIONS = TS_EXTENSIONS | (PY_EXTENSIONS if PYTHON else frozenset())
LANGS = "TypeScript/Python" if PYTHON else "TypeScript"

HERE = os.path.dirname(os.path.abspath(__file__))
TS_HELPER = os.path.join(HERE, "pdv_ts_scan.py")


class ScanError(Exception):
    pass


# A finding: (rule, path, line, text). A hit: (rule, line).


def _is_validator_name(name: str) -> bool:
    """`is_[A-Za-z][\\p{L}\\p{N}_]*`, `validate…` or `check_valid…` (Unicode-aware, like Python's `\\w`)."""
    def tail_ok(s: str) -> bool:
        return all(c == "_" or unicodedata.category(c)[0] in "LN" for c in s)
    if name.startswith("is_") and len(name) > 3 and name[3].isascii() and name[3].isalpha():
        return tail_ok(name[4:])
    for prefix in ("validate", "check_valid"):
        if name.startswith(prefix):
            return tail_ok(name[len(prefix):])
    return False


# --- path helpers (pathlib semantics: `./a//b/` is `a/b`) --------------------

def norm_path(p: str) -> str:
    if p == "":
        return "."
    absolute = p.startswith("/")
    joined = "/".join(s for s in p.split("/") if s not in ("", "."))
    if absolute:
        return "/" + joined
    return joined or "."


def _basename(p: str) -> str:
    p = p.rstrip("/")
    return p[p.rfind("/") + 1:] if p else ""


def suffix_of(p: str) -> str:
    name = _basename(p)
    i = name.rfind(".")
    return name[i:] if 0 < i < len(name) - 1 else ""


def is_file(p: str) -> bool:
    try:
        return os.path.isfile(p)
    except (OSError, ValueError):
        return False


def is_dir(p: str) -> bool:
    try:
        return os.path.isdir(p)
    except (OSError, ValueError):
        return False


def split_lines(text: str) -> list[str]:
    """str.splitlines() — the line numbering the original driver used."""
    return text.splitlines()


def read_lines(p: str) -> list[str]:
    try:
        with open(p, "rb") as fh:
            # utf-8-sig: TextDecoder drops a leading BOM.
            return split_lines(fh.read().decode("utf-8-sig", "replace"))
    except OSError:
        return []


_JS_TRIM = "\t\n\v\f\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009" \
           "\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def js_trim(s: str) -> str:
    return s.strip(_JS_TRIM)


def waivers_for_line(lines: list[str], idx: int) -> set[str]:
    waived: set[str] = set()
    for probe in (idx, idx - 1):
        if 0 <= probe < len(lines):
            for m in WAIVER_RE.finditer(lines[probe]):
                waived.add(m.group(1).upper())
    return waived


def finalize(p: str, lines: list[str], raw: list[tuple[str, int]]) -> list[tuple[str, str, int, str]]:
    """Apply waivers and attach source text to (rule, line) pairs."""
    out = []
    seen: set[tuple[str, int]] = set()
    for rule, line in raw:
        if (rule, line) in seen:
            continue
        seen.add((rule, line))
        if rule in waivers_for_line(lines, line - 1):
            continue
        text = lines[line - 1] if 0 <= line - 1 < len(lines) else ""
        out.append((rule, p, line, js_trim(text)))
    return out


# --- Python: tokenizer ------------------------------------------------------
#
# A faithful-enough Python lexer: names, numbers, operators, strings (all
# prefixes, triple quotes, escapes), comments, explicit/implicit line joining,
# and f-/t-string replacement fields, whose expressions are re-lexed so a call
# inside `f"{cast(T, x)}"` is still seen (as `ast` sees it). Logical-line ends
# are NEWLINE tokens. It is not a full parser: it rejects unbalanced or
# mismatched brackets, unterminated strings and stray characters, but not
# indentation errors or grammar it has no reason to understand.

class Tok:
    __slots__ = ("kind", "value", "line")

    def __init__(self, kind: str, value: str, line: int) -> None:
        self.kind = kind
        self.value = value
        self.line = line


class PySyntaxError(Exception):
    def __init__(self, lineno: int, msg: str) -> None:
        super().__init__(msg)
        self.lineno = lineno
        self.msg = msg


def _bmp(c: str) -> bool:
    # The scanner this was held to tested one UTF-16 code unit at a time, so
    # an astral character never starts or continues a name.
    return ord(c) <= 0xFFFF


def _id_start(c: str) -> bool:
    if not _bmp(c):
        return False
    if c == "_" or c in "ᢅᢆ℘℮゛゜":
        return True
    cat = unicodedata.category(c)
    return cat[0] == "L" or cat == "Nl"


def _id_cont(c: str) -> bool:
    if not _bmp(c):
        return False
    if c == "_" or c in "··᧚" or "፩" <= c <= "፱":
        return True
    cat = unicodedata.category(c)
    return cat[0] == "L" or cat in ("Nl", "Mn", "Mc", "Nd", "Pc")


STRING_PREFIXES = frozenset(["r", "u", "b", "br", "rb", "f", "fr", "rf", "t", "tr", "rt"])
OPS3 = ("**=", "//=", ">>=", "<<=", "...")
OPS2 = ("->", ":=", "==", "!=", "<=", ">=", "**", "//", "<<", ">>", "+=", "-=",
        "*=", "/=", "%=", "&=", "|=", "^=", "@=")
OPS1 = frozenset(["+", "-", "*", "/", "%", "@", "&", "|", "^", "~", "<", ">", "(", ")",
                  "[", "]", "{", "}", ",", ":", ".", ";", "="])
CLOSER = {")": "(", "]": "[", "}": "{"}
_DIGIT = frozenset("0123456789")
_NUM_CONT = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_.")


def _count_newlines(s: str) -> int:
    c = 0
    for k, ch in enumerate(s):
        if ch == "\n" or (ch == "\r" and s[k + 1:k + 2] != "\n"):
            c += 1
    return c


def tokenize_python(src: str, side: list[list[Tok]], first_line: int = 1,
                    fragment: bool = False) -> list[Tok]:
    """Lex `src`. Tokens of f-/t-string replacement-field expressions go to
    `side` (one list per field) rather than into the returned stream, so they
    never break the statement structure around the string."""
    toks: list[Tok] = []
    stack: list[tuple[str, int]] = []
    i = 0
    line = first_line
    line_has_tokens = False
    n = len(src)

    def push(kind: str, value: str, at: int) -> None:
        nonlocal line_has_tokens
        toks.append(Tok(kind, value, at))
        line_has_tokens = True

    while i < n:
        c = src[i]
        if c in (" ", "\t", "\f", "\ufeff"):
            i += 1
            continue
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "\\" and nxt in ("\n", "\r"):
            i += 3 if nxt == "\r" and src[i + 2:i + 3] == "\n" else 2
            line += 1
            continue
        if c in ("\n", "\r"):
            i += 2 if c == "\r" and nxt == "\n" else 1
            if not stack and line_has_tokens:
                toks.append(Tok("newline", "\n", line))
                line_has_tokens = False
            line += 1
            continue
        if c == "#":
            while i < n and src[i] not in ("\n", "\r"):
                i += 1
            continue

        # names, possibly a string prefix
        if _id_start(c):
            j = i + 1
            while j < n and _id_cont(src[j]):
                j += 1
            word = src[i:j]
            q = src[j] if j < n else ""
            if q in ('"', "'") and word.lower() in STRING_PREFIXES:
                start_line = line
                end = _lex_string(src, j, word.lower(), start_line, side)
                line += _count_newlines(src[i:end])
                push("string", src[i:end], start_line)
                i = end
                continue
            push("name", word, line)
            i = j
            continue
        if c in ('"', "'"):
            start_line = line
            end = _lex_string(src, i, "", start_line, side)
            line += _count_newlines(src[i:end])
            push("string", src[i:end], start_line)
            i = end
            continue
        if c in _DIGIT or (c == "." and nxt in _DIGIT and nxt != ""):
            j = i + 1
            while j < n:
                d = src[j]
                if d in _NUM_CONT:
                    j += 1
                    continue
                if d in ("+", "-") and src[j - 1] in ("e", "E") and \
                        not re.match(r"0[xX]", src[i:j]):
                    j += 1
                    continue
                break
            push("number", src[i:j], line)
            i = j
            continue

        three = src[i:i + 3]
        two = src[i:i + 2]
        op = None
        if three in OPS3:
            op = three
        elif two in OPS2:
            op = two
        elif c in OPS1:
            op = c
        elif fragment and c == "!":
            op = c  # f-string conversion `!r`
        if op is None:
            raise PySyntaxError(line, f"invalid character '{c}'")

        if op in ("(", "[", "{"):
            stack.append((op, line))
        opener = CLOSER.get(op)
        if opener is not None:
            if not stack:
                raise PySyntaxError(line, f"unmatched '{op}'")
            top = stack.pop()
            if top[0] != opener:
                raise PySyntaxError(line, f"closing parenthesis '{op}' does not match "
                                          f"opening parenthesis '{top[0]}'")
        push("op", op, line)
        i += len(op)
    if stack:
        ch, at = stack[-1]
        raise PySyntaxError(at, f"'{ch}' was never closed")
    if line_has_tokens:
        toks.append(Tok("newline", "\n", line))
    return toks


def _lex_string(src: str, q: int, prefix: str, start_line: int, side: list[list[Tok]]) -> int:
    """Lex one string literal starting at the quote `src[q]`; return the index
    just past it. For f/t-strings, each replacement field's expression is
    re-lexed and its tokens pushed onto `side` as their own list, so calls
    inside it are visible to the call scan."""
    quote = src[q]
    triple = src[q:q + 3] == quote * 3
    delim = quote * 3 if triple else quote
    formatted = "f" in prefix or "t" in prefix
    i = q + len(delim)
    line = start_line
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            if src[i + 1:i + 2] == "\n":
                line += 1
            i += 2
            continue
        if not triple and c in ("\n", "\r"):
            break
        if c == "\n":
            line += 1
        if src.startswith(delim, i):
            return i + len(delim)
        if formatted and c == "{":
            if src[i + 1:i + 2] == "{":
                i += 2
                continue
            end = _field_end(src, i + 1, line)
            inner = src[i + 1:end]
            try:
                side.append(tokenize_python(inner, side, line, True))
            except PySyntaxError:
                pass  # an unlexable format spec is not a reason to fail the file
            line += src[i:end].count("\n")
            i = end + 1
            continue
        i += 1
    raise PySyntaxError(start_line, "unterminated triple-quoted string literal" if triple
                        else "unterminated string literal")


def _field_end(src: str, i: int, line: int) -> int:
    """Index of the `}` closing an f-string replacement field whose body starts at `i`."""
    depth = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c in ('"', "'"):
            # a nested string (3.12 allows the outer quote again)
            k = i - 1
            while k >= 0 and src[k].isascii() and src[k].isalpha():
                k -= 1
            pre = src[k + 1:i].lower()
            i = _lex_string(src, i, pre if pre in STRING_PREFIXES else "", line, [])
            continue
        if c in ("(", "[", "{"):
            depth += 1
        elif c in (")", "]"):
            depth -= 1
        elif c == "}":
            if depth == 0:
                return i
            depth -= 1
        i += 1
    raise PySyntaxError(line, "f-string: expecting '}'")


# --- Python: structural pass ------------------------------------------------
#
# Mirrors the old `ast.NodeVisitor`:
#   PDV001  `Any` / `x.Any` inside a variable annotation (`target: T`), a
#           parameter annotation, or a return annotation.
#   PDV002  `json|pickle|marshal.load(s)(` / `yaml.load|safe_load(` where the
#           module is a bare name — outside parser modules.
#   PDV003  `def <validator-name>(...) -> bool:` (return annotation exactly `bool`).
#   PDV004  `cast(` / `<expr>.cast(` — outside parser modules.
# Line numbers follow `ast`: a Name is its own line, an Attribute or Call is the
# line its expression starts on, a `def` is the line of `def`.

HARD_KEYWORDS = frozenset(["False", "None", "True", "and", "as", "assert", "async",
                           "await", "break", "class", "continue", "def", "del", "elif", "else",
                           "except", "finally", "for", "from", "global", "if", "import", "in",
                           "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
                           "try", "while", "with", "yield"])
COMPOUND = frozenset(["if", "elif", "else", "while", "for", "try", "except", "finally",
                      "with", "class"])
DESERIALIZERS = {
    "json": frozenset(["load", "loads"]),
    "pickle": frozenset(["load", "loads"]),
    "marshal": frozenset(["load", "loads"]),
    "yaml": frozenset(["load", "safe_load"]),
}


def _at(toks: list[Tok], i: int) -> Tok | None:
    return toks[i] if 0 <= i < len(toks) else None


def _is_op(t: Tok | None, v: str) -> bool:
    return t is not None and t.kind == "op" and t.value == v


def _is_open(t: Tok | None) -> bool:
    return t is not None and t.kind == "op" and t.value in ("(", "[", "{")


def _is_close(t: Tok | None) -> bool:
    return t is not None and t.kind == "op" and t.value in (")", "]", "}")


def _match_forward(toks: list[Tok], i: int) -> int:
    """Index of the bracket matching the opener at `i` (tokens are balanced)."""
    d = 0
    for k in range(max(i, 0), len(toks)):
        if _is_open(toks[k]):
            d += 1
        elif _is_close(toks[k]):
            d -= 1
            if d == 0:
                return k
    return len(toks) - 1


def _match_backward(toks: list[Tok], i: int) -> int:
    d = 0
    for k in range(min(i, len(toks) - 1), -1, -1):
        if _is_close(toks[k]):
            d += 1
        elif _is_open(toks[k]):
            d -= 1
            if d == 0:
                return k
    return 0


def _chain_start(toks: list[Tok], i: int) -> int:
    """Start index of the primary expression (`a.b(c)[d].e`) ending at token `i`."""
    k = i
    while True:
        t = _at(toks, k)
        if _is_close(t):
            opened = _match_backward(toks, k)
            before = _at(toks, opened - 1)
            # `f(...)` / `x[...]`: the call or subscript continues the chain
            if before is not None and (before.kind in ("name", "string") or _is_close(before)) and \
                    not (before.kind == "name" and before.value in HARD_KEYWORDS):
                k = opened - 1
                continue
            k = opened
        if _is_op(_at(toks, k - 1), ".") and k - 2 >= 0:
            k -= 2
            continue
        return k


def _py_call_hits(toks: list[Tok], is_parser: bool, hits: list[tuple[str, int]]) -> None:
    if is_parser:
        return
    for i in range(len(toks) - 1):
        t = toks[i]
        if t.kind != "name" or not _is_op(toks[i + 1], "("):
            continue
        prev = _at(toks, i - 1)
        dotted = _is_op(prev, ".")
        if not dotted and prev is not None and prev.kind == "name" and prev.value in ("def", "class"):
            continue
        if dotted:
            mod = _at(toks, i - 2)
            if mod is not None and mod.kind == "name" and not _is_op(_at(toks, i - 3), ".") and \
                    t.value in DESERIALIZERS.get(mod.value, ()):
                hits.append(("PDV002", mod.line))
        if t.value == "cast":
            start = _chain_start(toks, i) if dotted else i
            hits.append(("PDV004", toks[start].line))


def _flag_any(toks: list[Tok], a: int, b: int, hits: list[tuple[str, int]]) -> None:
    """Flag `Any` Names/Attributes in toks[a, b)."""
    depth = 0
    for k in range(max(a, 0), min(b, len(toks))):
        t = toks[k]
        if _is_open(t):
            depth += 1
        elif _is_close(t):
            depth -= 1
        if t.kind != "name" or t.value != "Any":
            continue
        if _is_op(_at(toks, k - 1), "."):
            hits.append(("PDV001", toks[_chain_start(toks, k)].line))
        elif not (depth > 0 and _is_op(_at(toks, k + 1), "=")):  # not a keyword-arg name
            hits.append(("PDV001", t.line))


def _find_top(toks: list[Tok], a: int, b: int, vs: tuple[str, ...], lambda_aware: bool = False) -> int:
    """Index of the first token in [a, b) that is `v` at bracket depth 0, skipping lambda colons."""
    depth = 0
    lambdas = 0
    for k in range(max(a, 0), min(b, len(toks))):
        t = toks[k]
        if _is_open(t):
            depth += 1
            continue
        if _is_close(t):
            depth -= 1
            continue
        if depth != 0:
            continue
        if lambda_aware and t.kind == "name" and t.value == "lambda":
            lambdas += 1
            continue
        if t.kind == "op" and t.value in vs:
            if lambda_aware and lambdas > 0 and t.value == ":":
                lambdas -= 1
                continue
            return k
    return -1


def _scan_params(toks: list[Tok], opened: int, close: int, hits: list[tuple[str, int]]) -> None:
    """Parameters between the parens toks[opened] .. toks[close]."""
    state = "param"
    depth = 0
    lambdas = 0
    ann_start = -1
    for k in range(opened + 1, close):
        t = toks[k]
        if _is_open(t):
            depth += 1
            continue
        if _is_close(t):
            depth -= 1
            continue
        if depth != 0:
            continue
        if state == "default" and t.kind == "name" and t.value == "lambda":
            lambdas += 1
            continue
        if state == "default" and lambdas > 0 and _is_op(t, ":"):
            lambdas -= 1
            continue
        if _is_op(t, ","):
            if state == "default" and lambdas > 0:
                continue
            if state == "ann":
                _flag_any(toks, ann_start, k, hits)
            state = "param"
            continue
        if state == "param" and _is_op(t, ":"):
            state = "ann"
            ann_start = k + 1
            continue
        if _is_op(t, "="):
            if state == "ann":
                _flag_any(toks, ann_start, k, hits)
            state = "default"
            lambdas = 0
    if state == "ann":
        _flag_any(toks, ann_start, close, hits)


def _unparen(toks: list[Tok], a: int, b: int) -> tuple[int, int]:
    """Strip balanced outer parens: `(bool)` is the Name `bool`."""
    while b - a >= 2 and _is_op(_at(toks, a), "(") and _match_forward(toks, a) == b - 1:
        a += 1
        b -= 1
    return a, b


def _scan_statement(toks: list[Tok], a: int, b: int, hits: list[tuple[str, int]]) -> None:
    """One simple or compound statement in toks[a, b)."""
    while a < b and _is_op(toks[a], ";"):
        a += 1
    if a >= b:
        return
    # split `x = 1; y: Any = 2` at top-level semicolons
    semi = _find_top(toks, a, b, (";",))
    if semi != -1:
        _scan_statement(toks, a, semi, hits)
        _scan_statement(toks, semi + 1, b, hits)
        return
    first = toks[a]
    if _is_op(first, "@"):
        return  # decorator line; its calls are covered by the call scan

    d = a
    if first.kind == "name" and first.value == "async":
        d = a + 1
    kw = _at(toks, d)
    if kw is not None and kw.kind == "name" and kw.value == "def":
        name_tok = _at(toks, d + 1)
        k = d + 2
        if _is_op(_at(toks, k), "["):
            k = _match_forward(toks, k) + 1  # PEP 695 type params
        if name_tok is None or not _is_op(_at(toks, k), "("):
            return
        close = _match_forward(toks, k)
        _scan_params(toks, k, close, hits)
        colon = close + 1
        if _is_op(_at(toks, close + 1), "->"):
            colon = _find_top(toks, close + 2, b, (":",))
            if colon == -1:
                colon = b
            _flag_any(toks, close + 2, colon, hits)
            ra, rb = _unparen(toks, close + 2, colon)
            ret = _at(toks, ra)
            if rb - ra == 1 and ret is not None and ret.kind == "name" and ret.value == "bool" and \
                    _is_validator_name(name_tok.value):
                hits.append(("PDV003", toks[a].line))
        if _is_op(_at(toks, colon), ":"):
            _scan_statement(toks, colon + 1, b, hits)
        return

    if first.kind == "name":
        nxt = _at(toks, a + 1)
        soft_header = first.value in ("match", "case") and \
            not (_is_op(nxt, ".") or _is_op(nxt, "=") or _is_op(nxt, ":"))
        if first.value in COMPOUND or (d != a and kw is not None) or soft_header:
            colon = _find_top(toks, a + 1, b, (":",), True)
            if colon != -1:
                _scan_statement(toks, colon + 1, b, hits)
            return
        if first.value in HARD_KEYWORDS:
            return

    # annotated assignment: a single primary target immediately followed by `:`
    if first.kind == "name":
        k = a + 1
    elif _is_op(first, "("):
        k = _match_forward(toks, a) + 1
    else:
        return
    while True:
        t = _at(toks, k)
        if _is_op(t, ".") and (_at(toks, k + 1) is not None and toks[k + 1].kind == "name"):
            k += 2
            continue
        if _is_op(t, "[") or _is_op(t, "("):
            k = _match_forward(toks, k) + 1
            continue
        break
    if k < b and _is_op(_at(toks, k), ":"):
        eq = _find_top(toks, k + 1, b, ("=",))
        _flag_any(toks, k + 1, b if eq == -1 else eq, hits)


def py_hits(toks: list[Tok], side: list[list[Tok]], is_parser: bool) -> list[tuple[str, int]]:
    hits: list[tuple[str, int]] = []
    start = 0
    for i, t in enumerate(toks):
        if t.kind == "newline":
            _scan_statement(toks, start, i, hits)
            start = i + 1
    _py_call_hits([t for t in toks if t.kind != "newline"], is_parser, hits)
    for frag in side:
        _py_call_hits([t for t in frag if t.kind != "newline"], is_parser, hits)
    return hits


def scan_python(paths: list[str]) -> list[tuple[str, str, int, str]]:
    findings = []
    for p in paths:
        lines = read_lines(p)
        side: list[list[Tok]] = []
        try:
            toks = tokenize_python("\n".join(lines), side)
        except PySyntaxError as e:
            raise ScanError(f"{p}:{e.lineno}: cannot parse Python source: {e.msg}") from e
        is_parser = PARSER_FILE_RE.search(_basename(p)) is not None
        findings.extend(finalize(p, lines, py_hits(toks, side, is_parser)))
    return findings


# --- TypeScript: tree-sitter, in-process ----------------------------------

_TS_SCANNER = None


def _ts_scanner():
    global _TS_SCANNER
    if _TS_SCANNER is None:
        if not is_file(TS_HELPER):
            raise ScanError(f"TypeScript scanner helper missing: {TS_HELPER}")
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import pdv_ts_scan  # noqa: PLC0415
        _TS_SCANNER = pdv_ts_scan
    return _TS_SCANNER


def scan_typescript(paths: list[str]) -> list[tuple[str, str, int, str]]:
    scanner = _ts_scanner()
    files = [{"path": p, "isParser": PARSER_FILE_RE.search(_basename(p)) is not None} for p in paths]
    try:
        raw = scanner.scan_files(files)
    except scanner.ScanError as e:
        raise ScanError(e.message.strip() or "TypeScript scanner failed") from e
    except Exception as e:  # noqa: BLE001 — a crashed scan is "could not run", never "findings"
        raise ScanError(f"TypeScript scanner failed: {e}") from e
    by_file: dict[str, list[tuple[str, int]]] = {}
    for fd in raw:
        by_file.setdefault(fd["path"], []).append((fd["rule"], fd["line"]))
    findings = []
    for p in paths:
        hits = by_file.get(p)
        if hits:
            findings.extend(finalize(p, read_lines(p), hits))
    return findings


# --- driver -----------------------------------------------------------------

def git(args: list[str]) -> list[str]:
    try:
        r = subprocess.run(["git", *args], capture_output=True, check=False)
    except OSError:
        return []
    if r.returncode != 0:
        return []
    return split_lines(r.stdout.decode("utf-8", "replace"))


def detect_base() -> str | None:
    """A base ref to diff the current branch against for committed feature work."""
    head = git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    for ref in [*head, "origin/main", "origin/master", "main", "master"]:
        if git(["rev-parse", "--verify", "--quiet", ref]):
            return ref
    return None


def git_root() -> str | None:
    out = git(["rev-parse", "--show-toplevel"])
    return out[0] if out else None


def base_commit(base: str | None) -> str | None:
    """The commit this branch forked from, to diff committed work against."""
    ref = base or detect_base()
    if not ref:
        return None
    out = git(["merge-base", ref, "HEAD"])
    return out[0] if out else None


def changed_files(base: str | None) -> list[str]:
    # Change-set detection is cwd-sensitive: `git diff --name-only` reports
    # root-relative paths while `git ls-files --others` is limited to the cwd
    # subtree, so from a subdirectory the whole diff silently collapses to the
    # handful of untracked files below it. Anchor at the worktree root.
    root = git_root()
    if root:
        os.chdir(root)

    # Working-tree state (before any auto-commit hook runs).
    names = [
        *git(["diff", "--name-only", "--diff-filter=d", "HEAD"]),
        *git(["diff", "--name-only", "--diff-filter=d"]),
        *git(["ls-files", "--others", "--exclude-standard"]),
    ]
    # Committed work on this branch — so the gate still sees the implementation
    # even after a post-implement hook has staged + committed it. Diff against
    # the merge-base with the branch's base ref.
    mb = base_commit(base)
    if mb:
        names.extend(git(["diff", "--name-only", "--diff-filter=d", mb, "HEAD"]))

    seen: set[str] = set()
    out = []
    for n in names:
        if not n or n in seen:
            continue
        seen.add(n)
        # Spec Kit's installed tooling (these very scripts among it) is vendored,
        # not the project's code; a reinstall must not read as new findings.
        if n.startswith(".specify/"):
            continue
        p = norm_path(n)
        if suffix_of(p) in EXTENSIONS and is_file(p):
            out.append(p)
    return out


def walk(d: str, out: list[str]) -> None:
    try:
        entries = list(os.scandir(d))
    except OSError:
        return
    for e in entries:
        p = e.name if d == "." else f"{d}/{e.name}"
        try:
            directory = e.is_dir(follow_symlinks=False)
        except OSError:
            directory = False
        if directory:
            walk(p, out)
        elif suffix_of(e.name) in EXTENSIONS and is_file(p):
            out.append(p)


SKIP_PARTS = frozenset(["node_modules", "dist", "__pycache__", ".venv", "venv", "build"])


def expand(paths: list[str]) -> list[str]:
    out: list[str] = []
    for raw in paths:
        p = norm_path(raw)
        if is_dir(p):
            walk(p, out)
        elif suffix_of(p) in EXTENSIONS and is_file(p):
            out.append(p)
    return [p for p in out if not any(part in SKIP_PARTS for part in p.split("/"))]


def _utf16_key(s: str) -> bytes:
    """JS string order: UTF-16 code units."""
    return s.encode("utf-16-be", "surrogatepass")


def uniq_sorted(xs: list[str]) -> list[str]:
    return sorted(set(xs), key=_utf16_key)


def scan(targets: list[str]) -> list[tuple[str, str, int, str]]:
    py = [p for p in targets if suffix_of(p) in PY_EXTENSIONS]
    tsx = [p for p in targets if suffix_of(p) in TS_EXTENSIONS]
    findings = scan_python(py)
    if tsx:
        findings.extend(scan_typescript(tsx))
    return findings


def fingerprint(f: tuple[str, str, int, str], p: str) -> tuple[str, str, str]:
    """Identity of a finding across revisions — line numbers shift, text doesn't."""
    return (p, f[0], f[3])


def preexisting(targets: list[str], commit: str) -> set[tuple[str, str, str]]:
    """Fingerprints of the findings already present in `commit`'s copy of these files."""
    tmp = tempfile.mkdtemp(prefix="pdv-")
    try:
        restored: dict[str, str] = {}
        for p in targets:
            try:
                blob = subprocess.run(["git", "show", f"{commit}:{p}"], capture_output=True, check=False)
            except OSError:
                continue
            if blob.returncode != 0:
                continue  # added on this branch — all new
            dest = os.path.normpath(f"{tmp}/{p}")  # path.join: an absolute p stays under tmp
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(blob.stdout)
            restored[dest] = p
        if not restored:
            return set()
        return {fingerprint(f, restored.get(f[1], f[1]))
                for f in scan(sorted(restored, key=_utf16_key))}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def py_repr(s: str) -> str:
    """Python's repr() for a str, as the old driver printed it: only backslashes
    and the chosen quote are escaped (what the TS port's pyRepr does)."""
    q = '"' if ("'" in s and '"' not in s) else "'"
    body = s.replace("\\", "\\\\").replace(q, "\\" + q)
    return q + body + q


def cmd_checklist() -> int:
    for rule, title, why in CHECKLIST:
        print(f"{rule}\t{title}")
        print(f"\t{why}")
    return 0


def cmd_scan(argv: list[str]) -> int:
    base: str | None = None
    new_only = False
    paths: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--base":
            # The next token is only a ref if it looks like one. `--base
            # --new-only` used to swallow the flag as the ref: the scan then ran
            # without --new-only against a ref git cannot resolve, so a branch
            # whose files were already committed found no change set and exited
            # 4 — an empty-input answer to what is really a usage error.
            i += 1
            nxt = argv[i] if i < len(argv) else None
            if not nxt or nxt.startswith("-"):
                print("parse-dont-validate: --base needs a ref argument" +
                      (f", got {py_repr(nxt)}.\n" if nxt else ".\n") + USAGE, file=sys.stderr)
                return 2
            base = nxt
        elif arg.startswith("--base="):
            base = arg[len("--base="):]
            if not base:
                print(f"parse-dont-validate: --base needs a ref argument.\n{USAGE}", file=sys.stderr)
                return 2
        elif arg == "--new-only":
            new_only = True
        elif arg.startswith("-"):
            # An unrecognised flag used to fall through into `paths`, where it
            # resolved to no files and the scan printed a clean, empty run — a
            # typo in the invocation was indistinguishable from a passing gate.
            print(f"parse-dont-validate: unknown option {py_repr(arg)}.\n{USAGE}", file=sys.stderr)
            return 2
        else:
            paths.append(arg)
        i += 1

    # Zero files examined is never reported as a clean pass: an empty *result*
    # and an empty *input* are different answers and exit differently.
    if paths:
        targets = uniq_sorted(expand(paths))
        if not targets:
            print("parse-dont-validate: none of the given paths resolved to a "
                  f"{LANGS} file: {', '.join(paths)}\n"
                  "Nothing was examined — this is NOT a clean scan.", file=sys.stderr)
            return 3
    elif git_root() is None:
        print("parse-dont-validate: no paths given and this is not a git "
              "worktree, so there is no change set to scan.\n"
              "Nothing was examined — this is NOT a clean scan.", file=sys.stderr)
        return 3
    else:
        targets = uniq_sorted(changed_files(base))
        if not targets:
            print("parse-dont-validate: nothing scanned — the change set holds "
                  f"no {LANGS} files.\nThis is an empty input, not a "
                  "clean scan. It is the expected outcome only when this run "
                  f"genuinely wrote no {LANGS}; otherwise the "
                  "invocation is wrong.", file=sys.stderr)
            return 4

    skipped = 0
    commit: str | None = None
    try:
        findings = scan(targets)
        if new_only and findings:
            commit = base_commit(base)
            if commit is None:
                raise ScanError("--new-only needs a base ref to compare against and none "
                                "could be detected; pass --base <ref>.")
            old = preexisting(targets, commit)
            kept = [f for f in findings if fingerprint(f, f[1]) not in old]
            skipped = len(findings) - len(kept)
            findings = kept
    except ScanError as e:
        print(f"parse-dont-validate: {e}", file=sys.stderr)
        return 3

    if new_only and skipped:
        print(f"parse-dont-validate: ignored {skipped} pre-existing finding(s) "
              f"already present in {commit}.")
    if not findings:
        print(f"parse-dont-validate: clean — scanned {len(targets)} file(s), no anti-patterns.")
        return 0

    titles = {r: t for r, t, _ in CHECKLIST}
    findings.sort(key=lambda f: (_utf16_key(f[1]), f[2], f[0]))
    for rule, path, line, text in findings:
        print(f"{path}:{line}: {rule} {titles.get(rule, '')}")
        print(f"    {text}")
    print()
    print(f"parse-dont-validate: {len(findings)} finding(s). Fix each, or waive "
          "at the parser boundary with a `parse-dont-validate: allow PDVxxx` comment.")
    return 1


def main(argv: list[str]) -> int:
    if not argv:
        print(DOC)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd in ("--help", "-h", "help") or "--help" in rest or "-h" in rest:
        print(DOC)
        return 0
    if cmd == "checklist":
        return cmd_checklist()
    if cmd == "scan":
        return cmd_scan(rest)
    print(f"unknown command: {py_repr(cmd)} (expected 'checklist' or 'scan')", file=sys.stderr)
    return 2


if __name__ == "__main__":
    # bun always wrote UTF-8, whatever the locale.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
