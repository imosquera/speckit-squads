#!/usr/bin/env python3
"""Parse, Don't Validate — TypeScript AST scanner.

Parses with tree-sitter (`tree-sitter` + `tree-sitter-typescript`, TS/TSX) and
walks the real syntax tree — no regex. The driver (`parse_dont_validate.py`,
next to this file) imports `scan_files()` and runs it in-process; run as a
script, it reads a JSON job on stdin:

    { "files": [ { "path": "src/user.ts", "isParser": false }, ... ] }

and writes findings to stdout:

    { "findings": [ { "rule": "PDV004", "path": "src/user.ts", "line": 12 }, ... ] }

Waiver comments and result presentation are handled by the driver; this
scanner only reports structural findings. It never prints an empty findings
list for an input it could not use: a missing/empty/malformed job, file
arguments (which it ignores), an unreadable or unparseable source, or a parser
it cannot load all exit non-zero with a message on stderr. An empty result and
an empty input must not look alike.

The scan is syntax only, so it needs no TypeScript at all (issue #115): the
project may have TS 7, TS 5, or none. tree-sitter is never resolved from the
project — a pinned copy is used from a machine-level cache that the first run
fills with `uv pip install --target` (never `.specify/`, which consumers
commit, and never the project's dependencies).
"""

from __future__ import annotations

import bisect
import json
import os
import re
import shutil
import subprocess
import sys

TS_PKG = "tree-sitter"
TS_VERSION = "0.27.0"
TSL_PKG = "tree-sitter-typescript"
TSL_VERSION = "0.23.2"
PINS = (f"{TS_PKG}=={TS_VERSION}", f"{TSL_PKG}=={TSL_VERSION}")


class ScanError(Exception):
    """A per-file or setup failure, carrying the exit code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _fail(code: int, msg: str) -> None:
    sys.stderr.write(msg + "\n")
    sys.exit(code)


# --- loading the parser -----------------------------------------------------

def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    # Per interpreter: tree-sitter ships a compiled extension per CPython
    # version, and one --target shared by two interpreters would overwrite it.
    return os.path.join(base, "speckit-squads", "pdv",
                        f"python{sys.version_info[0]}.{sys.version_info[1]}")


def _pinned(target: str) -> bool:
    return all(os.path.isdir(os.path.join(target, f"{name.replace('-', '_')}-{ver}.dist-info"))
               for name, ver in ((TS_PKG, TS_VERSION), (TSL_PKG, TSL_VERSION)))


def _install(target: str) -> None:
    os.makedirs(target, exist_ok=True)
    cmds = []
    uv = shutil.which("uv")
    if uv:
        cmds.append([uv, "pip", "install", "--quiet", "--target", target,
                     "--python", sys.executable, *PINS])
    cmds.append([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                 "--target", target, *PINS])
    for cmd in cmds:
        try:
            # cwd is the cache, so a consumer project's uv/pip config never applies.
            subprocess.run(cmd, cwd=target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=120, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
        if _pinned(target):
            return


_LANGS: dict[str, object] | None = None
_PARSERS: dict[str, object] = {}


def load_parser() -> dict[str, object]:
    """The pinned tree-sitter languages, installing them into the cache first if need be."""
    global _LANGS
    if _LANGS is not None:
        return _LANGS
    target = cache_dir()
    if not _pinned(target):
        try:
            _install(target)
        except OSError:
            pass  # reported below
    if not _pinned(target):
        raise ScanError(3, f"cannot scan TypeScript — {' and '.join(PINS)} are not in {target} and "
                           f"`uv pip install` could not install them there. Run `uv pip install "
                           f"--target {target} --python {sys.executable} {' '.join(PINS)}` and re-run.")
    if target not in sys.path:
        sys.path.insert(0, target)
    try:
        import tree_sitter  # noqa: PLC0415
        import tree_sitter_typescript  # noqa: PLC0415
        _LANGS = {
            "ts": tree_sitter.Language(tree_sitter_typescript.language_typescript()),
            "tsx": tree_sitter.Language(tree_sitter_typescript.language_tsx()),
        }
    except Exception as e:  # noqa: BLE001
        raise ScanError(3, f"cannot scan TypeScript — {TS_PKG} failed to load: {e}") from e
    return _LANGS


def _parser(kind: str):
    p = _PARSERS.get(kind)
    if p is None:
        lang = load_parser()[kind]
        import tree_sitter  # noqa: PLC0415
        p = tree_sitter.Parser(lang)
        _PARSERS[kind] = p
    return p


# --- rules ------------------------------------------------------------------

# Casts to these types are ordinary structural narrowing (built-ins, DOM/BOM,
# standard-library globals), NOT domain-brand forging — PDV004 ignores them.
# A cast to a project brand like `Email`/`UserId` is not in this set and still
# flags outside a parser module.
IGNORE = frozenset([
    # language / utility types
    "String", "Number", "Boolean", "Array", "Object", "Record", "Readonly",
    "Partial", "Required", "Pick", "Omit", "Promise", "Error", "Function",
    "Date", "RegExp", "Map", "Set", "WeakMap", "WeakSet", "Symbol", "BigInt",
    "ArrayBuffer", "DataView", "Uint8Array", "Int8Array", "Uint16Array",
    "Uint32Array", "Float32Array", "Float64Array",
    # DOM / BOM / web-platform globals
    "Node", "Element", "Event", "EventTarget", "Document", "Window", "Text",
    "Blob", "File", "FormData", "URL", "URLSearchParams", "Headers", "Request",
    "Response", "FileList", "DataTransfer", "MouseEvent", "KeyboardEvent",
    "PointerEvent", "FocusEvent", "InputEvent", "DragEvent", "TouchEvent",
    "CustomEvent", "ErrorEvent", "MessageEvent", "Storage", "Location",
])
# Whole families of platform types that are always structural narrowing.
IGNORE_PREFIX = re.compile(r"^(HTML|SVG|CSS|WebGL|Audio|Video|Media|Canvas|RTCP?|IDB)")
# JS `\w` is ASCII.
VALIDATOR = re.compile(r"(is[A-Z][A-Za-z0-9_]*|validate[A-Za-z0-9_]*|checkValid[A-Za-z0-9_]*)")

# Keyword types tree-sitter reads as a plain `type_identifier`; in the TS AST
# they are keyword types, never a type reference.
KEYWORD_TYPES = frozenset(["bigint"])

FUNCTION_DECLS = frozenset(["function_declaration", "generator_function_declaration",
                            "function_signature"])
FUNCTION_EXPRS = frozenset(["arrow_function", "function_expression", "generator_function"])
# Method forms the TS AST calls a method (class or object), as opposed to an
# interface/type-literal method signature.
METHODS = frozenset(["method_definition", "method_signature", "abstract_method_signature"])
CLASS_BODIES = frozenset(["class_body"])


LINE_BREAK = re.compile(rb"\r\n|\n|\r|\xe2\x80[\xa8\xa9]")


def line_starts(data: bytes) -> list[int]:
    """Line starts (byte offsets) as TypeScript counts lines: CR, LF, CRLF, LS and PS."""
    return [0, *(m.end() for m in LINE_BREAK.finditer(data))]


def _text(node) -> str:
    return node.text.decode("utf-8", "replace")


def _is_type(node, kind: str, text: str) -> bool:
    return node is not None and node.type == kind and node.text == text.encode()


_ESCAPE = re.compile(r"\\u(?:\{([0-9A-Fa-f]+)\}|([0-9A-Fa-f]{4}))")


def _decode_escapes(s: str) -> str | None:
    """An identifier's name with `\\uXXXX` / `\\u{...}` escapes decoded, or None if one is invalid."""
    if "\\" not in s:
        return s
    out, i = [], 0
    for m in _ESCAPE.finditer(s):
        if "\\" in s[i:m.start()]:
            return None
        cp = int(m.group(1) or m.group(2), 16)
        if cp > 0x10FFFF:
            return None
        out.append(s[i:m.start()])
        out.append(chr(cp))
        i = m.end()
    if "\\" in s[i:]:
        return None
    out.append(s[i:])
    return "".join(out)


def _name(node) -> str:
    """An identifier's name as the TS AST records it: escapes decoded."""
    text = _text(node)
    decoded = _decode_escapes(text)
    return text if decoded is None else decoded


def _is_name(node, kind: str, name: str) -> bool:
    return node is not None and node.type == kind and _name(node) == name


def _return_is_boolean(fn) -> bool:
    rt = fn.child_by_field_name("return_type")
    if rt is None or rt.type != "type_annotation":
        return False
    t = rt.named_children[0] if rt.named_child_count else None
    return _is_type(t, "predefined_type", "boolean")


def _key_node(name):
    """The key as the TS AST records it: a computed key is its inner expression."""
    if name is not None and name.type == "computed_property_name":
        inner = name.named_children
        return inner[0] if inner else None
    return name


def _is_accessor(method) -> bool:
    name = method.child_by_field_name("name")
    for c in method.children:
        if name is not None and c.start_byte >= name.start_byte:
            break
        if c.type in ("get", "set"):
            return True
    return False


def _cast_type(node):
    """The asserted type of an `x as T` / `<T>x` (for `as const`, the `const` token)."""
    if node.type == "as_expression":
        seen_as = False
        for c in node.children:
            if seen_as:
                return c
            if c.type == "as":
                seen_as = True
        return None
    ta = next((c for c in node.named_children if c.type == "type_arguments"), None)
    if ta is None:
        return None
    return next((c for c in ta.children if c.is_named or c.type == "const"), None)


def _reference_name(t) -> str | None:
    """`Name` for a type reference `Name` / `Name<...>` with a plain identifier name."""
    if t is None:
        return None
    if t.type == "const":
        # The TS AST records `as const` as a reference to a type named `const`.
        return "const"
    if t.type == "generic_type":
        t = t.child_by_field_name("name")
        if t is None:
            return None
    if t.type != "type_identifier":
        return None
    name = _name(t)
    return None if name in KEYWORD_TYPES else name


def _in_optional_chain(call) -> bool:
    fn = call.child_by_field_name("function")
    return any(c.type in ("optional_chain", "?.") for c in call.children) or (
        fn is not None and any(c.type == "optional_chain" for c in fn.children))


def _typed_unknown(call) -> bool:
    if _in_optional_chain(call):
        return False  # the TS AST wraps an optional chain, so its parent is never the cast
    parent = call.parent
    if parent is None:
        return False
    if parent.type == "as_expression":
        return (parent.named_children[0].id == call.id
                and _is_type(_cast_type(parent), "predefined_type", "unknown"))
    if parent.type == "variable_declarator":
        value = parent.child_by_field_name("value")
        ann = parent.child_by_field_name("type")
        if value is None or value.id != call.id or ann is None:
            return False
        t = ann.named_children[0] if ann.named_child_count else None
        return _is_type(t, "predefined_type", "unknown")
    return False


def _syntax_errors(root, starts: list[int]) -> list[str]:
    msgs: list[str] = []
    stack = [root]
    while stack:
        n = stack.pop()
        if n.is_missing or n.type == "ERROR":
            line = bisect.bisect_right(starts, n.start_byte)
            col = n.start_point[1] + 1
            msgs.append(f"missing {n.type} at {line}:{col}" if n.is_missing
                        else f"syntax error at {line}:{col}")
            continue
        if n.has_error:
            stack.extend(reversed(n.children))
    return msgs


# --- grammar gaps -------------------------------------------------------------
#
# tree-sitter-typescript 0.23.2 rejects some valid TypeScript that the TS
# parser accepts. A file whose first parse has errors gets one more parse of a
# repaired copy: each repair rewrites a construct tree-sitter lacks into one it
# has, byte for byte the same length (so every offset and line is unchanged),
# and is finding-neutral — it never touches an `any`, a cast's type name, a
# `JSON.parse` or a validator's name. The repaired tree is used only when it
# parses clean; otherwise the original errors are reported.

_STR = rb"(?:\"[^\"\n]*\"|'[^'\n]*')"
def _blank(group: int):
    def sub(m: re.Match[bytes]) -> bytes:
        s, e = m.span(group)
        b = m.group(0)
        o = m.start(0)
        return b[:s - o] + b" " * (e - s) + b[e - o:]
    return sub


def _underscore(m: re.Match[bytes]) -> bytes:
    return b"_" * len(m.group(0))


def _default_fn(m: re.Match[bytes]) -> bytes:
    # `export default function (` -> `export   function _(`: an anonymous
    # default-export signature tree-sitter cannot read, renamed to `_`.
    return b"export" + b" " * (len(m.group(0)) - len(b"exportfunction _(")) + b"function _("


_NOT_GLOBAL_BEFORE = re.compile(rb"(?:declare|namespace|module|interface|class|type|enum|function)\s*$")


def _global_block(m: re.Match[bytes]) -> bytes:
    before = m.string[max(0, m.start() - 16):m.start()]
    return m.group(0) if _NOT_GLOBAL_BEFORE.search(before) else b" " * len(m.group(0))


_GAPS: list[tuple[re.Pattern[bytes], object]] = [
    # variance annotations: `<in out T>`, `<out T = X>` — only where TypeScript
    # allows them (see _variance)
    (re.compile(rb"(?<=[<,])((?:\s|/\*(?:[^*]|\*(?!/))*+\*/|//[^\n]*+)*+)((?:(?:in|out)\s+)+)"
                rb"(?=[A-Za-z_$][\w$]*\s*(?:[,>=]|extends\b))"), lambda m: _variance(m)),
    # import types tree-sitter cannot extend: `import("m").T<U>`, `typeof import("m")` in type args
    (re.compile(rb"(?<=typeof\s)import\s*\(\s*" + _STR + rb"\s*\)"), _underscore),
    (re.compile(rb"\bimport\s*\(\s*" + _STR + rb"\s*\)(?=\s*\.)"), _underscore),
    # a member named `abstract`: `abstract: boolean`, `abstract?(): void`
    (re.compile(rb"\babstract(?=\s*\??\s*[:(<=;])"), lambda m: b"_bstract"),
    # `static accessor z`
    (re.compile(rb"\b(static)(?=\s+accessor\b)"), _blank(1)),
    # an escaped `\${` in a template literal type: literal text either way
    (re.compile(rb"(?<!\\)((?:\\\\)*)\\\$(?=\{)"), lambda m: m.group(1) + b"__"),
    # `satisfies` as a plain name: `let satisfies = 2`
    (re.compile(rb"(?<![\w$.])satisfies(?=\s*(?:[=;,)\]}]|$))"), lambda m: b"satisfie_"),
    # import phases: `import defer * as ns from "m"`, `import source s from "m"`
    (re.compile(rb"\bimport(\s+)(defer|source)(?=\s+(?!from\b)[\w$*{])"), _blank(2)),
    # `global { ... }` augmentation nested in `declare module "m" { }`
    (re.compile(rb"\bglobal(?=\s*\{)"), _global_block),
    # `keyof readonly T[]`
    (re.compile(rb"(?<=\bkeyof)(\s+)(readonly)(?=\s)"), _blank(2)),
    # `export default function (): T;` (anonymous signature) and the named form
    (re.compile(rb"\bexport\s+default\s+function\s*\("), _default_fn),
    (re.compile(rb"\bexport(\s+)(default)(?=\s+function\b)"), _blank(2)),
    # `export type * from "m"`
    (re.compile(rb"\bexport(\s+)(type)(?=\s*\*)"), _blank(2)),
    # `override accessor x`
    (re.compile(rb"\b(override)(?=\s+accessor\b)"), _blank(1)),
    # `export default abstract class {}`
    (re.compile(rb"\bdefault(\s+)(abstract)(?=\s+class\b)"), _blank(2)),
]


# The type-parameter lists that may carry `in`/`out`: a class (declaration or
# expression), an interface, a type alias. On a function, method, arrow or
# function type TypeScript rejects them, so they must stay a parse error.
_VARIANCE_OWNER = re.compile(rb"(?:\b(?:class|interface|type)\s+[A-Za-z_$][\w$]*|\bclass)\s*$")
_OPEN = {ord(">"): ord("<"), ord(")"): ord("("), ord("]"): ord("["), ord("}"): ord("{")}


def _list_opener(data: bytes, at: int) -> int:
    """Index of the unmatched `<` enclosing offset `at`, or -1."""
    depth = 0
    k = at - 1
    while k >= 0:
        c = data[k]
        if c == ord(">") and k > 0 and data[k - 1] == ord("="):
            k -= 2  # an arrow `=>`, not a closing bracket
            continue
        if c in _OPEN:
            depth += 1
        elif c in (ord("<"), ord("("), ord("["), ord("{")):
            if depth == 0:
                return k if c == ord("<") else -1
            depth -= 1
        k -= 1
    return -1


def _variance(m: re.Match[bytes]) -> bytes:
    opener = _list_opener(m.string, m.start())
    if opener == -1 or not _VARIANCE_OWNER.search(m.string[max(0, opener - 128):opener]):
        return m.group(0)
    return _blank(2)(m)


def _repair(data: bytes) -> bytes:
    for pat, sub in _GAPS:
        data = pat.sub(sub, data)  # type: ignore[arg-type]
    return data


# A member list without semicolons whose next member is a generic call
# signature: `(a: string): X` NEWLINE `<M>(b: M): Y`. TypeScript's ASI ends the
# member at the line break; tree-sitter reads `X<M>` as one generic type. The
# line break becomes a `;`, kept only where the reparse shows that `;` as a
# member separator of an interface or type literal.
_ASI_CANDIDATE = re.compile(rb"\n[ \t]*<")
_TYPE_END = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_$)]>")


def _asi_spots(data: bytes) -> list[int]:
    """Line breaks before a line opening with `<`, where the code before them
    (past any block comments) ends a type."""
    spots = []
    for m in _ASI_CANDIDATE.finditer(data):
        k = m.start()
        while True:
            while k > 0 and data[k - 1] in b" \t\r\n":
                k -= 1
            if data[max(0, k - 2):k] == b"*/":
                start = data.rfind(b"/*", 0, k - 2)
                if start == -1:
                    break
                k = start
                continue
            break
        if k > 0 and data[k - 1] in _TYPE_END:
            spots.append(m.start())
    return spots
MEMBER_LISTS = frozenset(["interface_body", "object_type"])


def _asi_repair(parser, data: bytes):
    spots = _asi_spots(data)
    while spots:
        buf = bytearray(data)
        for i in spots:
            buf[i] = 0x3B  # ';'
        root = parser.parse(bytes(buf)).root_node
        keep = []
        for i in spots:
            n = root.descendant_for_byte_range(i, i + 1)
            if n is not None and n.type == ";" and n.parent is not None and n.parent.type in MEMBER_LISTS:
                keep.append(i)
        if len(keep) == len(spots):
            return root
        spots = keep
    return None


IDENTIFIER_NODES = ("identifier", "property_identifier", "type_identifier",
                    "shorthand_property_identifier", "shorthand_property_identifier_pattern",
                    "private_property_identifier", "statement_identifier")
# Where a NUL is legal TypeScript: inside a literal's text or a comment.
NUL_OK = frozenset(["string", "string_fragment", "template_string", "comment", "regex",
                    "regex_pattern", "jsx_text", "escape_sequence"])
_QUERIES: dict[str, object] = {}


def _nodes(lang, root, kinds: tuple[str, ...]) -> list:
    import tree_sitter  # noqa: PLC0415
    key = f"{id(lang)} {' '.join(kinds)}"
    q = _QUERIES.get(key)
    if q is None:
        q = tree_sitter.Query(lang, "[" + " ".join(f"({k})" for k in kinds) + "] @n")
        _QUERIES[key] = q
    return tree_sitter.QueryCursor(q).captures(root).get("n", [])


# Reserved words, which an escaped identifier may not spell.
RESERVED = frozenset("""break case catch class const continue debugger default delete do else enum
export extends false finally for function if import in instanceof new null return super switch
this throw true try typeof var void while with""".split())
# Keyword types: a type name spelled with an escape is rejected, not a reference.
ESCAPED_TYPE_KEYWORDS = frozenset("""any unknown number string boolean bigint symbol object never
undefined void null""".split())


def _js_identifier(name: str) -> bool:
    if name.startswith("#"):
        name = name[1:]
    if not name:
        return False
    first, rest = name[0], name[1:]
    if not (first == "$" or first.isidentifier()):
        return False
    return all(c in "$\u200c\u200d" or ("a" + c).isidentifier() for c in rest)


# A declaration file (.d.ts) is an ambient context: the TS parser rejects
# implementations, `let`/`var` and mutable-field initializers, and statements.
STATEMENTS = frozenset(["expression_statement", "if_statement", "for_statement", "for_in_statement",
                        "while_statement", "do_statement", "try_statement", "with_statement",
                        "break_statement", "continue_statement", "return_statement",
                        "throw_statement", "empty_statement", "labeled_statement", "statement_block",
                        "switch_statement", "debugger_statement"])
MODULE_BODIES = frozenset(["module", "internal_module"])
IMPLEMENTED = frozenset(["function_declaration", "generator_function_declaration"])


_GLOBAL_BEFORE = re.compile(rb"\bglobal\s*$")


def _statement_level(node) -> bool:
    p = node.parent
    if p is None:
        return False
    if p.type == "program":
        return True
    return p.type == "statement_block" and p.parent is not None and p.parent.type in MODULE_BODIES


def _ambient_errors(lang, root, data: bytes) -> list:
    out = []
    kinds = ("function_declaration", "generator_function_declaration", "method_definition",
             "variable_declarator", "public_field_definition", *sorted(STATEMENTS))
    for n in _nodes(lang, root, kinds):
        t = n.type
        if t in STATEMENTS:
            # tree-sitter reads `namespace N {}` as an expression, and a
            # `global {}` augmentation is a block once repaired (see _GAPS)
            if t == "expression_statement" and n.named_child_count and \
                    n.named_children[0].type in MODULE_BODIES:
                continue
            if t == "statement_block" and _GLOBAL_BEFORE.search(data[max(0, n.start_byte - 64):n.start_byte]):
                continue
            if _statement_level(n):
                out.append(("Statements are not allowed in ambient contexts.", n))
        elif t in IMPLEMENTED or (t == "method_definition" and n.parent is not None
                                  and n.parent.type == "class_body"):
            if n.child_by_field_name("body") is not None:
                out.append(("An implementation cannot be declared in ambient contexts.", n))
        elif t == "variable_declarator":
            decl = n.parent
            mutable = decl is not None and (decl.type == "variable_declaration" or (
                decl.type == "lexical_declaration" and decl.child(0) is not None
                and decl.child(0).type == "let"))
            if mutable and n.child_by_field_name("value") is not None:
                out.append(("Initializers are not allowed in ambient contexts.", n))
        elif t == "public_field_definition":
            readonly = any(c.type == "readonly" for c in n.children)
            if not readonly and n.child_by_field_name("value") is not None:
                out.append(("Initializers are not allowed in ambient contexts.", n))
    return out


def _strict_errors(lang, root, data: bytes, starts: list[int], nuls: list[int], module_ext: bool,
                   declaration_file: bool) -> list[str]:
    """What the TS parser rejects and tree-sitter's grammar lets through."""
    errs: list[str] = []

    def where(node) -> str:
        return f"{bisect.bisect_right(starts, node.start_byte)}:{node.start_point[1] + 1}"

    for off in nuls:
        n = root.descendant_for_byte_range(off, off + 1)
        ok = False
        while n is not None and n.type != "template_substitution":
            if n.type in NUL_OK:
                ok = True
                break
            n = n.parent
        if not ok:
            errs.append(f"invalid character at {bisect.bisect_right(starts, off)}")
    if module_ext:
        for n in _nodes(lang, root, ("type_assertion",)):
            errs.append("This syntax is reserved in files with the .mts or .cts extension. "
                        f"Use an `as` expression instead. ({where(n)})")
    if declaration_file:
        errs.extend(f"{msg} ({where(n)})" for msg, n in _ambient_errors(lang, root, data))
    if b"\\u" in data:
        for n in _nodes(lang, root, IDENTIFIER_NODES):
            if b"\\" not in n.text:
                continue
            name = _decode_escapes(_text(n))
            if name is None or not _js_identifier(name):
                errs.append(f"invalid escape in identifier at {where(n)}")
            elif (n.type in ("identifier", "shorthand_property_identifier",
                             "shorthand_property_identifier_pattern", "statement_identifier")
                  and name in RESERVED) or (n.type == "type_identifier" and name in ESCAPED_TYPE_KEYWORDS):
                errs.append(f"Keywords cannot contain escape characters ({where(n)})")
    if not data.isascii():
        for n in _nodes(lang, root, IDENTIFIER_NODES):
            if not n.text.isascii() and not _js_identifier(_text(n)):
                errs.append(f"invalid character in identifier at {where(n)}")
    return errs


def _js_truthy(v: object) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    if isinstance(v, (int, float)):
        return v != 0 and v == v
    if isinstance(v, str):
        return v != ""
    return True  # arrays and objects are truthy in JS


def scan_file(path: str, is_parser: object, findings: list[dict]) -> None:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        # Never skip silently: an unread file would drop out of the results and
        # read as a file with no findings.
        raise ScanError(3, f"pdv_ts_scan: cannot read {path}: {e}") from e
    # Read as text the way bun did (invalid UTF-8 becomes U+FFFD), then parse
    # those bytes, so offsets and node text agree with a decoded string.
    data = raw.decode("utf-8", "replace").encode("utf-8")
    lower = path.lower()
    parser = _parser("tsx" if lower.endswith(".tsx") else "ts")
    # NEL is whitespace to the TS parser but an identifier character to
    # tree-sitter, and a NUL inside a string is legal TS that tree-sitter
    # rejects. Both become same-width spaces in the copy that is parsed (so
    # offsets are unchanged); a NUL outside a string is checked below.
    nuls = [m.start() for m in re.finditer(b"\x00", data)] if b"\x00" in data else []
    parsed = data.replace(b"\xc2\x85", b"  ").replace(b"\x00", b" ")
    tree = parser.parse(parsed)
    root = tree.root_node
    starts = line_starts(data)
    # A file that does not parse yields no tree to walk, which would read as a
    # file with no findings.
    errors = _syntax_errors(root, starts) if root.has_error else []
    if errors:
        repaired = _repair(parsed)
        if repaired != parsed:
            retry = parser.parse(repaired).root_node
            if not retry.has_error:
                root, errors = retry, []
        if errors:
            retry = _asi_repair(parser, repaired)
            if retry is not None and not retry.has_error:
                root, errors = retry, []
    errors += _strict_errors(parser.language, root, data, starts, nuls, lower.endswith((".mts", ".cts")),
                              lower.endswith((".d.ts", ".d.mts", ".d.cts")))
    if errors:
        raise ScanError(3, f"pdv_ts_scan: cannot parse {path}: {'; '.join(errors)}")

    parser_module = _js_truthy(is_parser)

    def add(rule: str, node) -> None:
        findings.append({"rule": rule, "path": path, "line": bisect.bisect_right(starts, node.start_byte)})

    def check_validator(name, fn) -> None:
        if name is not None and fn is not None and _return_is_boolean(fn) and \
                VALIDATOR.fullmatch(_text(name)):
            add("PDV003", name)

    # Pre-order walk with an explicit cursor: no recursion limit on deep trees.
    cursor = root.walk()
    while True:
        node = cursor.node
        t = node.type

        # PDV001 — the `any` type, wherever it appears (`: any`, `as any`, `T<any>`).
        if t == "predefined_type" and node.text == b"any":
            add("PDV001", node)

        # PDV002 — JSON.parse whose result is not immediately typed `unknown`.
        elif t == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is not None and fn.type == "member_expression" and \
                    (args is None or args.type == "arguments"):
                obj = fn.child_by_field_name("object")
                prop = fn.child_by_field_name("property")
                if _is_name(obj, "identifier", "JSON") and _is_name(prop, "property_identifier", "parse") and \
                        not _typed_unknown(node):
                    add("PDV002", node)

        # PDV003 — boolean validator (function decl, method, or arrow/fn expr).
        elif t in FUNCTION_DECLS:
            check_validator(node.child_by_field_name("name"), node)
        elif t in METHODS:
            if not _is_accessor(node) and (t != "method_signature" or
                                           (node.parent is not None and node.parent.type in CLASS_BODIES)):
                check_validator(_key_node(node.child_by_field_name("name")), node)
        elif t == "variable_declarator":
            init = node.child_by_field_name("value")
            # With a `: T` on the binding, the TS AST's identifier spans the
            # annotation too, so its text is never a bare validator name.
            if init is not None and init.type in FUNCTION_EXPRS and \
                    node.child_by_field_name("type") is None:
                check_validator(node.child_by_field_name("name"), init)

        # PDV004 — brand cast (`x as Brand` / `<Brand>x`) outside a parser module.
        if not parser_module and t in ("as_expression", "type_assertion"):
            n = _reference_name(_cast_type(node))
            if n is not None and n not in IGNORE and not IGNORE_PREFIX.match(n):
                add("PDV004", node)

        if cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return


def scan_files(files: list[dict]) -> list[dict]:
    """Findings for `[{"path": ..., "isParser": ...}]`, in job order. Raises ScanError."""
    load_parser()
    findings: list[dict] = []
    for f in files:
        scan_file(f["path"], f.get("isParser"), findings)
    return findings


STDIN_HINT = (
    'pdv_ts_scan reads a JSON job on stdin — {"files":[{"path":"src/a.ts",'
    '"isParser":false}]} — and ignores file arguments. It is not the entry '
    "point: run `parse_dont_validate.py scan` instead."
)


def _reject_constant(name: str) -> None:
    raise ValueError(f"Unexpected token {name}")


def main(argv: list[str]) -> int:
    # Every path out of here that examined nothing exits non-zero. Printing
    # {"findings":[]} for a mis-invocation is what made a wrong call read
    # exactly like a clean scan.
    if argv:
        _fail(2, STDIN_HINT)
    if sys.stdin is None or sys.stdin.isatty():
        _fail(2, STDIN_HINT)

    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    except OSError as e:
        _fail(2, f"pdv_ts_scan: cannot read stdin: {e}\n{STDIN_HINT}")
    if not raw.strip():
        _fail(2, "pdv_ts_scan: empty stdin.\n" + STDIN_HINT)

    try:
        job = json.loads(raw, parse_constant=_reject_constant)
    except ValueError as e:
        _fail(2, f"pdv_ts_scan: malformed JSON job on stdin: {e}\n{STDIN_HINT}")
    raw_files = job.get("files") if isinstance(job, dict) else None
    if not isinstance(raw_files, list):
        _fail(2, 'pdv_ts_scan: JSON job has no "files" array.\n' + STDIN_HINT)
    if not raw_files:
        _fail(2, "pdv_ts_scan: JSON job listed zero files — nothing was examined, "
                 "which is not the same as a clean scan.")

    files: list[dict] = []
    for entry in raw_files:
        p = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(p, str):
            _fail(2, 'pdv_ts_scan: every entry of "files" needs a string "path".')
        files.append({"path": p, "isParser": entry.get("isParser")})

    try:
        findings = scan_files(files)
    except ScanError as e:
        _fail(e.code, e.message)
    sys.stdout.write(json.dumps({"findings": findings}, separators=(",", ":"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    # bun always wrote UTF-8, whatever the locale.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
