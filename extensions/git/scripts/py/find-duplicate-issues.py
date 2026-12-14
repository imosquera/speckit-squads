#!/usr/bin/env python3
# git extension: find-duplicate-issues.py
# Read-only scan for existing issues that may already cover the work about to
# be filed. It never edits, closes, comments on, or creates anything.
# Each distinctive title token is searched separately (GitHub ANDs terms in one
# query); a candidate scores one point per token hit plus one per token also in
# its title. Closed issues are included on purpose.
#
# Usage:
#   find-duplicate-issues.py --title "<issue title>" [--keyword W]...
#                            [--exclude N]... [--state open|closed|all]
#                            [--limit N] [--min-score N] [--repo OWNER/REPO]
# Output (stdout, best first, callers parse it):
#   score<TAB>number<TAB>state<TAB>labels<TAB>updated<TAB>title<TAB>url
# Summary on stderr. No candidates = no rows, exit 0.
# Exit codes: 0 scan ran, 1 usage/`gh` error.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import math
import os
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # no __pycache__ inside a consumer's committed .specify/
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_common import js_parse, js_stringify  # noqa: E402

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FETCH, MAX_TOKENS = 40, 8

# JavaScript's `\s` / String.prototype.trim set.
_WS = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

USAGE = """usage: find-duplicate-issues.py --title "<issue title>" [--keyword W]...
                        [--exclude N]... [--state open|closed|all]
                        [--limit N] [--min-score N] [--repo OWNER/REPO]"""

STOPWORDS = set(
    (
        "about above added adding also always another because been before being between both cannot could does doing done during each else even every from have having here into itself just like made make making more most much must need needs only other over same should since some such than that their them then there these they this those through under until upon very what when where which while will with without would your"
    ).split(" ")
)


def die(msg: str):
    print(f"[speckit-git-issue] error: {msg}", file=sys.stderr)
    sys.exit(1)


def lower(s: str) -> str:
    """ASCII-only lowercasing (`tr A-Z a-z`)."""
    return re.sub(r"[A-Z]", lambda m: m.group(0).lower(), s)


def js_number(s: str) -> float:
    """JavaScript Number(string)."""
    t = re.sub(f"^[{_WS}]+|[{_WS}]+\\Z", "", s)
    if t == "":
        return 0.0
    m = re.fullmatch(r"0[xX]([0-9a-fA-F]+)|0[oO]([0-7]+)|0[bB]([01]+)", t)
    if m:
        digits, base = next((g, b) for g, b in zip(m.groups(), (16, 8, 2)) if g is not None)
        return float(int(digits, base))
    if re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", t):
        return float(t)
    if re.fullmatch(r"[+-]?Infinity", t):
        return -math.inf if t.startswith("-") else math.inf
    return math.nan


def js_slice_end(n: float, length: int) -> int:
    """The `end` argument of Array.prototype.slice(0, n)."""
    if math.isnan(n):
        return 0
    if math.isinf(n):
        return length if n > 0 else 0
    k = math.trunc(n)
    return max(length + k, 0) if k < 0 else min(k, length)


def js_str(v) -> str:
    """String(v) for JSON-shaped values."""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return "[object Object]"
    if isinstance(v, list):
        return ",".join("" if x is None else js_str(x) for x in v)
    return js_stringify(v)


def tsv(v) -> str:
    """jq @tsv escaping."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
    return js_str(v)


def _utf16(s: str) -> bytes:
    return s.encode("utf-16-be", "surrogatepass")


def main() -> int:
    title, state, limit, min_score, repo = "", "all", 8.0, 3.0, ""
    keywords: list[str] = []
    exclude: list[str] = []
    argv = sys.argv[1:]

    def value(i: int, flag: str) -> str:
        v = argv[i + 1] if i + 1 < len(argv) else ""
        if not v:
            die(f"{flag} needs a value")
        return v

    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--title":
            title = value(i, a)
            i += 1
        elif a == "--keyword":
            keywords.append(value(i, a))
            i += 1
        elif a == "--exclude":
            i += 1
            exclude.append(re.sub(r"^#", "", argv[i] if i < len(argv) else "", count=1))
        elif a == "--state":
            state = value(i, a)
            i += 1
        elif a == "--limit":
            limit = js_number(value(i, a))
            i += 1
        elif a == "--min-score":
            min_score = js_number(value(i, a))
            i += 1
        elif a == "--repo":
            repo = value(i, a)
            i += 1
        elif a in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            if a.startswith("-"):
                die(f"unknown flag: {a}")
            if title:
                die(f"unexpected argument: {a}")
            title = a
        i += 1

    if not title:
        die('usage: find-duplicate-issues.py --title "<issue title>" [--keyword W] [--exclude N] [--state all] [--limit N]')
    if state not in ("open", "closed", "all"):
        die("--state must be one of: open closed all")
    if not shutil.which("gh"):
        die("gh not found — install it or run 'gh auth login'")

    # Strip this repo's own title decorations: `NNN: ` and the split-issue layer prefixes.
    clean = re.sub(f"^[0-9]+:[{_WS}]*", "", title, count=1)
    clean = re.sub(f"^(frontend\\(mock\\)|frontend|backend|wire-up|integration):[{_WS}]*", "", clean, count=1, flags=re.IGNORECASE | re.ASCII)

    # Distinctive tokens only: >=4 chars, no stopwords, longest first (ties reverse
    # alphabetical, as `sort -rn` left them), capped at MAX_TOKENS.
    raw = [t for t in re.split(r"[^a-z0-9]+", lower(" ".join([clean, *keywords]))) if len(t) >= 4 and t not in STOPWORDS]
    uniq = list(dict.fromkeys(raw))
    tokens = sorted(sorted(uniq, reverse=True), key=len, reverse=True)[:MAX_TOKENS]
    searched = " ".join(tokens)

    if not tokens:
        print(f'[speckit-git-issue] duplicate scan: no distinctive terms in "{title}" — nothing to search', file=sys.stderr)
        return 0

    results: list = []
    parse_ok = True
    for k, tok in enumerate(tokens):
        r = subprocess.run(
            [
                "gh", "issue", "list", *(["--repo", repo] if repo else []),
                "--state", state, "--limit", str(FETCH), "--search", f"{tok} in:title,body",
                "--json", "number,title,state,labels,updatedAt,url",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )  # fmt: skip
        if r.returncode != 0:
            if k == 0:
                err = "\n".join(r.stderr.decode("utf-8", "replace").split("\n")[:3])
                die("gh issue list failed: " + re.sub(r"\n+\Z", "", err))
            results.append([])
            continue
        try:
            results.append(js_parse(r.stdout.decode("utf-8", "replace")))
        except ValueError:
            parse_ok = False

    excl = {int(e) for e in exclude if re.fullmatch(r"[0-9]+", e)}

    rows: list[str] = []
    if parse_ok:
        flat: list = []
        for res in results:  # Array.prototype.flat(): one level
            if isinstance(res, list):
                flat.extend(res)
            else:
                flat.append(res)
        groups: dict = {}
        for c in flat:
            if c["number"] in excl:
                continue
            g = groups.get(c["number"])
            if g:
                g["hits"] += 1
            else:
                groups[c["number"]] = {"issue": c, "hits": 1}
        scored = [
            {"issue": g["issue"], "score": g["hits"] + sum(1 for t in tokens if t in lower(g["issue"]["title"]))}
            for g in sorted(groups.values(), key=lambda g: g["issue"]["number"])
        ]
        scored = [c for c in scored if c["score"] >= min_score]
        # stable ascending sort then reverse, as jq's sort_by | reverse
        scored.sort(key=lambda c: (c["score"], _utf16(c["issue"]["updatedAt"])))
        scored.reverse()
        scored = scored[: js_slice_end(limit, len(scored))]
        for entry in scored:
            c, score = entry["issue"], entry["score"]
            labels = ",".join("" if lab.get("name") is None else js_str(lab["name"]) for lab in (c.get("labels") or []))
            cells = [score, c["number"], lower(c["state"]), labels, c["updatedAt"].split("T")[0], c["title"], c["url"]]
            rows.append("\t".join(tsv(v) for v in cells))

    if not rows:
        print(f"[speckit-git-issue] duplicate scan: no similar issues (searched: {searched})", file=sys.stderr)
        return 0

    print(f'[speckit-git-issue] duplicate scan: {len(rows)} candidate(s) for "{clean}"', file=sys.stderr)
    print(f"[speckit-git-issue]   searched: {searched}", file=sys.stderr)
    print("[speckit-git-issue]   score  number  state  labels  updated  title  url", file=sys.stderr)
    print("\n".join(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
