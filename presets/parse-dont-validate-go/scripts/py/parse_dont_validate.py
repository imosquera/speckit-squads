#!/usr/bin/env python3
"""Parse, Don't Validate — deterministic anti-pattern scanner for Go (driver
and scanner in one file).

Python 3.11+, stdlib only; no Go toolchain needed. Go sources are scanned
in-process: a lexer blanks comments and the contents of string, raw string and
rune literals, checks bracket balance, finds func bodies, signatures and
type-parameter lists, then matches the rules on the sanitized text. See "Go"
below.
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
import tempfile

DOC = r'''Parse, Don't Validate — deterministic anti-pattern scanner (Go).

Enforces the "parse, don't validate" discipline: push untrusted data through a
parser at the boundary that returns a *more precise type*, instead of scattering
re-validation (`IsValid...`, defensive `if`s) across the call stack. A
validator says "this is fine, continue" and throws the proof away the instant it
returns; a parser (`func ParseEmail(s string) (Email, error)`) returns either a
precise type or an error, and the type carries the proof forward.

Go sources (`.go`) are scanned by an in-process lexer, not go/ast: it blanks
comments and string/raw-string/rune literal contents, checks that (), [] and
{} balance, and reads declarations from the sanitized text. An unterminated
literal or comment, or unbalanced brackets, fails the scan (exit 3) rather
than under-reporting. No Go toolchain is needed.

Never scanned: `_test.go` files, `vendor/`, `testdata/`, `node_modules/`,
`.specify/`. A generated file (`// Code generated ... DO NOT EDIT.`) is parsed
but yields no findings.

Parser modules — where `any`, raw deserialization and type assertions are
sanctioned (PDV001, PDV002, PDV004 are not reported there; PDV003 still is):
  * a package named `parse`, `parser`, `codec`, `dto` or `wire`;
  * a file named `*_parse.go` or `*_codec.go`.
An `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML` method is a
parser wherever it lives: PDV002 is not reported in its body, nor PDV001 in
its interface-fixed signature.

Runs under python3 (`#!/usr/bin/env python3`, 3.11+); stdlib only.

Subcommands
-----------
  checklist
      Print the discipline items an implementation audit must cover.

  scan [--base <ref>] [--new-only] [paths ...]
      Scan Go sources for parse-don't-validate anti-patterns.
      With explicit paths, scans exactly those. With no paths, scans the git
      change set: the working tree PLUS work already committed on the current
      branch (diffed against `--base`, or an auto-detected base ref —
      origin/HEAD, then origin/main/master, then main/master). Including
      committed work means the gate still fires after a post-implement hook has
      staged and committed the changes.

      `--new-only` subtracts the findings that already reproduce in the base
      ref's copy of the same files, so only findings this branch introduced are
      reported. Findings are matched by (file, rule, source text), not line
      number.

      Change-set detection always anchors at the git worktree root, so a scan
      started from a subdirectory sees the whole diff rather than the untracked
      files below it.

      Exit codes: 0 clean, 1 findings, 2 bad invocation (unknown option, or
      `--base` with no ref), 3 the scan could not run (unlexable source,
      given paths resolved to nothing, not a git worktree), 4 nothing was
      scanned because the change set holds no Go. A scan that examined zero files never exits 0 — an empty
      input is not a clean result.

Waivers
-------
Any finding can be suppressed with a trailing or preceding `//` line comment:

      v := raw.(map[string]any) // parse-dont-validate: allow PDV004 (boundary)

The rule id is required; the parenthetical reason is for humans. Waive at the
*parser boundary* — that is the one place untyped data is legitimate. A waiver
that leaks outside a parser is the bug this scheme exists to prevent.
'''

# --- discipline items -------------------------------------------------------

CHECKLIST: list[tuple[str, str, str]] = [
    ('PDV001', 'No dynamic-typing escape hatch',
     '`any` / `interface{}` in a func signature, struct field, var or type '
     'declaration erases the boundary. Untrusted input is `[]byte` / `string` / '
     '`io.Reader` handed straight to a parser, never `any` or `map[string]any` '
     'passed around domain code. (Type-parameter constraints — `[T any]` — are '
     'not flagged.)'),
    ('PDV002', 'Raw deserialization stays in a parser module',
     '`json.Unmarshal` / `json.NewDecoder` and the same for encoding/xml and '
     'yaml (gopkg.in/yaml.v2/v3, sigs.k8s.io/yaml) belong in a parser module '
     'that hands back a domain type built by a `ParseX` constructor, or in an '
     'UnmarshalJSON/Text/YAML/XML method body (a parser wherever it lives). A '
     'handler decoding a request body calls the parser instead.'),
    ('PDV003', 'No boolean validators',
     'A `func IsValidX(s string) bool` / `ValidateX` / `CheckX` / `HasX` that '
     'takes a string, []byte, map or any throws information away the instant '
     'it returns. Make it `func ParseX(s string) (X, error)`. Flagged '
     'everywhere, parser modules included.'),
    ('PDV004', 'Type assertions are checked',
     '`x.(T)` without comma-ok panics on bad input. Use `v, ok := x.(T)` or a '
     'type switch inside a parser that returns an error.'),
]

USAGE = 'usage: parse_dont_validate.py scan [--base <ref>] [--new-only] [paths ...]'

WAIVER_RE = re.compile(r'parse-dont-validate:\s*allow\s+(PDV\d{3})', re.IGNORECASE)

EXTENSIONS = {'.go'}
LANGS = 'Go'


class ScanError(Exception):
    pass


# Finding: dict with rule, path, line, text.

# --- path helpers (`./a//b/` is `a/b`) --------------------------------------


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
    except (OSError, ValueError) as e:
        # An unreadable file is a scan that could not run, never a clean one.
        raise ScanError(f'{p}: cannot read: {e}') from None
    return data.decode('utf-8-sig', errors='replace')


def waivers_for_line(lines: list[str], idx: int) -> set[str]:
    waived: set[str] = set()
    for probe in (idx, idx - 1):
        if probe < 0 or probe >= len(lines):
            continue
        for m in WAIVER_RE.finditer(lines[probe]):
            waived.add(m.group(1).upper())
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
        out.append({'rule': rule, 'path': p, 'line': line, 'text': text.strip()})
    return out


# --- Go: sanitizer --------------------------------------------------------------
#
# ponytail: a lexer plus declaration heuristics, not go/ast — the gate needs
# nothing but python3. Known ceiling:
#   * an `any` / `interface{}` inside a function body is flagged only on a
#     `var` or `type` line or in a func literal's signature; composite literals
#     (`[]any{a, b}`), conversions and struct literals there are not;
#   * comma-ok is recognised on one line (`v, ok := x.(T)`, `if v, ok :=
#     x.(T); ok {`); a comma-ok form split across lines is flagged;
#   * a parameter of func type (`f func(s string) int`) counts as raw input for
#     PDV003.


class GoSyntaxError(Exception):
    def __init__(self, offset: int, msg: str) -> None:
        super().__init__(msg)
        self.offset = offset
        self.msg = msg


def sanitize_go(src: str) -> str:
    """Same-length copy of `src` with comments and the contents of string, raw
    string and rune literals blanked to spaces. Quote characters and newlines
    are kept, so offsets and line numbers still line up and string positions
    can be read back from `src`."""
    out = list(src)
    n = len(src)
    i = 0

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != '\n' and out[k] != '\r':
                out[k] = ' '

    while i < n:
        c = src[i]
        if c == '/' and src.startswith('//', i):
            j = i
            while j < n and src[j] not in '\r\n':
                j += 1
            blank(i, j)
            i = j
        elif c == '/' and src.startswith('/*', i):
            j = src.find('*/', i + 2)
            if j == -1:
                raise GoSyntaxError(i, 'unterminated block comment')
            blank(i, j + 2)
            i = j + 2
        elif c == '`':
            j = src.find('`', i + 1)
            if j == -1:
                raise GoSyntaxError(i, 'unterminated raw string literal')
            blank(i + 1, j)
            i = j + 1
        elif c == '"' or c == "'":
            j = i + 1
            while True:
                if j >= n or src[j] in '\r\n':
                    kind = 'string' if c == '"' else 'rune'
                    raise GoSyntaxError(i, f'unterminated {kind} literal')
                if src[j] == '\\':
                    j += 2
                    continue
                if src[j] == c:
                    break
                j += 1
            blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return ''.join(out)


OPENERS = {'(': ')', '[': ']', '{': '}'}
CLOSERS = {')', ']', '}'}


def match_brackets(s: str) -> tuple[dict[int, int], list[int]]:
    """Opener offset → matching closer offset, and for every offset the offset
    of its innermost enclosing opener (-1 at top level). Raises on unbalanced
    brackets."""
    match: dict[int, int] = {}
    parent = [-1] * len(s)
    stack: list[int] = []
    for i, c in enumerate(s):
        parent[i] = stack[-1] if stack else -1
        if c in OPENERS:
            stack.append(i)
        elif c in CLOSERS:
            if not stack:
                raise GoSyntaxError(i, f"unmatched '{c}'")
            open_ = stack.pop()
            if OPENERS[s[open_]] != c:
                raise GoSyntaxError(i, f"'{c}' does not match '{s[open_]}'")
            match[open_] = i
    if stack:
        open_ = stack.pop()
        raise GoSyntaxError(open_, f"'{s[open_]}' was never closed")
    return match, parent


# --- Go: structure ---------------------------------------------------------------

PACKAGE_RE = re.compile(r'\bpackage\s+(\w+)')
GENERATED_RE = re.compile(r'^// Code generated .* DO NOT EDIT\.$')
PARSER_PACKAGES = {'parse', 'parser', 'codec', 'dto', 'wire'}
PARSER_FILE_SUFFIXES = ('_parse.go', '_codec.go')

# Deserializers whose output is an untyped bag unless a parser owns it.
DECODER_PACKAGES = {'encoding/json', 'encoding/xml', 'gopkg.in/yaml.v2',
                    'gopkg.in/yaml.v3', 'sigs.k8s.io/yaml'}

FUNC_RE = re.compile(r'\bfunc\b')
TYPE_PARAMS_RE = re.compile(r'\btype\s+\w+\s*\[')
WS = ' \t\r\n'


def is_generated(src: str) -> bool:
    """Go's rule: a `// Code generated … DO NOT EDIT.` line before the package clause."""
    for line in split_lines(src):
        if GENERATED_RE.match(line.rstrip()):
            return True
        if line.lstrip().startswith('package '):
            return False
    return False


def skip_ws(s: str, i: int) -> int:
    while i < len(s) and s[i] in WS:
        i += 1
    return i


def word_before(s: str, i: int) -> str:
    """The identifier ending just before offset `i` (whitespace skipped)."""
    j = i
    while j > 0 and s[j - 1] in WS:
        j -= 1
    k = j
    while k > 0 and (s[k - 1].isalnum() or s[k - 1] == '_'):
        k -= 1
    return s[k:j]


def func_parts(s: str, at: int, match: dict[int, int]) -> tuple[list[tuple[int, int]], tuple[int, int] | None, tuple[int, int] | None]:
    """For the `func` keyword at `at`: the type-parameter spans, the signature
    span (from `func` to the body brace) and the body span."""
    i = skip_ws(s, at + 4)
    tparams: list[tuple[int, int]] = []
    if i < len(s) and s[i] == '(':  # receiver, or a func literal's params
        i = skip_ws(s, match.get(i, i) + 1)
    j = i
    while j < len(s) and (s[j].isalnum() or s[j] == '_'):
        j += 1
    if j > i:  # a named func: optional type params, then params
        k = skip_ws(s, j)
        if k < len(s) and s[k] == '[' and k in match:
            tparams.append((k, match[k]))
            k = skip_ws(s, match[k] + 1)
        i = k
        if i < len(s) and s[i] == '(':
            i = match.get(i, i) + 1
    # Results, then the body: skip balanced ()/[] and struct{}/interface{}
    # types; the first other `{` opens the body. A newline at depth 0 after
    # the params ends a body-less declaration (or a func type).
    while i < len(s):
        c = s[i]
        if c in '([':
            i = match.get(i, i) + 1
            continue
        if c == '{':
            if word_before(s, i) in ('struct', 'interface'):
                i = match.get(i, i) + 1
                continue
            return tparams, (at, i), (i, match.get(i, i))
        if c in '\n;,)]}=' :
            return tparams, (at, i), None
        i += 1
    return tparams, (at, i), None


def decoder_names(src: str, s: str) -> set[str]:
    """Local names bound to a deserializer package by this file's imports."""
    names: set[str] = set()
    for m in re.finditer(r'\bimport\b', s):
        i = skip_ws(s, m.end())
        if i < len(s) and s[i] == '(':
            end = s.find(')', i)
        else:
            end = s.find('\n', i)
        end = len(s) if end == -1 else end
        for spec in re.finditer(r'(?:([A-Za-z_]\w*|\.)\s+)?"', s[i:end]):
            q = i + spec.end() - 1
            close = s.find('"', q + 1)
            path = src[q + 1:close]
            if path not in DECODER_PACKAGES:
                continue
            name = spec.group(1)
            if name is None:
                name = path.rsplit('/', 1)[-1].split('.', 1)[0]  # yaml.v3 → yaml
            if name not in ('_', '.'):
                names.add(name)
    return names


# --- Go: rules ---------------------------------------------------------------------

ANY_RE = re.compile(r'(?<![\w.])any\b|\binterface\s*\{\s*\}')
VALIDATOR_RE = re.compile(r'\bfunc\s*(\([^()]*\)\s*)?((?i:is|has|validate|check|valid)(?:[A-Z0-9_]\w*)?)\s*(?=[\[(])')
RAW_PARAM_RE = re.compile(r'\bstring\b|\[\]\s*byte\b|\bmap\s*\[|(?<![\w.])any\b|\binterface\s*\{\s*\}')
BOOL_RESULT_RE = re.compile(r'[ \t]*(?:bool|\([ \t]*(?:\w+[ \t]+)?bool[ \t]*\))[ \t]*(?:\{|\r|\n|$)')
ASSERT_RE = re.compile(r'(?<=[\w)\]])\s*\.\s*\(')
COMMA_OK_PREFIX_RE = re.compile(
    r'^\s*(?:\}\s*)?(?:(?:else\s+)?if\s+|switch\s+)?(?:var\s+)?[\w.]+\s*,\s*[\w.]+\s*(?::=|=)\s*[^,=]*$')
LOCAL_DECL_RE = re.compile(r'^\s*(?:var|type)\b')
# Unmarshaler methods ARE the parser: the decoding calls in their bodies are
# sanctioned (PDV002), and their signatures are fixed by the interface they
# implement — yaml.v2's `UnmarshalYAML(unmarshal func(interface{}) error)` —
# so PDV001 is not reported there either.
UNMARSHALER_RE = re.compile(r'\bfunc\s*\([^()]*\)\s*Unmarshal(?:JSON|Text|YAML|XML)\s*\(')


def go_hits(src: str, file_is_parser: bool) -> list[tuple[str, int]]:
    s = sanitize_go(src)
    match, parent = match_brackets(s)
    pkg = PACKAGE_RE.search(s)
    parser_module = file_is_parser or (pkg is not None and pkg.group(1) in PARSER_PACKAGES)

    starts = [0]
    for m in LINE_BREAK.finditer(s):
        starts.append(m.end())

    def line_of(at: int) -> int:
        return bisect.bisect_right(starts, at)

    def line_text(at: int) -> str:
        return s[starts[line_of(at) - 1]:at]

    # Function bodies, func signatures inside bodies, type-parameter lists.
    tparam_spans: list[tuple[int, int]] = []
    bodies: list[tuple[int, int]] = []
    sigs: list[tuple[int, int]] = []
    unmarshalers: list[tuple[int, int]] = []
    for m in UNMARSHALER_RE.finditer(s):
        _, sig, body = func_parts(s, m.start(), match)
        unmarshalers.append((m.start(), body[1] if body else sig[1]))
    for m in FUNC_RE.finditer(s):
        tps, sig, body = func_parts(s, m.start(), match)
        tparam_spans.extend(tps)
        if sig:
            sigs.append(sig)
        if body:
            bodies.append(body)
    for m in TYPE_PARAMS_RE.finditer(s):
        open_ = m.end() - 1
        tparam_spans.append((open_, match.get(open_, open_)))
    # `type ( Name[T any] … )` groups
    for m in re.finditer(r'\btype\s*\(', s):
        open_ = m.end() - 1
        for g in re.finditer(r'(?m)^[ \t]*\w+[ \t]*\[', s[open_:match.get(open_, open_)]):
            o = open_ + g.end() - 1
            tparam_spans.append((o, match.get(o, o)))

    def within(at: int, spans: list[tuple[int, int]]) -> bool:
        return any(a < at < b for a, b in spans)

    def embedded_element(at: int) -> bool:
        """Directly inside a non-empty `interface{ … }` as a type-set element
        (`interface{ ~int | any }`), not in a method spec's result
        (`Get() any`): no `(` before it on its line within the interface."""
        p = parent[at]
        if not (p >= 0 and s[p] == '{' and word_before(s, p) == 'interface'):
            return False
        start = max(p + 1, starts[line_of(at) - 1])
        return '(' not in s[start:at]

    hits: list[tuple[str, int]] = []

    # PDV001 — `any` / `interface{}` in declarations and signatures.
    for m in ANY_RE.finditer(s):
        at = m.start()
        if within(at, tparam_spans) or embedded_element(at) or within(at, unmarshalers):
            continue
        if within(at, bodies):
            # Inside a body only declarations count: a local var/type line or a
            # func literal's signature (the innermost of sig vs body wins).
            inner_sig = max((a for a, b in sigs if a < at < b), default=-1)
            inner_body = max((a for a, b in bodies if a < at < b), default=-1)
            if not (inner_sig > inner_body or LOCAL_DECL_RE.match(line_text(at))):
                continue
        hits.append(('PDV001', line_of(at)))

    # PDV002 — raw json/xml/yaml deserialization.
    names = decoder_names(src, s)
    if names:
        alt = '|'.join(re.escape(n) for n in sorted(names))
        for m in re.finditer(rf'(?<![\w.])(?:{alt})\s*\.\s*(?:Unmarshal|NewDecoder)\b', s):
            if within(m.start(), unmarshalers):
                continue
            hits.append(('PDV002', line_of(m.start())))

    # PDV003 — bool validators over a raw input.
    for m in VALIDATOR_RE.finditer(s):
        i = m.end()
        if s[i] == '[':
            i = skip_ws(s, match.get(i, i) + 1)
        if i >= len(s) or s[i] != '(' or i not in match:
            continue
        close = match[i]
        if RAW_PARAM_RE.search(s[i + 1:close]) and BOOL_RESULT_RE.match(s, close + 1):
            hits.append(('PDV003', line_of(m.start(2))))

    # PDV004 — type assertions without comma-ok (type switches are fine).
    for m in ASSERT_RE.finditer(s):
        open_ = m.end() - 1
        close = match.get(open_)
        if close is None or s[open_ + 1:close].strip() == 'type':
            continue
        before = line_text(m.start())
        rest = re.split(r'[\r\n]', s[close + 1:], maxsplit=1)[0].strip()
        if COMMA_OK_PREFIX_RE.match(before) and (rest == '' or rest.startswith(';')):
            continue
        hits.append(('PDV004', line_of(m.start())))

    if parser_module:
        hits = [h for h in hits if h[0] == 'PDV003']
    hits.sort(key=lambda h: (h[1], h[0]))
    return hits


def scan_go(paths: list[str]) -> list[dict]:
    findings: list[dict] = []
    for p in paths:
        text = read_text(p)
        if is_generated(text):
            continue
        try:
            hits = go_hits(text, basename(p).endswith(PARSER_FILE_SUFFIXES))
        except GoSyntaxError as e:
            line = len(LINE_BREAK.findall(text[:e.offset])) + 1
            raise ScanError(f'{p}:{line}: cannot lex Go source: {e.msg}') from None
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


# Vendored code and test fixtures are not the project's to fix; test files
# legitimately poke at raw data. None of them is ever scanned.
SKIP_PARTS = {'vendor', 'testdata', 'node_modules', '.specify'}


def vendored(p: str) -> bool:
    return p.endswith('_test.go') or any(part in SKIP_PARTS for part in p.split('/'))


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
    return sorted(set(xs))


def scan(targets: list[str]) -> list[dict]:
    return scan_go(targets)


def fingerprint(f: dict, p: str) -> tuple[str, str, str]:
    """Identity of a finding across revisions — line numbers shift, text doesn't."""
    return (p, f['rule'], f['text'])


def preexisting(targets: list[str], commit: str) -> set[tuple[str, str, str]]:
    """Fingerprints of the findings already present in `commit`'s copy of these files."""
    tmp = tempfile.mkdtemp(prefix='pdv-')
    try:
        restored: dict[str, str] = {}
        root = git_root()
        for p in targets:
            # `git show <commit>:<path>` takes a repo-root-relative path; an
            # explicit path may be cwd-relative or absolute.
            if root is None:
                continue
            rel = os.path.relpath(os.path.realpath(p), os.path.realpath(root))
            if rel.startswith('..'):
                continue
            try:
                blob = subprocess.run(['git', 'show', f'{commit}:{rel}'],
                                      capture_output=True, stdin=subprocess.DEVNULL)
            except OSError:
                continue
            if blob.returncode != 0:
                continue  # added on this branch — all new
            dest = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as fh:
                fh.write(blob.stdout)
            restored[dest] = p
        if not restored:
            return set()
        return {fingerprint(f, restored.get(f['path'], f['path']))
                for f in scan(sorted(restored))}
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
    findings.sort(key=lambda f: (f['path'], f['line'], f['rule']))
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
