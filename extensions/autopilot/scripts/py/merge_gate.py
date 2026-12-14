#!/usr/bin/env python3
"""autopilot extension: merge_gate.py — may this run merge its own PR? (issue #128)

Merge-on-green is opt-in and off by default: with no `merge_on_green_labels` in
.specify/extensions/autopilot/autopilot-config.yml, every run stops at a draft PR.
This script answers only the mechanical half — config, labels, paths, CI checks.
The coordinator still owns the judgment half (gates green, no unresolved review
finding) and asks this only once that half is clean.

Usage: merge-gate.py <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]
  --ready-at: when `gh pr ready` ran; a SKIPPED check completed before it is a
  draft-time leftover, not a result.
Prints one line. Exit 0 `MERGE: ok`; 1 `DRAFT: <reason>`; 2 `UNKNOWN: <reason>`
(gh or the config unreadable). Anything but exit 0 means leave the PR a draft.

Importable (selftest-merge-gate.py drives list_key and decide); merge-gate.py
beside it is the CLI entry point.
"""
import json
import os
import re
import subprocess
import sys
from functools import lru_cache

# Labels that keep a PR a draft whatever the config says.
NEVER_LABELS = {"epic", "on-hold", "on hold"}

# JavaScript's \s and String#trim set (Python's \s differs: it adds \x1c-\x1f and
# \x85 and drops ﻿), and its `.`, which stops at every line terminator.
_WS = "[\t\n\x0b\x0c\r \xa0  -     　﻿]"
_WS_CHARS = "\t\n\x0b\x0c\r \xa0                　﻿"
_DOT = "[^\n\r  ]"


def _trim(s):
    return s.strip(_WS_CHARS)


def _unq(s):
    return _trim(re.sub("^[\"']|[\"']\\Z", "", _trim(s)))


def list_key(yml, key):
    """A list-valued key: `key: [a, b]`, a `key:` block of `- a` lines (indented or
    not), or a single scalar `key: a`. [] when the key is absent or empty; None
    when it is present but not one of those shapes (a bracket list spread over
    lines, a block scalar, a duplicate key). None is a refusal, never "no entries":
    an unreadable never-paths list must not read as "nothing is protected"."""
    lines = re.split(r"\r?\n", yml)
    hits = [i for i, l in enumerate(lines) if l.startswith(f"{key}:")]
    if not hits:
        return []
    if len(hits) > 1:
        return None  # YAML keeps the last; refuse rather than guess
    at = hits[0]
    rest = _trim(re.sub(f"{_WS}+#{_DOT}*\\Z", "", lines[at][len(key) + 1 :]))
    if rest.startswith("["):
        if not rest.endswith("]"):
            return None
        # Split on commas outside {a,b} brace groups.
        return [x for x in (_unq(p) for p in re.split(r",(?![^{]*\})", rest[1:-1])) if x]
    if re.match(r"[>|&*!%@`{]", rest):
        return None  # block scalar, anchor, tag, flow map
    if rest:
        return [_unq(rest)]
    items = []
    for l in lines[at + 1 :]:
        if re.fullmatch(f"{_WS}*(#{_DOT}*)?", l):
            continue
        m = re.fullmatch(f"{_WS}*-{_WS}*({_DOT}*?)({_WS}+#{_DOT}*)?", l)
        if not m:
            if re.match(_WS, l):
                return None  # indented, but not a "- a" item (e.g. a next-line [..])
            break
        items.append(_unq(m.group(1) or ""))
    return [x for x in items if x]


# --- Bun.Glob#match, ported ------------------------------------------------
# merge_on_green_never_paths was matched with `new Bun.Glob(glob).match(file)`
# (bun 1.4.5, Dots::Match, `/` the only separator). These functions reproduce
# that matcher, which is not a regex engine: a pattern without groups runs
# glob-match's greedy loop (only the last `*`/`**` is a backtrack point, and its
# quirks with it), while `{}`/`@()` groups are alternatives tried one by one, and
# `?()`/`*()`/`+()`/`!()` are searched completely. Checked against bun itself
# on random pattern/path pairs: no difference in 600k pairs of literals, `?`,
# `*`, `**`, classes, escapes, braces, ranges and extglobs. Known gap: a `**`
# inside a group alternative next to another `**` or group (`{**,a}{/**,b}`)
# differs in ~0.2% of such pairs; never-paths are not written like that.
#   ?  one character, not `/`      *  any run inside a segment
#   ** any run across segments, only as a whole segment (else a `*`)
#   [ab] [a-z] [!a] [^a]  classes (a closed `[` only; `[` alone is literal)
#   {a,b} {1..3} {a..e} {1..9..2} {01..10}  alternatives and ranges
#   ?(a|b) *(a|b) +(a|b) @(a|b) !(a|b)  extglobs
#   \x  escape (`\b` `\n` `\r` `\t` are control characters, as in bun)
#   leading `!`  negates the result (not `!(`)

_ESC = {"a": "a", "b": "\x08", "n": "\n", "r": "\r", "t": "\t"}


def _class_match(g, open_, c):
    """(hit, index after `]`) for the class at g[open_] against c; None if unclosed."""
    i = open_ + 1
    neg = False
    if i < len(g) and g[i] in "^!":
        neg = True
        i += 1

    def char(i):
        ch = g[i]
        if ch == "\\":
            i += 1
            if i >= len(g):
                return None
            return _ESC.get(g[i], g[i]), i + 1
        return ch, i + 1

    first = True
    hit = False
    while i < len(g) and (first or g[i] != "]"):
        r = char(i)
        if r is None:
            return None
        low, i = r
        high = low
        if i + 1 < len(g) and g[i] == "-" and g[i + 1] != "]":
            r = char(i + 1)
            if r is None:
                return None
            high, i = r
        if low <= c <= high:
            hit = True
        first = False
    if i >= len(g):
        return None
    return hit != neg, i + 1


def _class_end(g, i):
    """Index of the `]` closing the class opened at g[i], or -1."""
    j = i + 1
    n = len(g)
    if j < n and g[j] in "!^":
        j += 1
    if j < n and g[j] == "]":
        j += 1
    while j < n:
        c = g[j]
        if c == "\\":
            j += 2
            continue
        if c == "]":
            return j
        j += 1
    return -1


def _find_close(g, i, open_ch, close_ch):
    """Index of the bracket closing the group opened at g[i]; -1 when unclosed."""
    depth = 0
    j = i
    n = len(g)
    while j < n:
        c = g[j]
        if c == "\\":
            j += 2
            continue
        if c == "[" and j != i:
            k = _class_end(g, j)
            if k > 0:
                j = k + 1
                continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _split_idx(g, lo, hi, seps):
    """Indexes of the top-level separators in g[lo:hi]."""
    out = []
    db = dp = 0
    j = lo
    while j < hi:
        c = g[j]
        if c == "\\" and j + 1 < hi:
            j += 2
            continue
        if c == "[":
            k = _class_end(g, j)
            if 0 < k < hi:
                j = k + 1
                continue
        if c == "{":
            db += 1
        elif c == "}":
            db -= 1
        elif c == "(":
            dp += 1
        elif c == ")":
            dp -= 1
        if c in seps and db == 0 and dp == 0:
            out.append(j)
        j += 1
    return out


def _split_top(body, seps):
    cuts = _split_idx(body, 0, len(body), seps)
    bounds = [-1] + cuts + [len(body)]
    return [body[bounds[x] + 1 : bounds[x + 1]] for x in range(len(bounds) - 1)]


def _is_int(x):
    return re.fullmatch(r"-?[0-9]+", x) is not None


def _range(body):
    """`{1..3}`, `{a..e}`, `{1..9..2}`, `{01..10}` → the values; None if not a range."""
    parts = body.split("..")
    if len(parts) not in (2, 3):
        return None
    a, b = parts[0], parts[1]
    step = 1
    if len(parts) == 3:
        if not _is_int(parts[2]):
            return None
        step = abs(int(parts[2])) or 1
    if _is_int(a) and _is_int(b):
        ia, ib = int(a), int(b)
        width = 0
        if any(len(x.lstrip("-")) > 1 and x.lstrip("-").startswith("0") for x in (a, b)):
            width = max(len(a), len(b))
        out = []
        for v in (range(ia, ib + 1, step) if ia <= ib else range(ia, ib - 1, -step)):
            s = str(v)
            if width:
                s = ("-" if v < 0 else "") + str(abs(v)).zfill(width - (1 if v < 0 else 0))
            out.append(s)
        return out
    if re.fullmatch("[A-Za-z]", a) and re.fullmatch("[A-Za-z]", b):
        oa, ob = ord(a), ord(b)
        return [chr(v) for v in (range(oa, ob + 1, step) if oa <= ob else range(oa, ob - 1, -step))]
    return None


def _expand(text, src, alt_open, alt_close):
    """[(pattern, src)] with every `{}`/`@()` group written out. src[i] is the index
    of text[i] in the pattern as written (-1 for range output); alt_open/alt_close
    collect the written indexes of the delimiters that start/end an alternative."""
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            k = _class_end(text, i)
            if k > 0:
                i = k + 1
                continue
        grp = None
        if c == "@" and text[i + 1 : i + 2] == "(":
            k = _find_close(text, i + 1, "(", ")")
            if k > 0:
                opens = [i + 1] + _split_idx(text, i + 2, k, "|")
                grp = (k, opens, None)
        elif c == "{":
            k = _find_close(text, i, "{", "}")
            if k > 0:
                seps = _split_idx(text, i + 1, k, ",")
                grp = (k, [i] + seps, None if seps else _range(text[i + 1 : k]))
        if grp is not None:
            k, opens, rng = grp
            alt_open.update(src[o] for o in opens if src[o] >= 0)
            alt_close.update(src[o] for o in opens[1:] + [k] if src[o] >= 0)
            out = []
            if rng is not None:
                for v in rng:
                    out.extend(_expand(text[:i] + v + text[k + 1 :], src[:i] + [-1] * len(v) + src[k + 1 :],
                                       alt_open, alt_close))
            else:
                bounds = opens + [k]
                for x in range(len(opens)):
                    a, b = bounds[x] + 1, bounds[x + 1]
                    out.extend(_expand(text[:i] + text[a:b] + text[k + 1 :], src[:i] + src[a:b] + src[k + 1 :],
                                       alt_open, alt_close))
            return out
        i += 1
    return [(text, src)]


class _Shape:
    """Where a written-out alternative came from, for the `**` rules: a `**` is two
    adjacent `*`s of the pattern as written, and a whole segment when the pattern
    has `/` (or its start/end) around it. An alternative's own start counts as a
    segment start when a `/` follows the `**` inside that alternative."""

    def __init__(self, g, src, orig, alt_open, alt_close):
        self.g, self.src, self.orig = g, src, orig
        self.alt_open, self.alt_close = alt_open, alt_close

    def adj(self, i):
        s = self.src
        return s[i] >= 0 and s[i + 1] == s[i] + 1

    def run(self, i, k):
        s = self.src
        return all(s[i + x] >= 0 and s[i + x] == s[i] + x for x in range(k))

    def prefix(self, at):
        g, s = self.g, self.src
        if s[at] <= 0:
            return s[at] == 0
        o = s[at] - 1
        if self.orig[o] == "/":
            return True
        if o in self.alt_open:
            if at == 0 or g[at - 1] == "/":
                return True
            return at + 2 < len(g) and g[at + 2] == "/" and s[at + 2] == s[at] + 2
        return False

    def suffix(self, at):
        g = self.g
        o = self.src[at + 1] + 1
        if o >= len(self.orig) or self.orig[o] == "/":
            return True
        if o in self.alt_close:
            return at + 2 >= len(g) or g[at + 2] == "/"
        return False

    def tail_is_slash_star(self, gi):
        """The pattern as written ends with `**/*` at this `**`."""
        o = self.src[gi - 1] + 1
        orig = self.orig
        return (len(orig) - o == 2 and orig[o] == "/" and orig[o + 1] == "*"
                and len(self.g) - gi == 2 and self.src[gi] == o and self.src[gi + 1] == o + 1)

    def uses_alt_start(self):
        g, s = self.g, self.src
        for at in range(len(g) - 1):
            if g[at] == "*" and g[at + 1] == "*" and s[at] > 0 and s[at + 1] == s[at] + 1:
                if s[at] - 1 in self.alt_open and not (at == 0 or g[at - 1] == "/"):
                    return True
        return False


def _skip_globstars(g, gi, sh):
    gi += 2
    while gi + 4 <= len(g) and g[gi : gi + 4] == "/**/" and sh.run(gi - 2, 6):
        gi += 3
    if gi + 3 == len(g) and g[gi : gi + 3] == "/**" and sh.run(gi - 2, 5):
        gi += 3
    return gi - 2


def _greedy(g, p, sh):
    """glob-match's loop: literals, `?`, classes, `*`, `**`; one backtrack point."""
    gi = pi = 0
    wc = (0, 0)  # (glob index, path index) to go back to
    gs = (0, 0)  # the same for the last `**`
    n, m = len(g), len(p)

    def skip_to_separator(wc, is_end_invalid):
        if pi == m:
            wc = (wc[0], wc[1] + 1)
            return wc, wc
        idx = pi
        while idx < m and p[idx] != "/":
            idx += 1
        if is_end_invalid or idx != m:
            idx += 1
        wc = (wc[0], idx)
        return wc, wc

    while gi < n or pi < m:
        if gi < n:
            ch = g[gi]
            stuck = False
            if ch == "*":
                is_gs = gi + 1 < n and g[gi + 1] == "*" and sh.adj(gi)
                is_whole = False
                if is_gs:
                    is_whole = sh.prefix(gi) and sh.suffix(gi)
                    if gi + 3 < n and g[gi + 3] == "*":
                        gi = _skip_globstars(g, gi, sh)
                wc = (gi, pi + 1)
                in_gs = False
                if is_gs:
                    gi += 2
                    is_end_invalid = gi < n
                    if is_end_invalid and pi == m and sh.tail_is_slash_star(gi):
                        continue
                    if is_whole or (sh.prefix(gi - 2) and sh.suffix(gi - 2)):
                        if not is_end_invalid:
                            return True  # a trailing `**` matches the rest of the path
                        gi += 1
                        wc, gs = skip_to_separator(wc, is_end_invalid)
                        in_gs = True
                else:
                    gi += 1
                if not in_gs and pi < m and p[pi] == "/":
                    wc = gs
                continue
            if ch == "?":
                if pi < m:
                    if p[pi] != "/":
                        gi += 1
                        pi += 1
                        continue
                    stuck = True
            elif ch == "[" and pi < m:
                r = _class_match(g, gi, p[pi])
                if r is not None:  # an unclosed `[` is literal
                    if r[0]:
                        gi = r[1]
                        pi += 1
                        continue
                    stuck = True
            if not stuck and pi < m:
                cc, j = ch, gi
                if ch == "\\" and gi + 1 < n:
                    j = gi + 1
                    cc = _ESC.get(g[j], g[j])
                if p[pi] == cc:
                    gi = j + 1
                    pi += 1
                    if cc == "/":
                        wc = gs
                    continue
        if 0 < wc[1] <= m:
            gi, pi = wc
            continue
        return False
    return True


def _complete(g, p, sh):
    """The same tokens searched completely: a group whose alternative starts a
    `**/` after something other than `/` goes through bun's group automaton."""
    n, m = len(g), len(p)

    @lru_cache(maxsize=None)
    def go(gi, pi):
        if gi == n:
            return pi == m
        ch = g[gi]
        if ch == "*":
            step = 1
            if gi + 1 < n and g[gi + 1] == "*" and sh.adj(gi):
                if sh.prefix(gi) and sh.suffix(gi):
                    if gi + 2 >= n:
                        return True
                    return go(gi + 3, pi) or any(go(gi + 3, q + 1) for q in range(pi, m) if p[q] == "/")
                step = 2
            q = pi
            while True:
                if go(gi + step, q):
                    return True
                if q >= m or p[q] == "/":
                    return False
                q += 1
        if pi >= m:
            return False
        if ch == "?":
            return p[pi] != "/" and go(gi + 1, pi + 1)
        if ch == "[":
            r = _class_match(g, gi, p[pi])
            if r is not None:
                return r[0] and go(r[1], pi + 1)
        cc, j = ch, gi
        if ch == "\\" and gi + 1 < n:
            j = gi + 1
            cc = _ESC.get(g[j], g[j])
        return p[pi] == cc and go(j + 1, pi + 1)

    return go(0, 0)


def _parse(g):
    """Nodes for the complete matcher used with `?()`/`*()`/`+()`/`!()`."""
    nodes = []
    i = 0
    n = len(g)
    while i < n:
        c = g[i]
        if c == "\\":
            if i + 1 < n:
                nodes.append(("lit", _ESC.get(g[i + 1], g[i + 1])))
                i += 2
            else:
                nodes.append(("lit", "\\"))
                i += 1
            continue
        if c in "?*+@!" and i + 1 < n and g[i + 1] == "(":
            k = _find_close(g, i + 1, "(", ")")
            if k > 0:
                alts = tuple(_parse(x) for x in _split_top(g[i + 2 : k], "|"))
                nodes.append(("alt", alts) if c == "@" else ("ext", c, alts))
                i = k + 1
                continue
        if c == "*":
            if i + 1 < n and g[i + 1] == "*" and g[i + 2 : i + 3] != "(":
                j = i
                while j < n and g[j] == "*":
                    j += 1
                if g[j : j + 1] == "(" and _find_close(g, j, "(", ")") > 0:
                    nodes.append(("star",))  # `**(a)` is `*` followed by `*(a)`
                    i = j - 1
                    continue
                whole = (i == 0 or g[i - 1] == "/") and j - i == 2
                if whole and j == n:
                    nodes.append(("gs_end",))
                    i = j
                    continue
                if whole and g[j] == "/":
                    nodes.append(("gs_slash",))
                    i = j + 1
                    continue
                nodes.append(("star",))
                i = j
                continue
            nodes.append(("star",))
            i += 1
            continue
        if c == "?":
            nodes.append(("any",))
            i += 1
            continue
        if c == "[":
            k = _class_end(g, i)
            if k > 0:
                nodes.append(("class", g[i : k + 1]))
                i = k + 1
                continue
        if c == "{":
            k = _find_close(g, i, "{", "}")
            if k > 0:
                body = g[i + 1 : k]
                rng = _range(body) if len(_split_top(body, ",")) == 1 else None
                if rng is not None:
                    nodes.append(("alt", tuple(tuple(("lit", ch) for ch in v) for v in rng)))
                else:
                    nodes.append(("alt", tuple(_parse(x) for x in _split_top(body, ","))))
                i = k + 1
                continue
        nodes.append(("lit", c))
        i += 1
    return tuple(nodes)


def _ends(seq, s, start, end):
    """Every position the node sequence can reach from s[start], within s[:end]."""

    @lru_cache(maxsize=None)
    def go(k, p):
        if k == len(seq):
            return frozenset((p,))
        out = set()
        for q in step(k, p):
            out |= go(k + 1, q)
        return frozenset(out)

    def once(alts, pos):
        out = set()
        for a in alts:
            out |= _ends(a, s, pos, end)
        return out

    def step(k, p):
        node = seq[k]
        t = node[0]
        if t == "lit":
            return [p + 1] if p < end and s[p] == node[1] else []
        if t == "any":
            return [p + 1] if p < end and s[p] != "/" else []
        if t == "class":
            if p >= end:
                return []
            r = _class_match(node[1], 0, s[p])
            return [p + 1] if r and r[0] else []
        if t == "star":
            out = [p]
            q = p
            while q < end and s[q] != "/":
                q += 1
                out.append(q)
            return out
        if t == "gs_end":
            return list(range(p, end + 1))
        if t == "gs_slash":
            return [p] + [q + 1 for q in range(p, end) if s[q] == "/"]
        if t == "alt":
            return once(node[1], p)
        op, alts = node[1], node[2]
        if op == "!":
            # Anything inside the segment, unless the rest of the pattern after
            # one of the alternatives would match from here.
            tail = seq[k + 1 :]
            if any(end in _ends(a + tail, s, p, end) for a in alts):
                return []
            seg = p
            while seg < end and s[seg] != "/":
                seg += 1
            return [q for q in range(p, seg + 1) if not any(q in _ends(a, s, p, q) for a in alts)]
        if op == "?":
            return {p} | once(alts, p)
        reach = set()
        frontier = once(alts, p)
        while frontier - reach:
            new = frontier - reach
            reach |= new
            frontier = set()
            for x in new:
                frontier |= once(alts, x)
        if op == "*":
            reach.add(p)
        return reach

    return go(0, start)


def _has_extglob(g):
    i = 0
    while i < len(g):
        c = g[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            k = _class_end(g, i)
            if k > 0:
                i = k + 1
                continue
        if c in "?*+!" and g[i + 1 : i + 2] == "(" and _find_close(g, i + 1, "(", ")") > 0:
            return True
        i += 1
    return False


def glob_match(glob, path):
    """`new Bun.Glob(glob).match(path)`."""
    bangs = len(glob) - len(glob.lstrip("!"))
    bangs -= 1 if bangs > 0 and glob[bangs : bangs + 1] == "(" else 0  # `!(a)` starts a group
    negated = bangs % 2 == 1
    pat = glob[bangs:]
    if _has_extglob(pat):
        hit = len(path) in _ends(_parse(pat), path, 0, len(path))
    else:
        alt_open, alt_close = set(), set()
        hit = False
        for text, src in _expand(pat, list(range(len(pat))), alt_open, alt_close):
            sh = _Shape(text, src, pat, alt_open, alt_close)
            if (_complete if sh.uses_alt_start() else _greedy)(text, path, sh):
                hit = True
                break
    return hit != negated


# --- the gate ----------------------------------------------------------------

def decide(cfg, labels, files, checks, ready_at=""):
    """The whole decision, pure so the selftest can drive it. cfg is
    {"labels": [...], "never_paths": [...]}; a check is {"state", "completedAt"?}."""
    if not cfg["labels"]:
        return "DRAFT: merge-on-green is off (no merge_on_green_labels)"
    lower = [l.lower() for l in labels]
    never = next((l for l in lower if l in NEVER_LABELS), None)
    if never:
        return f"DRAFT: issue is labelled {never}"
    wanted = [c.lower() for c in cfg["labels"]]
    if not any(l in wanted for l in lower):
        return f"DRAFT: issue carries none of {', '.join(cfg['labels'])}"
    for glob in cfg["never_paths"]:
        hit = next((f for f in files if glob_match(glob, f)), None)
        if hit is not None:
            return f"DRAFT: {hit} matches merge_on_green_never_paths {glob}"
    bad = [c for c in checks if c["state"] not in ("SUCCESS", "NEUTRAL", "SKIPPED")]
    if bad:
        states = list(dict.fromkeys(c["state"] for c in bad))
        return f"DRAFT: {len(bad)} check(s) not green ({', '.join(states)})"
    # A SKIPPED left over from while it was a draft: the run `gh pr ready` triggers has
    # not registered yet, so the real result is still unknown.
    stale = [c for c in checks if c["state"] == "SKIPPED" and c.get("completedAt") and c["completedAt"] < ready_at] if ready_at else []
    if stale:
        return f"DRAFT: {len(stale)} check(s) skipped before the PR was ready; their ready-time run has not registered"
    # Skipped/neutral alone prove nothing: a workflow that skips drafts reports SKIPPED.
    if not any(c["state"] == "SUCCESS" for c in checks):
        return "DRAFT: no CI check succeeded — nothing to be green"
    return "MERGE: ok"


class _Unknown(Exception):
    pass


def _no_constant(name):
    """JSON.parse rejects NaN/Infinity; json.loads would accept them."""
    raise ValueError(f"Unexpected identifier {name!r}")


def gh(*args):
    try:
        r = subprocess.run(["gh", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           encoding="utf-8", errors="replace")
    except OSError:
        raise _Unknown('Executable not found in $PATH: "gh"')
    if r.returncode != 0:
        raise _Unknown(f"gh {' '.join(args[:2])}: {_trim(r.stderr)}")
    try:
        return json.loads(r.stdout, parse_constant=_no_constant)
    except ValueError as e:
        raise _Unknown(f"gh {' '.join(args[:2])}: unparseable JSON: {e}")


def main(argv=None):
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    issue = argv[0] if len(argv) > 0 else None
    pr = argv[1] if len(argv) > 1 else None
    flag = argv[2] if len(argv) > 2 else None
    ready_at = argv[3] if len(argv) > 3 else ""
    if flag is not None and (flag != "--ready-at" or not ready_at):
        print("usage: merge-gate.py <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]", file=sys.stderr)
        sys.exit(2)
    if not re.fullmatch(r"[0-9]+", issue or "") or not re.fullmatch(r"[0-9]+", pr or ""):
        print("usage: merge-gate.py <issue-number> <pr-number>", file=sys.stderr)
        sys.exit(2)

    def unknown(why):
        print(f"UNKNOWN: {why}", flush=True)
        sys.exit(2)

    try:
        top = _trim(subprocess.run(["git", "rev-parse", "--show-toplevel"], stdout=subprocess.PIPE,
                                   encoding="utf-8", errors="replace").stdout)
    except OSError:
        top = ""
    yml = ""
    try:
        with open(f"{top}/.specify/extensions/autopilot/autopilot-config.yml", encoding="utf-8", errors="replace") as f:
            yml = f.read()
    except OSError:
        pass  # no config: off
    labels = list_key(yml, "merge_on_green_labels")
    never_paths = list_key(yml, "merge_on_green_never_paths")
    if labels is None or never_paths is None:
        which = "merge_on_green_labels" if labels is None else "merge_on_green_never_paths"
        unknown(f'autopilot-config.yml: {which} is not a one-line [a, b] or a "- a" list')
    cfg = {"labels": labels, "never_paths": never_paths}
    if not cfg["labels"]:
        print(decide(cfg, [], [], []))
        sys.exit(1)
    try:
        i = gh("issue", "view", issue, "--json", "labels")
        p = gh("pr", "view", pr, "--json", "files,changedFiles,statusCheckRollup")
        # gh caps `files` at 100; a never-path past the cap must not go unchecked.
        if len(p["files"]) < p["changedFiles"]:
            unknown(f"PR changes {p['changedFiles']} files, gh listed {len(p['files'])}")
        # CheckRun carries status/conclusion; StatusContext carries state.
        checks = []
        for c in p["statusCheckRollup"]:
            st = c.get("status")
            if st and st != "COMPLETED":
                state = st
            elif c.get("conclusion") is not None:
                state = c["conclusion"]
            elif c.get("state") is not None:
                state = c["state"]
            else:
                state = ""
            check = {"state": state.upper()}
            if c.get("completedAt") is not None:
                check["completedAt"] = c["completedAt"]
            checks.append(check)
        verdict = decide(cfg, [l["name"] for l in i["labels"]], [f["path"] for f in p["files"]], checks, ready_at)
    except _Unknown as e:
        unknown(str(e))
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        unknown(f"{type(e).__name__}: {e}")
    print(verdict)
    sys.exit(0 if verdict.startswith("MERGE:") else 1)


if __name__ == "__main__":
    main()
