#!/usr/bin/env python3
"""Parse, Don't Validate — deterministic anti-pattern scanner for Swift (driver
and scanner in one file).

Python 3.11+, stdlib only. Swift sources are scanned in-process: a lexer blanks
comments and string literals (keeping `\\(...)` interpolation code), checks
bracket balance, finds parser scopes, then matches the rules on the sanitized
text. See "Swift" below.

Regexes are compiled with re.ASCII and an explicit JavaScript-whitespace class
in place of `\\s`, so `\\w`, `\\b` and `\\s` mean exactly what they meant in the
TypeScript implementation this replaces.
"""

from __future__ import annotations
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import bisect
import os
import re
import shutil
import subprocess
import sys
import tempfile

DOC = r'''Parse, Don't Validate — deterministic anti-pattern scanner (Swift).

Enforces the "parse, don't validate" discipline: push untrusted data through a
parser at the boundary that returns a *more precise type*, instead of scattering
re-validation (`isValid...`, defensive `guard`s) across the call stack. A
validator says "this is fine, continue" and throws the proof away the instant it
returns; a parser (a throwing/failable `init`, or `Decodable`) returns either
a precise type or a typed error, and the type carries the proof forward. This
script gives the preset teeth: an implementer can't claim "no validators left"
while a `func isValidUser(_:) -> Bool` still sits in the diff.

Swift sources (`.swift`) are scanned by an in-process lexer, not an AST: it
blanks comments (nested `/* */` included) and string literals (`"..."`,
`"""..."""`, raw `#"..."#`) while keeping `\(...)` interpolation code,
checks that (), [] and {} balance, and finds parser scopes from declarations.
An unterminated string or comment, or unbalanced brackets, fails the scan
(exit 3) rather than under-reporting.

Parser scopes — where untyped data, casts and deserialization are sanctioned:
  * a file whose name says so (`*Parser*`, `*Parsing*`, `*Decod*`,
    `*Codec*`, `*Schema*`, `*DTO*`);
  * the body of a type named `*Parser*`, or a type/extension whose declaration
    conforms to `Decodable` or `Codable`;
  * the parameter list and body of `init(from:)`, `init(parsing:)`
    (incl. `init?`/`init!`) and any `func parse...`.

Runs under python3 (`#!/usr/bin/env python3`, 3.11+); stdlib only.

Subcommands
-----------
  checklist
      Print the discipline items an implementation audit must cover.

  scan [--base <ref>] [--new-only] [paths ...]
      Scan Swift sources for parse-don't-validate anti-patterns.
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
      files below it. Vendored trees (`.specify/`, `Pods/`, `Carthage/`,
      `.build/`, `DerivedData/`, `SourcePackages/`) are never scanned.

      Exit codes: 0 clean, 1 findings, 2 bad invocation (unknown option, or
      `--base` with no ref), 3 the scan could not run (unlexable source,
      given paths resolved to nothing, not a git worktree), 4 nothing was
      scanned because the change set holds no Swift. A scan that examined zero
      files never exits 0 — an empty input is not a clean result.

Waivers
-------
Any finding can be suppressed with a trailing or preceding `//` line comment:

      let raw = json as! [String: String] // parse-dont-validate: allow PDV004 (boundary)

The rule id is required; the parenthetical reason is for humans. Waive at the
*parser boundary* — that is the one place untyped data is legitimate. A waiver
that leaks outside a parser scope is the bug this scheme exists to prevent.
'''

# --- discipline items -------------------------------------------------------

CHECKLIST: list[tuple[str, str, str]] = [
    ('PDV001', 'No dynamic-typing escape hatch',
     '`Any` / `AnyObject` (and `[String: Any]` bags) erase the boundary. Untrusted '
     'input is `Data` handed straight to a parser, never `Any` passed around '
     'domain code. (`AnyObject` as a class constraint — `protocol P: AnyObject`, '
     '`<T: AnyObject>`, `& AnyObject` — is not flagged.)'),
    ('PDV002', 'Untyped deserialization stays at a parser boundary',
     '`JSONSerialization` / `PropertyListSerialization` / `unarchiveObject` and '
     '`decode([String: …].self, …)` produce untyped bags. Keep them inside a '
     'parser scope that hands back a domain type; decode `Decodable` domain '
     'types instead.'),
    ('PDV003', 'No boolean validators',
     'A `func isValid…(…) -> Bool` / `validate…` / `checkValid…` throws information '
     'away the instant it returns. Make it a throwing or failable `init` that '
     'returns the parsed type. Flagged everywhere, parser scopes included.'),
    ('PDV004', 'Force casts only inside parser scopes',
     '`x as! T` forges a type the compiler never granted and traps on bad input. '
     'Use `as?` inside a parser that throws a typed error.'),
    ('PDV005', 'No trapping on untrusted input',
     '`try!` turns a parse failure into a crash. Propagate the typed error '
     '(`try`) or handle it. Flagged everywhere, parser scopes included — a parser '
     'that traps is not a parser.'),
]

USAGE = 'usage: parse_dont_validate.py scan [--base <ref>] [--new-only] [paths ...]'

# JavaScript's `\s` (WhiteSpace + LineTerminator), and what String.trim() strips.
JS_WS_CHARS = ('\t\n\v\f\r          '
               '        　﻿')
_S = '[' + re.escape(JS_WS_CHARS) + ']'


def rx(pattern: str, flags: int = 0) -> re.Pattern[str]:
    """Compile a JS-flavoured regex: ASCII `\\w`/`\\b`/`\\d`, JS `\\s`."""
    return re.compile(pattern.replace(r'\s', _S), re.ASCII | flags)


def js_trim(s: str) -> str:
    return s.strip(JS_WS_CHARS)


WAIVER_RE = rx(r'parse-dont-validate:\s*allow\s+(PDV\d{3})', re.IGNORECASE)

# A parser boundary file — the sanctioned home for casts and raw
# deserialization. Deliberately NOT `model`: `*ViewModel.swift` is everywhere
# in an iOS app and must not be exempt.
PARSER_FILE_RE = rx(r'(pars(e|er|ing)|decod|codec|schema|dto)', re.IGNORECASE)

EXTENSIONS = {'.swift'}
LANGS = 'Swift'


class ScanError(Exception):
    pass


# Finding: dict with rule, path, line, text. Hit: (rule, line).

# --- path helpers (pathlib semantics: `./a//b/` is `a/b`) --------------------


def norm_path(p: str) -> str:
    if p == '':
        return '.'
    absolute = p.startswith('/')
    parts = [s for s in p.split('/') if s not in ('', '.')]
    joined = '/'.join(parts)
    if absolute:
        return '/' + joined
    return '.' if joined == '' else joined


def basename(p: str) -> str:
    """node's path.basename: trailing slashes ignored."""
    stripped = p.rstrip('/')
    if stripped == '':
        return ''
    return stripped.rsplit('/', 1)[-1]


def suffix_of(p: str) -> str:
    name = basename(p)
    i = name.rfind('.')
    return name[i:] if 0 < i < len(name) - 1 else ''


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


# Swift's own line breaks; the scanner numbers lines the same way.
LINE_BREAK = re.compile(r'\r\n|\r|\n')


def split_lines(text: str) -> list[str]:
    if text == '':
        return []
    lines = LINE_BREAK.split(text)
    if lines[-1] == '':
        lines.pop()
    return lines


def read_text(p: str) -> str:
    try:
        with open(p, 'rb') as fh:
            data = fh.read()
    except (OSError, ValueError):
        return ''
    # TextDecoder('utf-8') strips a leading BOM and replaces invalid bytes.
    return data.decode('utf-8-sig', errors='replace')


def u16_key(s: str) -> bytes:
    """Sort key reproducing JavaScript's UTF-16 code-unit string order."""
    return s.encode('utf-16-be', errors='surrogatepass')


def to_utf16_units(s: str) -> str:
    """The string as JavaScript indexes it: each non-BMP character split into its
    two surrogate code units. The lexer runs on this view so every offset, every
    fixed-width lookahead window and every blanked width (two spaces per emoji)
    is the one the TypeScript scanner measured."""
    if all(ord(c) <= 0xFFFF for c in s):
        return s
    out = []
    for c in s:
        o = ord(c)
        if o > 0xFFFF:
            o -= 0x10000
            out.append(chr(0xD800 + (o >> 10)))
            out.append(chr(0xDC00 + (o & 0x3FF)))
        else:
            out.append(c)
    return ''.join(out)


def waivers_for_line(lines: list[str], idx: int) -> set[str]:
    waived: set[str] = set()
    for probe in (idx, idx - 1):
        if probe < 0 or probe >= len(lines):
            continue
        for m in WAIVER_RE.finditer(lines[probe]):
            waived.add((m.group(1) or '').upper())
    return waived


def finalize(p: str, lines: list[str], raw: list[tuple[str, int]]) -> list[dict]:
    """Apply waivers and attach source text to (rule, line) pairs."""
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for rule, line in raw:
        key = (rule, line)
        if key in seen:
            continue
        seen.add(key)
        if rule in waivers_for_line(lines, line - 1):
            continue
        text = lines[line - 1] if 0 <= line - 1 < len(lines) else ''
        out.append({'rule': rule, 'path': p, 'line': line, 'text': js_trim(text)})
    return out


# --- Swift: sanitizer ---------------------------------------------------------
#
# ponytail: no Swift AST parser runs under stdlib Python, so this is a lexer plus
# declaration heuristics, not SwiftSyntax. Known ceiling:
#   * bare regex literals (`/[a-z]+/`, Swift 5.7) are lexed as code, so a regex
#     holding `"`, `//` or an unbalanced bracket can mis-lex or fail the scan;
#   * `#if` branches that each open a brace (`#if A class X: P { #else class X {
#     #endif`) unbalance the braces and fail the scan (exit 3);
#   * parser scopes come from the declaration header text, so a conformance
#     added through a typealias or a macro is not seen;
#   * force unwraps (`x!`) are not flagged: telling a decoded/untrusted value's
#     `!` from every other postfix `!` needs type information.
# Upgrade path: a SwiftSyntax-based helper built by `swift build`, if the gate
# ever needs to be exact.


class SwiftSyntaxError(Exception):
    def __init__(self, offset: int, msg: str) -> None:
        super().__init__(msg)
        self.offset = offset
        self.msg = msg


_RAW_STRING_START = re.compile(r'#+"')


def sanitize_swift(src: str) -> str:
    """Same-length copy of `src` with comments and string-literal contents
    blanked to spaces (newlines kept, so offsets and line numbers still line
    up). The code inside `\\(...)` interpolations is kept, so `"\\(try! f())"`
    is still scanned."""
    out = list(src)
    n = len(src)

    def at(i: int) -> str:
        return src[i] if 0 <= i < n else ''

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != '\n' and out[k] != '\r':
                out[k] = ' '

    def code(i: int, interp: bool) -> int:
        """Code from `i`; with `interp`, stop at the `)` closing an interpolation."""
        depth = 0
        while i < n:
            c = src[i]
            if c == '/' and at(i + 1) == '/':
                j = i
                while j < n and src[j] != '\n' and src[j] != '\r':
                    j += 1
                blank(i, j)
                i = j
                continue
            if c == '/' and at(i + 1) == '*':
                start = i
                nest = 0
                while True:
                    if i >= n:
                        raise SwiftSyntaxError(start, 'unterminated block comment')
                    if src.startswith('/*', i):
                        nest += 1
                        i += 2
                    elif src.startswith('*/', i):
                        nest -= 1
                        i += 2
                    else:
                        i += 1
                    if nest <= 0:
                        break
                blank(start, i)
                continue
            if c == '"' or (c == '#' and _RAW_STRING_START.match(src, i, i + 16)):
                i = string(i)
                continue
            if interp:
                if c == '(':
                    depth += 1
                elif c == ')':
                    if depth == 0:
                        return i
                    depth -= 1
            i += 1
        if interp:
            raise SwiftSyntaxError(n, 'unterminated string interpolation')
        return n

    def string(i: int) -> int:
        """One string literal starting at `i` (its `#`s or quote); index past it."""
        h = 0
        while at(i + h) == '#':
            h += 1
        q = i + h
        multi = src.startswith('"""', q)
        hashes = '#' * h
        close = ('"""' if multi else '"') + hashes
        j = q + (3 if multi else 1)
        seg = i
        while True:
            if j >= n:
                raise SwiftSyntaxError(i, 'unterminated string literal')
            c = src[j]
            if not multi and (c == '\n' or c == '\r'):
                raise SwiftSyntaxError(i, 'unterminated string literal')
            if c == '\\' and src.startswith(hashes, j + 1):
                k = j + 1 + h
                if at(k) == '(':
                    blank(seg, k + 1)
                    end = code(k + 1, True)
                    seg = end
                    j = end + 1
                else:
                    j = k + 1
                continue
            if src.startswith(close, j):
                blank(seg, j + len(close))
                return j + len(close)
            j += 1

    code(0, False)
    return ''.join(out)


OPENERS = {'(': ')', '[': ']', '{': '}'}
CLOSERS = {')', ']', '}'}


def match_brackets(s: str) -> dict[int, int]:
    """Opener offset → matching closer offset; raises on unbalanced brackets."""
    match: dict[int, int] = {}
    stack: list[int] = []
    for i, c in enumerate(s):
        if c in OPENERS:
            stack.append(i)
        elif c in CLOSERS:
            if not stack:
                raise SwiftSyntaxError(i, f"unmatched '{c}'")
            open_ = stack.pop()
            if OPENERS[s[open_]] != c:
                raise SwiftSyntaxError(i, f"'{c}' does not match '{s[open_]}'")
            match[open_] = i
    if stack:
        open_ = stack.pop()
        raise SwiftSyntaxError(open_, f"'{s[open_]}' was never closed")
    return match


# --- Swift: parser scopes -------------------------------------------------------

DECL_KEYWORDS = rx(r'\b(func|var|let|init|deinit|subscript|case|typealias|struct|class|enum|protocol|extension|actor|static)\b')
NOT_TYPE_NAMES = {'func', 'var', 'let', 'init', 'deinit', 'subscript', 'override', 'final'}
TYPE_DECL_RE = rx(r'\b(struct|class|enum|actor|extension)\s+([A-Za-z_][\w.]*)')
PARSER_NAME_RE = rx(r'Parser')
DECODABLE_RE = rx(r'\b(Decodable|Codable)\b')
FN_RE = rx(r'\binit[?!]?\s*(<[^>{}]*>)?\s*\(\s*(from|parsing)\b|\bfunc\s+parse\w*\s*(<[^>{}]*>)?\s*\(')


def body_after(s: str, from_: int, match: dict[int, int]) -> tuple[int, int] | None:
    """Body `{`…`}` of a declaration whose header runs from `from_`; None if it has none."""
    brace = s.find('{', from_)
    if brace == -1:
        return None
    header = s[from_:brace]
    if '}' in header or ';' in header or DECL_KEYWORDS.search(header):
        return None
    end = match.get(brace)
    return None if end is None else (brace, end)


def parser_scopes(s: str, match: dict[int, int]) -> list[tuple[int, int]]:
    """Offset ranges (exclusive of their ends) that are parser scopes."""
    scopes: list[tuple[int, int]] = []
    for m in TYPE_DECL_RE.finditer(s):
        name = m.group(2)
        if name in NOT_TYPE_NAMES:
            continue
        from_ = m.end()
        brace = s.find('{', from_)
        if brace == -1:
            continue
        header = s[from_:brace]
        if '}' in header or ';' in header:
            continue
        if not PARSER_NAME_RE.search(name) and not DECODABLE_RE.search(header):
            continue
        end = match.get(brace)
        if end is not None:
            scopes.append((brace, end))
    for m in FN_RE.finditer(s):
        open_ = s.find('(', m.start())
        close = match.get(open_)
        if close is None:
            continue
        # From the parameter list on: the parser's input type (`[String: Any]`,
        # `Any`) is the boundary itself.
        body = body_after(s, close + 1, match)
        if body:
            scopes.append((open_, body[1]))
    return scopes


# --- Swift: rules ----------------------------------------------------------------

_CC_KEYWORD = rx(r'\b(protocol|where)\b')
_CC_GENERIC = rx(r'[<,]\s*\w+\s*:\s*\Z')  # `<T: AnyObject>`
_CC_AMP_BEFORE = rx(r'&\s*\Z')
_CC_AMP_AFTER = rx(r'\s*&')


def is_class_constraint(s: str, at: int, length: int) -> bool:
    """`AnyObject` used as a class constraint rather than as a value type."""
    line_start = max(s.rfind('\n', 0, at), s.rfind('\r', 0, at)) + 1
    before = s[line_start:at]
    if _CC_KEYWORD.search(before):
        return True
    if _CC_GENERIC.search(before):
        return True
    if _CC_AMP_BEFORE.search(before) or _CC_AMP_AFTER.match(s[at + length:at + length + 8]):
        return True
    return False


VALIDATOR_RE = rx(r'\bfunc\s+(isValid\w*|validate\w*|checkValid\w*)\s*(<[^>{}]*>)?\s*\(')
RETURNS_BOOL_RE = rx(r'\s*(async\s+)?((re)?throws(\s*\([^)]*\))?\s+)?(async\s+)?->\s*(Swift\.)?Bool\b(?!\s*[?!.<])')
ANY_RE = rx(r'(?<![\w.])Any\b')
ANYOBJECT_RE = rx(r'(?<![\w.])AnyObject\b')
DESER_RE = rx(r'\b(JSONSerialization|PropertyListSerialization)\b|\bunarchiveObject\s*\(|\.decode\s*\(\s*\[\s*String\s*:')
FORCE_CAST_RE = rx(r'\bas!')
TRY_BANG_RE = rx(r'\btry!')


def swift_hits(src: str, file_is_parser: bool) -> list[tuple[str, int]]:
    s = sanitize_swift(src)
    match = match_brackets(s)
    scopes = [] if file_is_parser else parser_scopes(s, match)

    def in_parser(at: int) -> bool:
        return file_is_parser or any(a < at < b for a, b in scopes)

    starts = [0]
    for m in LINE_BREAK.finditer(s):
        starts.append(m.end())

    def line_of(at: int) -> int:
        return bisect.bisect_right(starts, at)

    hits: list[tuple[str, int]] = []

    def outside(rule: str, regex: re.Pattern[str], skip=None) -> None:
        for m in regex.finditer(s):
            at = m.start()
            if in_parser(at) or (skip is not None and skip(at, len(m.group(0)))):
                continue
            hits.append((rule, line_of(at)))

    outside('PDV001', ANY_RE)
    outside('PDV001', ANYOBJECT_RE, lambda at, length: is_class_constraint(s, at, length))
    outside('PDV002', DESER_RE)
    for m in VALIDATOR_RE.finditer(s):
        open_ = m.end() - 1
        close = match.get(open_)
        if close is not None and RETURNS_BOOL_RE.match(s[close + 1:close + 200]):
            hits.append(('PDV003', line_of(m.start())))
    outside('PDV004', FORCE_CAST_RE)
    for m in TRY_BANG_RE.finditer(s):
        hits.append(('PDV005', line_of(m.start())))

    hits.sort(key=lambda h: (h[1], u16_key(h[0])))
    return hits


def scan_swift(paths: list[str]) -> list[dict]:
    findings: list[dict] = []
    for p in paths:
        text = read_text(p)
        units = to_utf16_units(text)
        try:
            hits = swift_hits(units, bool(PARSER_FILE_RE.search(basename(p))))
        except SwiftSyntaxError as e:
            line = len(LINE_BREAK.findall(units[:e.offset])) + 1
            raise ScanError(f'{p}:{line}: cannot lex Swift source: {e.msg}') from None
        findings.extend(finalize(p, split_lines(text), hits))
    return findings


# --- driver -----------------------------------------------------------------


def git(args: list[str]) -> list[str]:
    try:
        r = subprocess.run(['git', *args], capture_output=True, stdin=subprocess.DEVNULL)
    except OSError:
        return []
    if r.returncode != 0:
        return []
    return split_lines(r.stdout.decode('utf-8', errors='replace'))


def detect_base() -> str | None:
    """A base ref to diff the current branch against for committed feature work."""
    head = git(['symbolic-ref', '--short', 'refs/remotes/origin/HEAD'])
    for ref in [*head, 'origin/main', 'origin/master', 'main', 'master']:
        if git(['rev-parse', '--verify', '--quiet', ref]):
            return ref
    return None


def git_root() -> str | None:
    out = git(['rev-parse', '--show-toplevel'])
    return out[0] if out else None


def base_commit(base: str | None) -> str | None:
    """The commit this branch forked from, to diff committed work against."""
    ref = base or detect_base()
    if not ref:
        return None
    out = git(['merge-base', ref, 'HEAD'])
    return out[0] if out else None


# Vendored or generated trees: CocoaPods, Carthage, SwiftPM checkouts, Xcode
# derived data. Their code is not the project's to fix.
SKIP_PARTS = {'Pods', 'Carthage', '.build', 'DerivedData', 'SourcePackages', 'node_modules'}


def vendored(p: str) -> bool:
    return any(part in SKIP_PARTS for part in p.split('/'))


def changed_files(base: str | None) -> list[str]:
    # Change-set detection is cwd-sensitive: `git diff --name-only` reports
    # root-relative paths while `git ls-files --others` is limited to the cwd
    # subtree, so from a subdirectory the whole diff silently collapses to the
    # handful of untracked files below it. Anchor at the worktree root.
    root = git_root()
    if root:
        os.chdir(root)

    # Working-tree state (before any auto-commit hook runs).
    names: list[str] = [
        *git(['diff', '--name-only', '--diff-filter=d', 'HEAD']),
        *git(['diff', '--name-only', '--diff-filter=d']),
        *git(['ls-files', '--others', '--exclude-standard']),
    ]
    # Committed work on this branch — so the gate still sees the implementation
    # even after a post-implement hook has staged + committed it. Diff against
    # the merge-base with the branch's base ref.
    mb = base_commit(base)
    if mb:
        names.extend(git(['diff', '--name-only', '--diff-filter=d', mb, 'HEAD']))

    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        if not n or n in seen:
            continue
        seen.add(n)
        # Spec Kit's installed tooling (these very scripts among it) is vendored,
        # not the project's code; a reinstall must not read as new findings.
        if n.startswith('.specify/'):
            continue
        p = norm_path(n)
        if vendored(p):
            continue
        if suffix_of(p) in EXTENSIONS and is_file(p):
            out.append(p)
    return out


def walk(directory: str, out: list[str]) -> None:
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for e in entries:
        p = e.name if directory == '.' else f'{directory}/{e.name}'
        try:
            is_directory = e.is_dir(follow_symlinks=False)
        except OSError:
            is_directory = False
        if is_directory:
            walk(p, out)
        elif suffix_of(e.name) in EXTENSIONS and is_file(p):
            out.append(p)


def expand(paths: list[str]) -> list[str]:
    out: list[str] = []
    for raw in paths:
        p = norm_path(raw)
        if is_dir(p):
            walk(p, out)
        elif suffix_of(p) in EXTENSIONS and is_file(p):
            out.append(p)
    return [p for p in out if not vendored(p)]


def uniq_sorted(xs: list[str]) -> list[str]:
    return sorted(set(xs), key=u16_key)


def scan(targets: list[str]) -> list[dict]:
    return scan_swift(targets)


def fingerprint(f: dict, p: str) -> tuple[str, str, str]:
    """Identity of a finding across revisions — line numbers shift, text doesn't."""
    return (p, f['rule'], f['text'])


def preexisting(targets: list[str], commit: str) -> set[tuple[str, str, str]]:
    """Fingerprints of the findings already present in `commit`'s copy of these files."""
    tmp = tempfile.mkdtemp(prefix='pdv-')
    try:
        restored: dict[str, str] = {}
        for p in targets:
            try:
                blob = subprocess.run(['git', 'show', f'{commit}:{p}'],
                                      capture_output=True, stdin=subprocess.DEVNULL)
            except OSError:
                continue
            if blob.returncode != 0:
                continue  # added on this branch — all new
            dest = os.path.join(tmp, p)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as fh:
                fh.write(blob.stdout)
            restored[dest] = p
        if not restored:
            return set()
        return {fingerprint(f, restored.get(f['path'], f['path']))
                for f in scan(sorted(restored, key=u16_key))}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def py_repr(s: str) -> str:
    """repr()-style quoting of a user-supplied argument in error messages."""
    q = '"' if ("'" in s and '"' not in s) else "'"
    body = s.replace('\\', '\\\\').replace(q, '\\' + q)
    return q + body + q


def cmd_checklist() -> int:
    for rule, title, why in CHECKLIST:
        print(f'{rule}\t{title}')
        print(f'\t{why}')
    return 0


def eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def cmd_scan(argv: list[str]) -> int:
    base: str | None = None
    new_only = False
    paths: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--base':
            # The next token is only a ref if it looks like one. `--base
            # --new-only` used to swallow the flag as the ref: the scan then ran
            # without --new-only against a ref git cannot resolve, so a branch
            # whose files were already committed found no change set and exited
            # 4 — an empty-input answer to what is really a usage error.
            i += 1
            nxt = argv[i] if i < len(argv) else None
            if not nxt or nxt.startswith('-'):
                eprint('parse-dont-validate: --base needs a ref argument' +
                       (f', got {py_repr(nxt)}.\n' if nxt else '.\n') + USAGE)
                return 2
            base = nxt
        elif arg.startswith('--base='):
            base = arg[len('--base='):]
            if not base:
                eprint(f'parse-dont-validate: --base needs a ref argument.\n{USAGE}')
                return 2
        elif arg == '--new-only':
            new_only = True
        elif arg.startswith('-'):
            # An unrecognised flag used to fall through into `paths`, where it
            # resolved to no files and the scan printed a clean, empty run — a
            # typo in the invocation was indistinguishable from a passing gate.
            eprint(f'parse-dont-validate: unknown option {py_repr(arg)}.\n{USAGE}')
            return 2
        else:
            paths.append(arg)
        i += 1

    # Zero files examined is never reported as a clean pass: an empty *result*
    # and an empty *input* are different answers and exit differently.
    if paths:
        targets = uniq_sorted(expand(paths))
        if not targets:
            eprint('parse-dont-validate: none of the given paths resolved to a '
                   f'{LANGS} file: {", ".join(paths)}\n'
                   'Nothing was examined — this is NOT a clean scan.')
            return 3
    elif git_root() is None:
        eprint('parse-dont-validate: no paths given and this is not a git '
               'worktree, so there is no change set to scan.\n'
               'Nothing was examined — this is NOT a clean scan.')
        return 3
    else:
        targets = uniq_sorted(changed_files(base))
        if not targets:
            eprint('parse-dont-validate: nothing scanned — the change set holds '
                   f'no {LANGS} files.\nThis is an empty input, not a '
                   'clean scan. It is the expected outcome only when this run '
                   f'genuinely wrote no {LANGS}; otherwise the '
                   'invocation is wrong.')
            return 4

    skipped = 0
    commit: str | None = None
    try:
        findings = scan(targets)
        if new_only and findings:
            commit = base_commit(base)
            if commit is None:
                raise ScanError('--new-only needs a base ref to compare against and none '
                                'could be detected; pass --base <ref>.')
            old = preexisting(targets, commit)
            kept = [f for f in findings if fingerprint(f, f['path']) not in old]
            skipped = len(findings) - len(kept)
            findings = kept
    except ScanError as e:
        eprint(f'parse-dont-validate: {e}')
        return 3

    if new_only and skipped:
        print(f'parse-dont-validate: ignored {skipped} pre-existing finding(s) '
              f'already present in {commit}.')
    if not findings:
        print(f'parse-dont-validate: clean — scanned {len(targets)} file(s), no anti-patterns.')
        return 0

    titles = {r: t for r, t, _ in CHECKLIST}
    findings.sort(key=lambda f: (u16_key(f['path']), f['line'], u16_key(f['rule'])))
    for f in findings:
        print(f"{f['path']}:{f['line']}: {f['rule']} {titles.get(f['rule'], '')}")
        print(f"    {f['text']}")
    print()
    print(f'parse-dont-validate: {len(findings)} finding(s). Fix each, or waive '
          'at the parser boundary with a `parse-dont-validate: allow PDVxxx` comment.')
    return 1


def main(argv: list[str]) -> int:
    if not argv:
        print(DOC)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd in ('--help', '-h', 'help') or '--help' in rest or '-h' in rest:
        print(DOC)
        return 0
    if cmd == 'checklist':
        return cmd_checklist()
    if cmd == 'scan':
        return cmd_scan(rest)
    eprint(f"unknown command: {py_repr(cmd)} (expected 'checklist' or 'scan')")
    return 2


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    sys.exit(main(sys.argv[1:]))
