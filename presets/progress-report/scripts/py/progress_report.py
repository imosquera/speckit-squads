#!/usr/bin/env python3
"""
Maintain one dashboard branch-status card per git branch as a feature moves
through the SpecKit cycle (specify -> plan -> tasks -> implement -> review).

The card is a pure YAML file (branches/<slug>.yaml) the agent-os dashboard renders
as a live "Active branches" card. This script is the single deterministic writer:
it rewrites the WHOLE file on every phase transition (never patches in place),
always bumps `updated`, and enforces the status rules so the model never has to
hand-author fiddly YAML.

Each phase carries: status + summary (one line, always shown) + description (a
paragraph shown in the expanded panel) + items (the work list — user stories in
`specify`, tasks in `tasks`/`implement`). `review` also carries substeps (the
review-extension passes) nested directly under phases.review.substeps. Items and
descriptions are preserved across rewrites, so setting specify's user stories once
keeps them through later phases.

Usage (verbs):
  progress_report.py enter <phase> [--summary S] [--description D] [--items-json J]
      phase active; priors done; laters pending
  progress_report.py done  <phase> [--summary S] [--description D] [--items-json J]
      phase done (+ all priors done)
  progress_report.py block <phase> --reason R
      phase blocked; reason -> summary + note
  progress_report.py set   <phase> [--summary S] [--description D] [--items-json J]
      update a phase's summary/description/items WITHOUT touching any statuses
      (use mid-phase as items flip to done, e.g. implement progress)
  progress_report.py substep k=v [k=v ...] [--note N]
      review substeps (review -> active)
  progress_report.py done-all
      all five phases done (card shows "done")

Phases : specify plan tasks implement review
Substeps (review): code arch comments tests errors types simplify pr
Status : done | active | pending | blocked   (nothing else)
         a review substep also takes `skipped` — the pass was never launched.
         It is substep-only: on a phase or an item it reads `pending` like any
         other unknown status. `done-all` leaves a skipped substep skipped.

--items-json takes a JSON array; each element is an object with keys:
  title (required), id (optional), description (optional),
  status (optional, default pending). It REPLACES the target phase's item list,
  so re-send the full list with updated statuses as work lands. Example:
  --items-json '[{"id":"US1","title":"As a user, I can ...","status":"active"}]'

Common options (all verbs):
  --branch B      default: current git branch (`git rev-parse --abbrev-ref HEAD`)
  --title  T      human label   (default: preserved, else derived from branch)
  --spec   S      feature slug   (default: preserved, else derived from branch)
  --issue  U      GitHub issue or PR URL (e.g. https://github.com/owner/repo/issues/42)
  --dashboard D   dashboard repo (default: $AGENT_OS_DASHBOARD or ~/Code/agent-os)
  --note   N      trailing one-line note

Graceful skip: if <dashboard>/branches does not exist, print a note and exit 0 —
progress reporting must never break the pipeline it observes.

An unknown phase or substep, a substep status outside the list above, a malformed
k=v pair, or invalid --items-json is a hard exit 1 (a misspelled `skipped` must not
land silently as `pending`; reading an existing card stays lenient); an argument error is exit 2 with a usage line on stderr.

Reading a card: stdlib only, no PyYAML. `yaml_load()` is a block-YAML reader for
the subset this script writes (and the YAML 1.2 core-schema scalar typing a YAML
parser applies to it, so an unquoted `title: 1E3` reads back as the number it
always did); anything outside that subset raises and the card goes to the
line-by-line `manual_parse()`, exactly as a YAML parse failure always did.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import errno
import json
import math
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime

HOME = os.environ.get("HOME") or os.path.expanduser("~")
LOG_PATH = os.path.join(HOME, "Library/Logs/speckit-autopilot.log")


def stamp(with_seconds: bool) -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M")


def log(msg: str) -> None:
    """Append a timestamped line to the autopilot log, silently skipping on any error."""
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{stamp(True)} {msg}\n")
    except Exception:
        pass  # never break the pipeline over a log line


PHASES = ["specify", "plan", "tasks", "implement", "review"]
SUBSTEPS = ["code", "arch", "comments", "tests", "errors", "types", "simplify", "pr"]
STATUSES = ["done", "active", "pending", "blocked"]
# A review pass that was never launched. Substeps only: a phase is never skipped.
SUBSTEP_STATUSES = STATUSES + ["skipped"]
ITEM_KEYS = ("id", "title", "description", "status")

# JavaScript's \s / String.prototype.trim() set, which the card format was written against.
JS_WS = "\t\n\v\f\r    -     　﻿"
S = "[" + JS_WS + "]"


def js_trim(s: str) -> str:
    return re.sub(r"^" + S + r"+|" + S + r"+\Z", "", s)


def js_trim_start(s: str) -> str:
    return re.sub(r"^" + S + r"+", "", s)


def die(msg: str) -> "None":
    sys.stderr.write(msg + "\n")
    sys.exit(1)


# ------------------------------------------------- JS/Python value rendering ----
# Card and --items-json numbers are IEEE doubles, rendered the way the writer
# always rendered them (Number#toString); booleans and null keep Python's str().
def js_num(x: float) -> str:
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    r = repr(abs(x))
    mant, _, exp = r.partition("e")
    ip, _, fp = mant.partition(".")
    digits = ip + fp
    n = len(ip) + (int(exp) if exp else 0)
    stripped = digits.lstrip("0")
    n -= len(digits) - len(stripped)
    digits = stripped.rstrip("0")
    k = len(digits)
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        es = ("+" if e >= 0 else "-") + str(abs(e))
        out = digits + "e" + es if k == 1 else digits[0] + "." + digits[1:] + "e" + es
    return sign + out


def js_string(v: object) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)):
        return js_num(float(v))
    if isinstance(v, list):
        return ",".join("" if x is None else js_string(x) for x in v)
    if isinstance(v, dict):
        return "[object Object]"
    return str(v)


def py_str(v: object) -> str:
    if v is None:
        return "None"
    if v is True:
        return "True"
    if v is False:
        return "False"
    return js_string(v)


def py_truthy(v: object) -> bool:
    if isinstance(v, (list, dict)):
        return len(v) > 0
    if isinstance(v, float) and math.isnan(v):
        return False
    return bool(v)


def is_dict(v: object) -> bool:
    return isinstance(v, dict)


# ---------------------------------------------------------------- helpers ----
def sh(*args: str) -> str:
    try:
        # UTF-8 with U+FFFD, as Bun's `stdout.toString()` decodes: the locale
        # turned a `feat/café` branch into `feat/cafÃ©` (and its card title).
        r = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace")
        return js_trim(r.stdout)
    except Exception:
        return ""


def current_branch() -> str:
    return sh("git", "rev-parse", "--abbrev-ref", "HEAD") or "HEAD"


def slugify(branch: str) -> str:
    s = branch.replace("/", "-")
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s)
    return re.sub(r"^-+|-+\Z", "", re.sub(r"-{2,}", "-", s)) or "branch"


def py_title(s: str) -> str:
    """Python str.title(): a letter is upper-cased after a non-letter, lower-cased
    otherwise. Letters are Unicode category L*, the TS writer's \\p{L}."""
    out = []
    prev_letter = False
    for ch in s:
        letter = unicodedata.category(ch).startswith("L")
        out.append((ch.lower() if prev_letter else ch.upper()) if letter else ch)
        prev_letter = letter
    return "".join(out)


def humanize(branch: str) -> str:
    tail = branch.split("/")[-1]
    return py_title(js_trim(re.sub(r"[-_]+", " ", tail))) or branch


def expand_user(p: str) -> str:
    if p == "~":
        return HOME
    if p.startswith("~/"):
        return HOME + p[1:]
    return p


def resolve_dashboard(explicit: "str | None") -> str:
    return expand_user(explicit or os.environ.get("AGENT_OS_DASHBOARD") or "~/Code/agent-os")


def blank_state(branch: str) -> dict:
    return {
        "branch": branch, "title": "", "spec": "", "issue": "", "session": "", "note": "",
        "phases": {
            "specify": {"status": "pending", "summary": "", "description": "", "items": []},
            "plan": {"status": "pending", "summary": "", "description": "", "items": []},
            "tasks": {"status": "pending", "summary": "", "items": []},
            "implement": {"status": "pending", "summary": "", "items": []},
            "review": {
                "status": "pending", "summary": "",
                "substeps": {s: "pending" for s in SUBSTEPS},
            },
        },
    }


def valid(s: str) -> str:
    return s if s in STATUSES else "pending"


def valid_substep(s: str) -> str:
    return s if s in SUBSTEP_STATUSES else "pending"


def unquote(v: str) -> str:
    v = js_trim(v)
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v.replace('\\"', '"')


def norm_item(raw: dict) -> dict:
    it: dict = {}
    if py_truthy(raw.get("id")):
        it["id"] = js_trim(py_str(raw["id"]))
    it["title"] = js_trim(py_str(raw["title"] if "title" in raw else ""))
    if py_truthy(raw.get("description")):
        it["description"] = js_trim(py_str(raw["description"]))
    it["status"] = valid(js_trim(py_str(raw["status"] if "status" in raw else "pending")))
    return it


# ------------------------------------------------------------- YAML reader ----
class YamlError(Exception):
    pass


_NULL = re.compile(r"~|null|Null|NULL|")
_BOOL = {"true": True, "True": True, "TRUE": True, "false": False, "False": False, "FALSE": False}
_INT = re.compile(r"[-+]?[0-9]+")
_OCT = re.compile(r"0o([0-7]+)")
_HEX = re.compile(r"0x([0-9a-fA-F]+)")
_FLOAT = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?")
_INF = re.compile(r"([-+]?)\.(inf|Inf|INF)")
_NAN = re.compile(r"\.(nan|NaN|NAN)")
_ESC = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f",
        "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85",
        "_": "\xa0", "L": " ", "P": " "}
_HEXLEN = {"x": 2, "u": 4, "U": 8}


def _resolve_plain(s: str) -> object:
    """YAML 1.2 core schema, numbers as doubles (what the card's reader produced)."""
    if _NULL.fullmatch(s):
        return None
    if s in _BOOL:
        return _BOOL[s]
    if _INT.fullmatch(s) or _FLOAT.fullmatch(s):
        return float(s)
    m = _OCT.fullmatch(s)
    if m:
        return float(int(m.group(1), 8))
    m = _HEX.fullmatch(s)
    if m:
        return float(int(m.group(1), 16))
    m = _INF.fullmatch(s)
    if m:
        return -math.inf if m.group(1) == "-" else math.inf
    if _NAN.fullmatch(s):
        return math.nan
    return s


def _fold_break(s: str, i: int, out: "list[str]", lit_ws: int) -> "tuple[int, int]":
    """At an unescaped line break s[i] inside a quoted scalar: drop the literal
    whitespace before it (out[lit_ws:]), the break and the next lines' leading
    whitespace; a single break folds to a space, n breaks to n-1 newlines.
    Returns (index of the next content char, new length of out)."""
    del out[lit_ws:]
    breaks = 0
    while i < len(s) and s[i] in " \t\n":
        if s[i] == "\n":
            breaks += 1
        i += 1
    out.append(" " if breaks == 1 else "\n" * (breaks - 1))
    return i, len(out)


def _double_quoted(s: str) -> "tuple[str, str]":
    """Parse a "..." scalar at the start of s (lines joined by \\n, folded as
    YAML folds them); return (value, rest of the closing line)."""
    out: "list[str]" = []
    lit_ws = 0  # out[lit_ws:] is literal trailing whitespace (dropped at a break)
    i = 1
    while i < len(s):
        c = s[i]
        if c == '"':
            return "".join(out), s[i + 1:]
        if c == "\n":
            i, lit_ws = _fold_break(s, i, out, lit_ws)
            continue
        if c == "\\":
            i += 1
            if i >= len(s):
                raise YamlError("escape at end of input")
            e = s[i]
            if e == "\n":  # escaped line break: joins the lines, keeps what precedes it
                i += 1
                while i < len(s) and s[i] in " \t":
                    i += 1
                lit_ws = len(out)
                continue
            if e in _ESC:
                out.append(_ESC[e])
            elif e in _HEXLEN:
                h = s[i + 1:i + 1 + _HEXLEN[e]]
                if len(h) != _HEXLEN[e] or not re.fullmatch(r"[0-9a-fA-F]+", h):
                    raise YamlError("bad hex escape")
                out.append(chr(int(h, 16)))
                i += _HEXLEN[e]
            else:
                raise YamlError("unknown escape")
            lit_ws = len(out)
        else:
            out.append(c)
            if c not in " \t":
                lit_ws = len(out)
        i += 1
    raise YamlError("unterminated double-quoted scalar")


def _single_quoted(s: str) -> "tuple[str, str]":
    out: "list[str]" = []
    lit_ws = 0
    i = 1
    while i < len(s):
        c = s[i]
        if c == "'":
            if s[i + 1:i + 2] == "'":
                out.append("'")
                lit_ws = len(out)
                i += 2
                continue
            return "".join(out), s[i + 1:]
        if c == "\n":
            i, lit_ws = _fold_break(s, i, out, lit_ws)
            continue
        out.append(c)
        if c not in " \t":
            lit_ws = len(out)
        i += 1
    raise YamlError("unterminated single-quoted scalar")


def _strip_comment(s: str) -> str:
    m = re.search(r"[ \t]#", s)
    return s[:m.start()] if m else s


def _after_quoted(rest: str) -> None:
    """After a closing quote: only a comment on that line, only comments below it."""
    for n, line in enumerate(rest.split("\n")):
        line = line.strip(" \t")
        if line and not line.startswith("#"):
            raise YamlError("text after quoted scalar")
        if n == 0 and line and not rest[:1] in (" ", "\t"):
            raise YamlError("comment not separated from the closing quote")


def _scalar(s: str, cont: "list[str]") -> object:
    """A scalar value; `cont` holds more-indented continuation lines (plain only)."""
    s = s.strip(" \t")
    if s.startswith("&") or s.startswith("!"):  # anchor / tag: the node follows
        prop, _, rest = s.partition(" ")
        if prop == "!!str":
            v = _scalar(rest, cont)
            return v if isinstance(v, str) else rest.strip(" \t")
        return _scalar(rest, cont) if rest.strip(" \t") or cont else None
    if s[:1] in ("'", '"'):
        # a quoted scalar may span the continuation lines; it must close on one of them
        full = "\n".join([s, *cont])
        v, rest = (_double_quoted if s[0] == '"' else _single_quoted)(full)
        _after_quoted(rest)
        return v
    if s.startswith("#"):
        s = ""
    if s[:1] in ("[", "{"):
        v, end = _flow(" ".join([s, *cont]), 0)
        _after_quoted(" ".join([s, *cont])[end:])
        return v
    if s[:1] in ("]", "}", "|", ">", "@", "`", "%", "*") or s == "-" or s.startswith("- ") \
            or s == "?" or s.startswith("? ") or s.startswith("-\t"):
        raise YamlError("indicator outside the card subset")
    plain = _strip_comment(s).rstrip(" \t")
    if plain != s.rstrip(" \t") and cont:
        raise YamlError("continuation after a comment")
    parts = [plain] if plain else []
    blank = 0
    for c in cont:
        if c == "":
            blank += 1
            continue
        if c.lstrip(" \t").startswith("#"):
            break
        piece = _strip_comment(c).rstrip(" \t")
        if parts:
            parts.append("\n" * blank if blank else " ")
        parts.append(piece)
        blank = 0
        if piece != c.rstrip(" \t"):
            break
    plain = "".join(parts)
    if re.search(r":([ \t]|\Z)", plain):
        raise YamlError("mapping value inside a plain scalar")
    return _resolve_plain(plain)


_FLOW_STOP = set(",[]{}")


def _flow(s: str, i: int) -> "tuple[object, int]":
    """One flow node of a `[...]` / `{...}` collection starting at s[i]."""
    def ws(j: int) -> int:
        while j < len(s) and s[j] in " \t":
            j += 1
        if j < len(s) and s[j] == "#" and (j == 0 or s[j - 1] in " \t"):
            raise YamlError("comment inside a flow collection")
        return j

    def scalar(j: int) -> "tuple[object, int]":
        if s[j] in "\"'":
            v, rest = (_double_quoted if s[j] == '"' else _single_quoted)(s[j:])
            return v, len(s) - len(rest)
        k = j
        while k < len(s) and s[k] not in _FLOW_STOP and not (s[k] == ":" and (k + 1 >= len(s) or s[k + 1] in " \t,[]{}")):
            if s[k] == "#" and s[k - 1] in " \t":
                raise YamlError("comment inside a flow collection")
            k += 1
        plain = s[j:k].rstrip(" \t")
        if plain[:1] in ("&", "!", "*", "|", ">", "@", "`", "%") or plain.startswith("- ") or plain == "-":
            raise YamlError("indicator outside the card subset")
        return _resolve_plain(plain), k

    def entry(j: int, close: str) -> "tuple[object, object, bool, int]":
        """(key, value, is_pair, next index)"""
        if s[j] in "[{":
            k, j = _flow(s, j)
        elif s[j] in close or s[j] == ",":
            k = None
        else:
            k, j = scalar(j)
        j = ws(j)
        if j < len(s) and s[j] == ":":
            j = ws(j + 1)
            if j < len(s) and (s[j] in close or s[j] == ","):
                return k, None, True, j
            v, j = _flow(s, j) if s[j] in "[{" else scalar(j)
            return k, v, True, ws(j)
        return k, None, False, j

    opener = s[i]
    close = "]" if opener == "[" else "}"
    out_l: list = []
    out_d: dict = {}
    j = ws(i + 1)
    while True:
        if j >= len(s):
            raise YamlError("unterminated flow collection")
        if s[j] == close:
            return (out_l if opener == "[" else out_d), j + 1
        k, v, is_pair, j = entry(j, close)
        if opener == "[":
            out_l.append({js_string(k) if k is not None else "": v} if is_pair else k)
        else:
            if isinstance(k, (list, dict)):
                raise YamlError("collection as a mapping key")
            out_d["null" if k is None else js_string(k) if not isinstance(k, str) else k] = v
        j = ws(j)
        if j < len(s) and s[j] == ",":
            j = ws(j + 1)
        elif j < len(s) and s[j] != close:
            raise YamlError("missing ',' in flow collection")


def _block_scalar(header: str, lines: "list[str]", parent: int) -> str:
    """A `|` / `>` block scalar: header is the indicator text, lines the raw lines after it."""
    m = re.fullmatch(r"([|>])(?:([1-9])([+-]?)|([+-])([1-9])?|)", header)
    if not m:
        raise YamlError("bad block scalar header")
    style = m.group(1)
    digit = m.group(2) or m.group(5)
    chomp = m.group(3) or m.group(4) or ""
    if digit:
        ci = max(parent, 0) + int(digit)
    else:
        first = next((ln for ln in lines if ln.strip(" ")), None)
        ci = len(first) - len(first.lstrip(" ")) if first is not None else 0
    body = []
    for ln in lines:
        if not ln.strip(" ") and len(ln) <= ci:
            body.append(None)  # blank
        elif len(ln) - len(ln.lstrip(" ")) < ci:
            raise YamlError("block scalar line under-indented")
        else:
            body.append(ln[ci:])
    trailing = 0
    while body and body[-1] is None:
        body.pop()
        trailing += 1
    if style == "|":
        text = "\n".join("" if b is None else b for b in body)
    else:
        parts: "list[str]" = []
        prev = None
        blanks = 0
        for b in body:
            if b is None:
                blanks += 1
                continue
            normal = not b.startswith((" ", "\t"))
            if prev is None:
                parts.append("\n" * blanks)
            elif blanks == 0:
                parts.append(" " if (normal and prev) else "\n")
            else:
                parts.append("\n" * blanks if (normal and prev) else "\n" * (blanks + 1))
            parts.append(b)
            prev = normal
            blanks = 0
        text = "".join(parts)
    if not body:
        return "\n" * trailing if chomp == "+" else ""
    if chomp == "-":
        return text
    if chomp == "+":
        return text + "\n" + "\n" * trailing
    return text + "\n"


def _documents(text: str) -> "list[list[tuple[int, str]]]":
    """(indent, body) lines per document: `---` opens one, `...` closes one."""
    if text.startswith("\ufeff"):
        text = text[1:]
    docs: "list[list[tuple[int, str]]]" = []
    cur: "list[tuple[int, str]] | None" = None
    for raw in re.split(r"\r\n|\r|\n", text):
        mark = raw.rstrip(" \t")
        if mark == "---":
            if cur is not None:
                docs.append(cur)
            cur = []
            continue
        if mark == "...":
            if cur is not None:
                docs.append(cur)
            cur = None
            continue
        body = raw.lstrip(" ")
        indent = len(raw) - len(body)
        content = body.strip(" \t") and not body.strip(" \t").startswith("#")
        if cur is None:
            if not content:
                continue
            cur = []
        if body.startswith("\t") and content:
            raise YamlError("tab indentation")
        cur.append((indent, body))
    if cur is not None:
        docs.append(cur)
    return docs


class _Reader:
    def __init__(self, lines: "list[tuple[int, str]]"):
        self.lines = lines
        self.i = 0

    def _skip(self) -> None:
        while self.i < len(self.lines):
            body = self.lines[self.i][1].strip(" \t")
            if body and not body.startswith("#"):
                return
            self.i += 1

    def peek(self) -> "tuple[int, str] | None":
        self._skip()
        return self.lines[self.i] if self.i < len(self.lines) else None

    def continuation(self, parent: int) -> "list[str]":
        """More-indented lines after a plain scalar (blank lines kept as "")."""
        out: "list[str]" = []
        j = self.i
        while j < len(self.lines):
            ind, body = self.lines[j]
            if not body.strip(" \t"):
                out.append("")
                j += 1
                continue
            if ind <= parent:
                break
            out.append(body)
            j += 1
        while out and out[-1] == "":
            out.pop()
        self.i += len(out) if out else 0
        return out

    def nested(self, ind: int, parent: int) -> object:
        """The node on the lines below a `key:` / `-` at column `parent`: a
        collection, or a scalar that starts on its own line."""
        body = self.lines[self.i][1]
        if body == "-" or body.startswith("- ") or body.startswith("-\t") or self._is_key(body):
            return self.node(ind)
        self.i += 1
        header = _strip_comment(" " + body).strip(" \t")
        if header[:1] in ("|", ">"):
            return _block_scalar(header, self.block(parent), parent)
        return _scalar(body, self.continuation(parent))

    def node(self, indent: int) -> object:
        nxt = self.peek()
        if nxt is None:
            return None
        ind, body = nxt
        if body == "-" or body.startswith("- ") or body.startswith("-\t"):
            return self.seq(ind)
        return self.mapping(ind)

    def value(self, rest: str, parent: int, seq_ok_at: int) -> object:
        """The value after `key:` (rest of line) for a key at column `parent`."""
        if _strip_comment(" " + rest).strip(" \t") == "" and not rest.strip(" \t").startswith(("&", "!")):
            nxt = self.peek()
            if nxt is None:
                return None
            ind, body = nxt
            is_seq = body == "-" or body.startswith("- ") or body.startswith("-\t")
            if ind > parent or (ind == seq_ok_at and is_seq):
                return self.nested(ind, parent)
            return None
        header = _strip_comment(" " + rest).strip(" \t")
        if header[:1] in ("|", ">"):
            return _block_scalar(header, self.block(parent), parent)
        return _scalar(rest, self.continuation(parent))

    def block(self, parent: int) -> "list[str]":
        """Raw lines of a block scalar: everything more indented than its key, blanks included."""
        out: "list[str]" = []
        while self.i < len(self.lines):
            ind, body = self.lines[self.i]
            if body.strip(" \t") and ind <= parent:
                break
            out.append(" " * ind + body)
            self.i += 1
        return out

    def mapping(self, indent: int) -> dict:
        out: dict = {}
        while True:
            nxt = self.peek()
            if nxt is None or nxt[0] < indent:
                return out
            ind, body = nxt
            if ind > indent:
                raise YamlError("bad indentation")
            self.i += 1
            key, rest = self._key(body)
            out[key] = self.value(rest, indent, indent)

    def seq(self, indent: int) -> list:
        out: list = []
        while True:
            nxt = self.peek()
            if nxt is None or nxt[0] < indent:
                return out
            ind, body = nxt
            if ind > indent:
                raise YamlError("bad indentation")
            if not (body == "-" or body.startswith("- ") or body.startswith("-\t")):
                return out  # the enclosing mapping's next key
            self.i += 1
            rest = body[1:]
            pad = len(rest) - len(rest.lstrip(" "))
            rest = rest.lstrip(" ")
            col = indent + 1 + pad
            if rest.strip(" \t") == "" or rest.lstrip(" \t").startswith("#"):
                nxt = self.peek()
                out.append(self.nested(nxt[0], indent) if nxt is not None and nxt[0] > indent else None)
            elif rest == "-" or rest.startswith("- "):
                self.lines.insert(self.i, (col, rest))
                out.append(self.seq(col))
            elif self._is_key(rest):
                self.lines.insert(self.i, (col, rest))
                out.append(self.mapping(col))
            else:
                out.append(_scalar(rest, self.continuation(indent)))

    @staticmethod
    def _is_key(body: str) -> bool:
        if body[:1] in ("[", "{"):
            return False  # a flow collection is a node, never a `key:` line
        if body.startswith('"') or body.startswith("'"):
            try:
                _, rest = (_double_quoted if body[0] == '"' else _single_quoted)(body)
            except YamlError:
                return False
            return bool(re.match(r"[ \t]*:([ \t]|\Z)", rest))
        return bool(re.search(r":([ \t]|\Z)", _strip_comment(body)))

    @staticmethod
    def _key(body: str) -> "tuple[str, str]":
        if body.startswith('"') or body.startswith("'"):
            k, rest = (_double_quoted if body[0] == '"' else _single_quoted)(body)
            m = re.match(r"[ \t]*:([ \t]|\Z)", rest)
            if not m:
                raise YamlError("quoted key without ':'")
            return k, rest[m.end():]
        m = re.search(r":([ \t]|\Z)", _strip_comment(body))
        if not m:
            raise YamlError("line is not a `key: value` entry")
        key = body[:m.start()].rstrip(" \t")
        if not key or key[0] in "[]{}&*!|>%@`#,?" or key.startswith("- "):
            raise YamlError("key outside the card subset")
        return key, body[m.end():]


def _load_document(lines: "list[tuple[int, str]]") -> object:
    reader = _Reader(lines)
    first = reader.peek()
    if first is None:
        return None
    if first[0] != 0:
        raise YamlError("document does not start at column 0")
    body = first[1]
    if not (body == "-" or body.startswith("- ")) and not _Reader._is_key(body):
        reader.i += 1
        cont = reader.continuation(-1)
        if reader.peek() is not None:
            raise YamlError("bare scalar followed by more lines")
        return _scalar(body, cont)
    val = reader.node(0)
    if reader.peek() is not None:
        raise YamlError("trailing content")
    return val


def yaml_load(text: str) -> object:
    """A stream of several documents loads as a list of them, as the card reader did."""
    docs = [_load_document(d) for d in _documents(text)]
    if not docs:
        return None
    return docs[0] if len(docs) == 1 else docs


# ------------------------------------------------------------- read/parse ----
def parse_card(text: str, branch: str) -> dict:
    """Tolerant reader for our own block-style YAML output. Recovers statuses/
    summaries/descriptions/items/substeps + meta so a rewrite preserves earlier
    phases. A YAML parse failure degrades to the manual line reader."""
    try:
        raw = yaml_load(text)
    except Exception:
        return manual_parse(text, branch)
    return from_yaml_dict(raw, branch)


def field(raw: dict, k: str, d: object = "") -> str:
    """`raw.get(k, d) or ""` then str()"""
    v = raw[k] if k in raw else d
    return py_str(v) if py_truthy(v) else ""


def from_yaml_dict(raw: object, branch: str) -> dict:
    if not is_dict(raw):
        return blank_state(branch)
    assert isinstance(raw, dict)
    st = blank_state(branch)
    st["branch"] = field(raw, "branch", branch) or branch
    for k in ("title", "spec", "issue", "session", "note"):
        st[k] = field(raw, k)
    phases_raw = raw.get("phases") if py_truthy(raw.get("phases")) else {}
    if isinstance(phases_raw, dict):
        for p in PHASES:
            pr = phases_raw.get(p)
            if not isinstance(pr, dict):
                continue
            ph = st["phases"][p]
            ph["status"] = valid(py_str(pr["status"] if "status" in pr else "pending"))
            ph["summary"] = field(pr, "summary")
            if "description" in pr:
                ph["description"] = field(pr, "description")
            if isinstance(pr.get("items"), list):
                ph["items"] = [norm_item(x) for x in pr["items"] if isinstance(x, dict)]
            ss_raw = pr.get("substeps")
            if p == "review" and isinstance(ss_raw, dict) and "substeps" in ph:
                for s in SUBSTEPS:
                    ph["substeps"][s] = valid_substep(py_str(ss_raw[s] if s in ss_raw else "pending"))
    return st


def set_item(item: dict, key: str, val: str) -> None:
    if key not in ITEM_KEYS:
        return
    if key == "status":
        item["status"] = valid(js_trim(val))
    else:
        item[key] = unquote(val)


def manual_parse(text: str, branch: str) -> dict:
    """Line-by-line fallback for text the YAML parser rejects."""
    st = blank_state(branch)
    cur_phase = None
    mode = None  # None | "items" | "substeps"
    cur_item = None

    def close_item() -> None:
        nonlocal cur_item
        if cur_item is not None and cur_phase and (cur_item.get("title") or cur_item.get("id")):
            st["phases"][cur_phase].setdefault("items", []).append(cur_item)
        cur_item = None

    for raw in re.split(r"\r\n|\r|\n", text):
        if not js_trim(raw) or js_trim_start(raw).startswith("#"):
            continue
        indent = len(raw) - len(js_trim_start(raw))
        line = js_trim(raw)

        mt = re.match(r"(branch|title|spec|issue|session|updated|note):" + S + r"*(.*)\Z", line, re.S)
        if indent == 0 and mt:
            close_item()
            k, v = mt.group(1), unquote(mt.group(2))
            if k != "updated":
                st[k] = v or st[k]
            cur_phase, mode = None, None
            continue
        if indent == 0 and line.startswith("phases:"):
            close_item()
            cur_phase, mode = None, None
            continue

        mp = re.fullmatch(r"([a-z]+):" + S + r"*", line)
        if indent == 2 and mp and mp.group(1) in PHASES:
            close_item()
            cur_phase, mode = mp.group(1), None
            continue

        if not cur_phase:
            continue

        if indent == 4:
            close_item()
            if line.startswith("items:"):
                mode = "items"
                continue
            if line.startswith("substeps:"):
                mode = "substeps"
                continue
            mode = None
            ms = re.match(r"status:" + S + r"*(\w+)", line, re.A)
            if ms:
                st["phases"][cur_phase]["status"] = valid(ms.group(1))
                continue
            msum = re.match(r"summary:" + S + r"*(.*)\Z", line, re.S)
            if msum:
                st["phases"][cur_phase]["summary"] = unquote(msum.group(1))
                continue
            mdesc = re.match(r"description:" + S + r"*(.*)\Z", line, re.S)
            if mdesc:
                st["phases"][cur_phase]["description"] = unquote(mdesc.group(1))
                continue
            continue

        if mode == "substeps" and cur_phase == "review":
            mss = re.match(r"([a-z]+):" + S + r"*(\w+)", line, re.A)
            ss = st["phases"]["review"].get("substeps")
            if mss and mss.group(1) in SUBSTEPS and ss is not None:
                ss[mss.group(1)] = valid_substep(mss.group(2))
            continue

        if mode == "items":
            mnew = re.match(r"-" + S + r"+(\w+):" + S + r"*(.*)\Z", line, re.A | re.S)
            if mnew:
                close_item()
                cur_item = {}
                set_item(cur_item, mnew.group(1), mnew.group(2))
                continue
            mkv = re.match(r"(\w+):" + S + r"*(.*)\Z", line, re.A | re.S)
            if mkv and cur_item is not None:
                set_item(cur_item, mkv.group(1), mkv.group(2))
            continue
    close_item()
    return st


# ---------------------------------------------------------------- render ----
def q(s: str) -> str:
    flat = " ".join(x for x in re.split(S + "+", s) if x)
    return '"' + flat.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_items(items: list) -> "list[str]":
    lines = ["    items:"]
    for it in items:
        first = True

        def emit(k: str, v: str, quote: bool) -> None:
            nonlocal first
            lines.append(f"{'      - ' if first else '        '}{k}: {q(v) if quote else v}")
            first = False

        if it.get("id"):
            emit("id", it["id"], False)
        emit("title", it.get("title") or "", True)
        if it.get("description"):
            emit("description", it["description"], True)
        emit("status", it.get("status") or "pending", False)
    return lines


def render(st: dict) -> str:
    out = [f"branch: {st['branch']}", f"title: {st['title'] or humanize(st['branch'])}"]
    if st["spec"]:
        out.append(f"spec: {st['spec']}")
    if st["issue"]:
        out.append(f"issue: {st['issue']}")
    if st["session"]:
        out.append(f"session: {q(st['session'])}")
    out.append(f"updated: {stamp(False)}")
    out.append(f"note: {q(st['note']) if st['note'] else chr(34) * 2}")
    out.append("")
    out.append("phases:")
    for p in PHASES:
        ph = st["phases"][p]
        out.append(f"  {p}:")
        out.append(f"    status: {ph['status']}")
        out.append(f"    summary: {q(ph['summary']) if ph['summary'] else chr(34) * 2}")
        if "description" in ph:
            out.append(f"    description: {q(ph['description']) if ph['description'] else chr(34) * 2}")
        if ph.get("items"):
            out.extend(render_items(ph["items"]))
        if p == "review":
            out.append("    substeps:")
            ss = ph.get("substeps") or {}
            for s in SUBSTEPS:
                out.append(f"      {s}: {ss.get(s, 'pending')}")
    return "\n".join(out) + "\n"


def atomic_write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


# ------------------------------------------------------------------ args ----
VERBS = ["enter", "done", "block", "set", "substep", "done-all"]
OPTIONS = ["summary", "description", "items-json", "reason", "note", "branch", "title", "spec", "issue", "session", "dashboard"]

PROG = os.path.basename(sys.argv[0] if sys.argv and sys.argv[0] else "progress_report.py")
USAGE_PAD = " " * len(f"usage: {PROG} ")
USAGE = (
    f"usage: {PROG} [-h] [--summary SUMMARY] [--description DESCRIPTION]\n"
    f"{USAGE_PAD}[--items-json ITEMS_JSON] [--reason REASON]\n"
    f"{USAGE_PAD}[--note NOTE] [--branch BRANCH] [--title TITLE]\n"
    f"{USAGE_PAD}[--spec SPEC] [--issue ISSUE] [--session SESSION]\n"
    f"{USAGE_PAD}[--dashboard DASHBOARD]\n"
    f"{USAGE_PAD}{{{','.join(VERBS)}}} [rest ...]\n"
)


def usage_error(msg: str) -> "None":
    sys.stderr.write(f"{USAGE}{PROG}: error: {msg}\n")
    sys.exit(2)


def parse_args(argv: "list[str]") -> dict:
    """argparse's surface (prefix matching, --opt=value, `--`), hand-rolled so the
    usage text never depends on the Python version or terminal width."""
    opts: dict = {}
    positionals: "list[str]" = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            positionals.extend(argv[i + 1:])
            break
        if a in ("-h", "--help"):
            sys.stdout.write(f"{USAGE}\nUpdate a dashboard branch-status card.\n")
            sys.exit(0)
        if a.startswith("--"):
            eq = a.find("=")
            name = a[2:] if eq == -1 else a[2:eq]
            # argparse accepts any unambiguous prefix of a long option
            hits = [o for o in OPTIONS if o == name or o.startswith(name)]
            opt = name if name in hits else hits[0] if len(hits) == 1 else None
            if opt is None:
                if len(hits) > 1:
                    usage_error(f"ambiguous option: --{name} could match {', '.join('--' + h for h in hits)}")
                usage_error(f"unrecognized arguments: {a}")
            if eq != -1:
                val = a[eq + 1:]
            else:
                val = argv[i + 1] if i + 1 < len(argv) else None
                if val is None or (val.startswith("-") and val != "-"):
                    usage_error(f"argument --{opt}: expected one argument")
                i += 1
            opts[opt] = val
            i += 1
            continue
        positionals.append(a)
        i += 1
    if not positionals:
        usage_error("the following arguments are required: verb")
    verb, rest = positionals[0], positionals[1:]
    if verb not in VERBS:
        usage_error(f"argument verb: invalid choice: '{verb}' (choose from {', '.join(repr(v) for v in VERBS)})")
    return {"verb": verb, "rest": rest, "opts": opts}


# ----------------------------------------------------------------- verbs ----
def _js_number(s: str) -> float:
    return float(s)


def _reject_constant(name: str) -> None:
    raise ValueError(f"Unexpected token '{name}'")


def apply_detail(st: dict, phase: str, a: dict) -> None:
    o = a["opts"]
    if o.get("summary"):
        st["phases"][phase]["summary"] = o["summary"]
    if o.get("description"):
        st["phases"][phase]["description"] = o["description"]
    items_json = o.get("items-json")
    if items_json is not None:
        try:
            # JSON.parse: numbers are doubles; NaN/Infinity are not JSON
            data = json.loads(items_json, parse_int=_js_number, parse_constant=_reject_constant)
        except (ValueError, RecursionError) as e:
            die(f"error: --items-json is not valid JSON: {e}")
        if isinstance(data, list):
            st["phases"][phase]["items"] = [norm_item(x) for x in data if isinstance(x, dict)]


def apply_verb(st: dict, a: dict, target: "str | None") -> dict:
    o = a["opts"]
    for k in ("title", "spec", "issue", "session"):
        if o.get(k):
            st[k] = o[k]
    if not st["title"]:
        st["title"] = humanize(st["branch"])
    if not st["spec"]:
        st["spec"] = slugify(st["branch"].split("/")[-1])

    verb = a["verb"]
    if verb in ("enter", "done", "block", "set"):
        phase = target or ""
        if phase not in PHASES:
            die(f"error: unknown phase '{phase}' (want: {', '.join(PHASES)})")
        idx = PHASES.index(phase)
        if verb == "enter":
            for i, p in enumerate(PHASES):
                st["phases"][p]["status"] = "done" if i < idx else "active" if i == idx else "pending"
            apply_detail(st, phase, a)
        elif verb == "done":
            for p in PHASES[:idx]:
                st["phases"][p]["status"] = "done"
            st["phases"][phase]["status"] = "done"
            apply_detail(st, phase, a)
        elif verb == "set":
            apply_detail(st, phase, a)
        else:
            reason = o.get("reason") or "blocked"
            st["phases"][phase]["status"] = "blocked"
            st["phases"][phase]["summary"] = reason
            st["note"] = reason
    elif verb == "substep":
        review = st["phases"]["review"]
        ss = review.setdefault("substeps", {s: "pending" for s in SUBSTEPS})
        for pair in a["rest"]:
            if "=" not in pair:
                die(f"error: substep needs k=v, got '{pair}'")
            k, v = pair.split("=", 1)
            if k not in SUBSTEPS:
                die(f"error: unknown substep '{k}' (want: {', '.join(SUBSTEPS)})")
            if v not in SUBSTEP_STATUSES:
                die(f"error: unknown substep status '{v}' for '{k}' (want: {', '.join(SUBSTEP_STATUSES)})")
            ss[k] = v
        if review["status"] not in ("done", "blocked"):
            review["status"] = "active"
            for p in PHASES[:PHASES.index("review")]:
                st["phases"][p]["status"] = "done"
    else:
        for p in PHASES:
            st["phases"][p]["status"] = "done"
        ss = st["phases"]["review"].setdefault("substeps", {})
        for s in SUBSTEPS:
            if ss.get(s) != "skipped":
                ss[s] = "done"

    if o.get("note"):
        st["note"] = o["note"]
    return st


def node_error(e: OSError, path: str) -> str:
    """The message Node/Bun's readFileSync gives, so the log reads as before."""
    if e.errno == errno.ENOENT:
        return f"ENOENT: no such file or directory, open '{path}'"
    if e.errno == errno.EISDIR:
        return "EISDIR: illegal operation on a directory, read"
    if e.errno == errno.EACCES:
        return f"EACCES: permission denied, open '{path}'"
    return f"{errno.errorcode.get(e.errno or 0, 'EIO')}: {e.strerror}, open '{path}'"


# ------------------------------------------------------------------ main ----
def main() -> None:
    a = parse_args(sys.argv[1:])
    phase_verb = a["verb"] in ("enter", "done", "block", "set")
    target = (a["rest"][0] if a["rest"] else None) if phase_verb else None
    if phase_verb and not target:
        die(f"error: '{a['verb']}' needs a phase name")

    branch = a["opts"].get("branch") or current_branch()
    rest = " ".join(a["rest"])
    log(f"[{branch}] {a['verb']} {rest}")

    branches = os.path.join(resolve_dashboard(a["opts"].get("dashboard")), "branches")
    if not os.path.isdir(branches):
        msg = f"no dashboard at {branches} — skipping"
        print(f"progress_report: {msg} (not an error)")
        log(f"[{branch}] SKIP {msg}")
        return

    slug = slugify(branch)
    # Support reading an existing .md card from a prior format; always write .yaml.
    yaml_path = os.path.join(branches, slug + ".yaml")
    md_path = os.path.join(branches, slug + ".md")
    src_path = yaml_path if os.path.exists(yaml_path) else md_path if os.path.exists(md_path) else None

    if src_path:
        try:
            with open(src_path, encoding="utf-8", errors="replace", newline="") as f:
                st = parse_card(f.read(), branch)
        except Exception as e:
            detail = node_error(e, src_path) if isinstance(e, OSError) else str(e)
            msg = f"could not parse {src_path} ({detail}); starting fresh"
            print(f"progress_report: {msg}")
            log(f"[{branch}] ERROR {msg}")
            st = blank_state(branch)
        st["branch"] = branch
        # Migrate: remove old .md file after first successful read
        if src_path == md_path:
            try:
                os.unlink(md_path)
            except OSError:
                pass
    else:
        st = blank_state(branch)

    a["opts"]["branch"] = branch
    st = apply_verb(st, a, target)
    atomic_write(yaml_path, render(st))

    phase_statuses = " | ".join(f"{p}:{st['phases'][p]['status']}" for p in PHASES)
    review_ss = st["phases"]["review"].get("substeps") or {}
    active_ss = [s for s in SUBSTEPS if review_ss.get(s) == "active"]
    ss_part = f" substeps:{','.join(active_ss)}" if active_ss else ""
    log(f"[{branch}] OK {a['verb']} {rest} — {phase_statuses}{ss_part}")

    print(f"progress_report: {a['verb']} -> {yaml_path}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    # Bun hands the script argv with invalid UTF-8 already replaced by U+FFFD;
    # Python's surrogate escapes would crash the card write and every echo.
    sys.argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv]
    main()
