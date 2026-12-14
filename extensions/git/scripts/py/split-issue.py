#!/usr/bin/env python3
# git extension: split-issue.py
# Split a full-stack tracking issue into frontend (mock-first), backend, and
# wire-up child issues, and keep the parent's work-breakdown block pointing at
# them. The wire-up child carries `Blocked by:` (read by preflight-issues.py);
# autopilot's layer ordering comes from the labels, not creation order (#56).
#
# Usage:
#   split-issue.py <parent-issue> --title "<feature title>" \
#       --frontend-body FILE --backend-body FILE [--integration-body FILE] \
#       [--priority p0|p1|p2|p3] [--kind bug|feature] [--dry-run]
#   split-issue.py <parent-issue> --show     print "<layer> <number>" per child, if split
#
# Idempotent: the parent's sentinel block is the registry of children; a re-run
# edits them instead of opening a second set. Child titles are never edited.
# Exit codes: 0 ok (including "already split, updated in place"), 1 usage/gh error.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

# UTF-8 out whatever the locale, as bun writes.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BEGIN = "<!-- speckit:work-breakdown -->"
END = "<!-- /speckit:work-breakdown -->"
LABEL_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "label-issue.py")

USAGE = """usage: split-issue.py <parent-issue> --title "<feature title>"
           --frontend-body FILE --backend-body FILE [--integration-body FILE]
           [--priority p0|p1|p2|p3] [--kind bug|feature] [--dry-run]
       split-issue.py <parent-issue> --show"""

# The bash original's [[:space:]] for these line tests (JS used the literal set).
_SP = " \t\n\v\f\r"


def die(msg: str):
    print(f"[speckit-git-issue] error: {msg}", file=sys.stderr)
    sys.exit(1)


def warn(msg: str) -> None:
    print(f"[speckit-git-issue] warning: {msg}", file=sys.stderr)


def out(text: str) -> None:
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8", "surrogateescape"))
    sys.stdout.flush()


def read_utf8(path: str) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace")


def sed_range(lines: list[str], keep: bool) -> list[str]:
    """sed '\\|BEGIN|,\\|END|p' (keep=True) or '...d' (keep=False): the end marker is
    looked for from the line after the begin, and an unclosed range runs to EOF."""
    res: list[str] = []
    inside = False
    for line in lines:
        hit = inside or (BEGIN in line)
        if hit == keep:
            res.append(line)
        inside = (END not in line) if inside else hit
    return res


_BULLET = re.compile(r"^- \[[ xX]\]")
_CONT = re.compile(f"^[{_SP}]+[^{_SP}]")
_CONT_BULLET = re.compile(f"^[{_SP}]*-[{_SP}]\\[")
_LEAD_WS = re.compile(f"^[{_SP}]+")


def child_of(parent_body: str, layer: str) -> str:
    """The parent body is the registry. Prose wraps, so fold indented continuation
    lines onto their bullet first, then take the LAST #N on the matching bullet
    (where the generator writes the child; an earlier "supersedes #12" must lose)."""
    bullets: list[str] = []
    b = ""
    for line in sed_range(parent_body.split("\n"), True):
        if _BULLET.search(line):
            if b:
                bullets.append(b)
            b = line
        elif b and _CONT.search(line) and not _CONT_BULLET.search(line):
            b += _LEAD_WS.sub(" ", line, count=1)
        else:
            if b:
                bullets.append(b)
            b = ""
    if b:
        bullets.append(b)
    # JS \b and /i are ASCII-only.
    rx = re.compile(f"^- \\[[ x]\\] {layer}\\b", re.IGNORECASE | re.ASCII)
    nums = [n for line in bullets if rx.search(line) for n in re.findall(r"#[0-9]+", line)]
    return nums[-1][1:] if nums else ""


def main() -> int:
    parent = title = fe_body = be_body = int_body = priority = kind = ""
    show = dry = False
    argv = sys.argv[1:]

    def value(i: int, flag: str, what: str = "a value") -> str:
        v = argv[i + 1] if i + 1 < len(argv) else ""
        if not v:
            die(f"{flag} needs {what}")
        return v

    flags = {
        "--title": ("title", "a value"),
        "--frontend-body": ("fe", "a path"),
        "--backend-body": ("be", "a path"),
        "--integration-body": ("int", "a path"),
        "--priority": ("priority", "a value"),
        "--kind": ("kind", "a value"),
    }
    vals = {"title": "", "fe": "", "be": "", "int": "", "priority": "", "kind": ""}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            key, what = flags[a]
            vals[key] = value(i, a, what)
            i += 1
        elif a == "--show":
            show = True
        elif a == "--dry-run":
            dry = True
        elif a in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            if a.startswith("-"):
                die(f"unknown flag: {a}")
            if parent:
                die(f"unexpected argument: {a}")
            parent = re.sub(r"^#", "", a, count=1)
        i += 1
    title, fe_body, be_body, int_body = vals["title"], vals["fe"], vals["be"], vals["int"]
    priority, kind = vals["priority"], vals["kind"]

    if not parent:
        die("usage: split-issue.py <parent-issue> --title T --frontend-body F --backend-body F")
    if not re.fullmatch(r"[0-9]+", parent):
        die(f"parent issue number must be numeric (got '{parent}')")
    if not shutil.which("gh"):
        die("gh not found — install it or run 'gh auth login'")

    view = subprocess.run(
        ["gh", "issue", "view", parent, "--json", "body", "--jq", ".body"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    if view.returncode != 0:
        die(f"could not read issue #{parent}")
    parent_body = re.sub(r"\n+\Z", "", view.stdout.decode("utf-8", "replace"))

    fe, be, intg = child_of(parent_body, "frontend"), child_of(parent_body, "backend"), child_of(parent_body, "integration")

    if show:
        if fe:
            print(f"frontend {fe}")
        if be:
            print(f"backend {be}")
        if intg:
            print(f"integration {intg}")
        return 0

    def readable(p: str) -> bool:
        return os.access(p, os.R_OK)

    if not title:
        die("--title is required")
    if not fe_body or not readable(fe_body):
        die("--frontend-body must name a readable file")
    if not be_body or not readable(be_body):
        die("--backend-body must name a readable file")
    if int_body and not readable(int_body):
        die("--integration-body names an unreadable file")

    # Shared triage flags every child inherits from the parent.
    triage = [*(["--priority", priority] if priority else []), *(["--kind", kind] if kind else [])]

    def label(issue: str, *args: str) -> None:
        # Labels are advisory; never fail the split.
        if dry:
            return
        if not os.path.exists(LABEL_SCRIPT):
            warn(f"label-issue.py not found at {LABEL_SCRIPT}")
            return
        sys.stdout.flush()
        if subprocess.run([sys.executable, LABEL_SCRIPT, issue, *args]).returncode != 0:
            warn(f"labelling #{issue} failed — continuing")

    tmp = tempfile.mkdtemp(prefix="split-issue-")
    atexit.register(shutil.rmtree, tmp, True)

    def upsert(num: str, ctitle: str, name: str, body: str) -> str:
        file = os.path.join(tmp, f"{name}.md")
        with open(file, "wb") as f:
            f.write(body.encode("utf-8", "surrogateescape"))
        if num:
            if dry:
                return num
            sys.stdout.flush()
            r = subprocess.run(["gh", "issue", "edit", num, "--body-file", file], stdout=subprocess.DEVNULL)
            if r.returncode != 0:
                die(f"gh issue edit failed for child #{num}")
            return num
        if dry:
            return "NEW"
        sys.stdout.flush()
        r = subprocess.run(["gh", "issue", "create", "--title", ctitle, "--body-file", file], stdout=subprocess.PIPE)
        if r.returncode != 0:
            die(f"gh issue create failed for '{ctitle}'")
        url = re.sub(r"\n+\Z", "", r.stdout.decode("utf-8", "replace"))
        if not url:
            die(f"gh issue create returned no URL for '{ctitle}'")
        n = url[url.rfind("/") + 1 :]
        if not re.fullmatch(r"[0-9]+", n):
            die(f"could not parse an issue number out of '{url}'")
        return n

    parent_ref = f"Parent: #{parent}\n\n"

    fe = upsert(fe, f"frontend(mock): {title}", "fe", parent_ref + read_utf8(fe_body))
    label(fe, "--layer", "frontend", "--mock-first", *triage)

    be = upsert(be, f"backend: {title}", "be", parent_ref + read_utf8(be_body))
    label(be, "--layer", "backend", *triage)

    # Written last because it names its siblings. `Blocked by:` is the exact string
    # preflight-issues.py reads.
    int_text = (
        read_utf8(int_body)
        if int_body
        else f"""Wire the frontend built in #{fe} to the backend built in #{be}.

## Functional Requirements

- Replace the static fixtures added by #{fe} with real calls to the API from #{be}.
- Delete the fixture modules and any mock-only branches; no fixture may remain
  reachable from production code paths.
- Reconcile the contract: where the shipped API differs from the shape the mock
  assumed, change one side deliberately and say which in the PR.
- Cover the real states the mock could not: loading, empty, error, and slow
  responses.
"""
    )
    intg = upsert(intg, f"wire-up: {title}", "int", f"{parent_ref}Blocked by: #{fe}, #{be}\n\n{int_text}")
    label(intg, "--layer", "integration", *triage)

    # Replace any previous block so a re-run never stacks two. `epic` parks the
    # parent in autopilot's BLOCK set.
    kept = "".join(f"{line}\n" for line in sed_range(parent_body.split("\n"), False))
    new_parent = f"""{kept}{BEGIN}
## Work breakdown

- [ ] frontend — mock first, fixtures only: #{fe}
- [ ] backend — no UI: #{be}
- [ ] integration — wire-up, blocked by the two above: #{intg}

This issue is the parent and is not worked directly.
{END}
"""

    if dry:
        print(f"[speckit-git-issue] dry run — parent #{parent} body would become:")
        out(new_parent)
        return 0

    parent_file = os.path.join(tmp, "parent.md")
    with open(parent_file, "wb") as f:
        f.write(new_parent.encode("utf-8", "surrogateescape"))
    sys.stdout.flush()
    if subprocess.run(["gh", "issue", "edit", parent, "--body-file", parent_file], stdout=subprocess.DEVNULL).returncode != 0:
        die(f"gh issue edit failed for parent #{parent}")
    label(parent, "--epic")

    print(f"[speckit-git-issue] #{parent} split: frontend #{fe} (mock-first), backend #{be}, wire-up #{intg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
