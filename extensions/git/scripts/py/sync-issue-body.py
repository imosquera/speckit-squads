#!/usr/bin/env python3
# git extension: sync-issue-body.py
# Render a feature's spec.md into its tracking issue's body, preserving the
# human-written report below `<!-- speckit:original-report -->` verbatim (#61,
# #63) and keeping split-issue.py's work-breakdown block last. Re-syncs are
# byte-stable. The render itself is render-spec.py; this owns the surgery.
#
# Usage:
#   sync-issue-body.py <issue-number> <spec-path> [--omit S]... [--include S]...
#   sync-issue-body.py <issue-number> --body-file FILE|-      pre-rendered body
#   ... [--dry-run]           compose and print the body, edit nothing
#
#   --omit "<heading>"     drop a `## <heading>` section (default: Success Criteria)
#   --include "<heading>"  keep a section the default omit list drops
#   --body-file FILE       use FILE (or `-`, stdin) as the rendered region
#   --current-body FILE    read the current body from FILE, not gh (testing seam)
#   --render-only          print the rendered region for a spec and stop (the create path)
#   --dry-run              print the composed body to stdout, run no `gh edit`
#
# Exit codes: 0 ok, 1 usage/gh/spec error, 2 the composed body would not carry
# the preserved region through verbatim (never written — a refusal, not a fix).
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import os
import re
import shutil
import subprocess
import sys
import tempfile

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ORIG_BEGIN = "<!-- speckit:original-report -->"
ORIG_END = "<!-- /speckit:original-report -->"
WB_BEGIN = "<!-- speckit:work-breakdown -->"
WB_END = "<!-- /speckit:work-breakdown -->"
# The stub /speckit-git-feature opens the issue with; keep in sync with
# `_issue_body` in create-new-feature. Only the placeholder is dropped.
STUB_MARK = "Stub created by `/speckit-git-feature`"
STUB_LEAD = "Tracking issue for feature: "
STUB_SENTENCE = "Stub created by `/speckit-git-feature`. The full spec body will be filled in by `/speckit-specify`."

HERE = os.path.dirname(os.path.abspath(__file__))

USAGE = """usage: sync-issue-body.py <issue-number> <spec-path> [--omit S]... [--include S]... [--dry-run]
       sync-issue-body.py <issue-number> --body-file FILE|- [--dry-run]
       sync-issue-body.py --render-only <spec-path>"""


def die(msg: str):
    print(f"[speckit-git-issue] error: {msg}", file=sys.stderr)
    sys.exit(1)


def refuse(msg: str):
    print(f"[speckit-git-issue] error: {msg}", file=sys.stderr)
    sys.exit(2)


def out(text: str) -> None:
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8", "surrogateescape"))
    sys.stdout.flush()


def read_utf8(path: str) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace")


def readable(p: str) -> bool:
    return os.access(p, os.R_OK)


# Text helpers mirror the bash original: a "text" is a `$(…)` capture (no
# trailing newlines), and line tools see it as `printf '%s\n' "$text"`.
def cap(lines: list[str]) -> str:
    return re.sub(r"\n+\Z", "", "\n".join(lines))


def lines_of(t: str) -> list[str]:
    return t.split("\n")


def sed_range(t: str, b: str, e: str, keep: bool) -> list[str]:
    """sed '\\|B|,\\|E|p' (keep) or 'd' (not keep): E is looked for from the line
    after B, and an unclosed range runs to EOF."""
    res: list[str] = []
    inside = False
    for line in lines_of(t):
        hit = inside or (b in line)
        if hit == keep:
            res.append(line)
        inside = (e not in line) if inside else hit
    return res


def between(b: str, e: str, t: str) -> str:
    return cap(sed_range(t, b, e, True))


def inner(b: str, e: str, t: str) -> str:
    """between, minus the sentinel lines themselves (sed '1d;$d')."""
    r = sed_range(t, b, e, True)
    return cap(r[1 : len(r) - 1])


def line_of(needle: str, t: str) -> int:
    """1-based line number of the first line containing needle; 0 = absent."""
    for i, line in enumerate(lines_of(t)):
        if needle in line:
            return i + 1
    return 0


def trim_blank(t: str) -> str:
    """Drop leading and trailing blank lines."""
    ls = lines_of(t)
    i = next((k for k, x in enumerate(ls) if x != ""), -1)
    return cap([] if i < 0 else ls[i:])


def strip_stub(t: str) -> str:
    """Remove the placeholder, keeping everything else a reporter added to the stub."""
    return cap([line.replace(STUB_SENTENCE, "", 1) for line in lines_of(t) if not line.startswith(STUB_LEAD)])


def main() -> int:
    issue = spec = body_file = current_file = ""
    dry = render_only = False
    omit = ["Success Criteria"]
    argv = sys.argv[1:]

    def value(i: int, flag: str, what: str) -> str:
        v = argv[i + 1] if i + 1 < len(argv) else ""
        if not v:
            die(f"{flag} needs {what}")
        return v

    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--omit":
            omit.append(value(i, a, "a heading"))
            i += 1
        elif a == "--include":
            keep = value(i, a, "a heading")
            i += 1
            omit = [s for s in omit if s != keep]
        elif a == "--body-file":
            body_file = value(i, a, "a path")
            i += 1
        elif a == "--current-body":
            current_file = value(i, a, "a path")
            i += 1
        elif a == "--render-only":
            render_only = True
        elif a == "--dry-run":
            dry = True
        elif a in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            if a.startswith("-"):
                die(f"unknown flag: {a}")
            if render_only and not spec:
                spec = a
            elif not issue:
                issue = re.sub(r"^#", "", a, count=1)
            elif not spec:
                spec = a
            else:
                die(f"unexpected argument: {a}")
        i += 1

    if not render_only:
        if not issue:
            die("usage: sync-issue-body.py <issue-number> <spec-path> [--dry-run]")
        if not re.fullmatch(r"[0-9]+", issue):
            die(f"issue number must be numeric (got '{issue}')")
    if not body_file:
        if not spec:
            die("need a <spec-path> or --body-file")
        if not readable(spec):
            die(f"spec not readable: {spec}")
    if not current_file and not render_only and not shutil.which("gh"):
        die("gh not found — install it or run 'gh auth login'")

    current = ""
    if render_only:
        pass  # nothing to preserve; nothing to read
    elif current_file:
        if not readable(current_file):
            die(f"current body not readable: {current_file}")
        current = re.sub(r"\n+\Z", "", read_utf8(current_file))
    else:
        r = subprocess.run(
            ["gh", "issue", "view", issue, "--json", "body", "--jq", ".body"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if r.returncode != 0:
            die(f"could not read issue #{issue}")
        current = re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", "replace"))

    workbreakdown = between(WB_BEGIN, WB_END, current) if WB_BEGIN in current else ""

    # First sync: everything but the breakdown is the report. Later syncs: whatever
    # is already inside the sentinels, byte for byte.
    if ORIG_BEGIN in current:
        # An unclosed region would run to EOF and silently lose the last line; refuse.
        b, e = line_of(ORIG_BEGIN, current), line_of(ORIG_END, current)
        if not e or e <= b:
            refuse(
                f"issue #{issue} body opens '{ORIG_BEGIN}' with no matching '{ORIG_END}' after it — refusing to guess where the original report ends; nothing written"
            )
        preserved = inner(ORIG_BEGIN, ORIG_END, current)
        had_sentinel = True
    else:
        had_sentinel = False
        preserved = trim_blank(cap(sed_range(current, WB_BEGIN, WB_END, False)))
        if STUB_MARK in preserved:
            preserved = trim_blank(strip_stub(preserved))

    if body_file:
        if body_file == "-":
            render = sys.stdin.buffer.read().decode("utf-8", "replace")
        else:
            if not readable(body_file):
                die(f"body file not readable: {body_file}")
            render = read_utf8(body_file)
    else:
        sys.stdout.flush()
        r = subprocess.run(
            [sys.executable, os.path.join(HERE, "render-spec.py"), spec, *omit],
            stdout=subprocess.PIPE,
        )
        if r.returncode != 0:
            die(f"could not render {spec}")
        render = r.stdout.decode("utf-8", "replace")
    if not render:
        die("rendered body is empty — refusing to publish it")

    if render_only:
        out(render)
        return 0

    # The heading sits above the begin sentinel and nothing wraps the report, so
    # the next run reads back exactly what this one wrote.
    composed = render
    if preserved:
        composed += f"\n## Original report (as filed)\n\n{ORIG_BEGIN}\n{preserved}\n{ORIG_END}\n"
    if workbreakdown:
        composed += f"\n{workbreakdown}\n"

    # Refuse rather than repair: losing the report is what this script prevents.
    composed_text = re.sub(r"\n+\Z", "", composed)
    if preserved and inner(ORIG_BEGIN, ORIG_END, composed_text) != preserved:
        refuse("composed body would not carry the original report through verbatim — nothing written")
    if workbreakdown and WB_BEGIN not in composed_text:
        refuse("composed body dropped the work-breakdown block — nothing written")

    if dry:
        out(composed)
        return 0

    with tempfile.TemporaryDirectory(prefix="sync-issue-body-") as tmp:
        new_file = os.path.join(tmp, "new.md")
        with open(new_file, "wb") as f:
            f.write(composed.encode("utf-8", "surrogateescape"))
        sys.stdout.flush()
        if subprocess.run(["gh", "issue", "edit", issue, "--body-file", new_file], stdout=subprocess.DEVNULL).returncode != 0:
            die(f"gh issue edit failed for #{issue}")

    r = subprocess.run(
        ["gh", "issue", "view", issue, "--json", "url", "--jq", ".url"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    url = re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", "replace"))
    if had_sentinel:
        note = "report preserved"
    elif preserved:
        note = "original report preserved below the sentinel"
    else:
        note = "no prior report to preserve"
    print(f"[speckit-git-issue] #{issue} body synced from {spec or body_file} — {note}{f' — {url}' if url else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
