#!/usr/bin/env python3
"""Archive extension: archive-feature.py

Move specs/{slug}/ to specs/archive/YYYY-MM-DD-{slug}/, update the changelog,
and close the source GitHub issue (if recorded).

Usage: archive-feature.py [--force|-f] [feature_slug]
Exit 2 means "unchecked tasks" — the command layer prompts on it.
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
from datetime import datetime
from typing import NoReturn


# JavaScript's `\s` (no \x1c-\x1f or \x85, which Python's takes; U+FEFF, which
# it does not), so the two regexes below match what the TS matched.
JS_S = "[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"


def read_text(p: str) -> str:
    with open(p, encoding="utf-8", errors="replace", newline="") as fh:
        return fh.read()


def write_text(p: str, text: str) -> None:
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def find_project_root(d: str) -> str | None:
    while d != "/":
        if os.path.isdir(f"{d}/.specify") or os.path.isdir(f"{d}/.git"):
            return d
        d = os.path.dirname(d)
    return None


def die(msg: str, code: int = 1) -> NoReturn:
    sys.stdout.flush()
    print(msg, file=sys.stderr)
    sys.exit(code)


def run(cmd: list[str], quiet: bool = False) -> int:
    sys.stdout.flush()
    sys.stderr.flush()
    io = subprocess.DEVNULL if quiet else None
    return subprocess.run(cmd, stdout=io, stderr=io).returncode


def must(cmd: list[str]) -> None:
    """`set -e` parity: a failing git step exits with git's own code."""
    c = run(cmd)
    if c != 0:
        sys.exit(c)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    force = False
    args: list[str] = []
    # Arguments as bun sees them: UTF-8 with U+FFFD for undecodable bytes.
    for a in (os.fsencode(x).decode("utf-8", errors="replace") for x in sys.argv[1:]):
        if a in ("--force", "-f"):
            force = True
        else:
            args.append(a)

    repo_root = find_project_root(os.path.dirname(os.path.abspath(__file__))) or os.getcwd()
    os.chdir(repo_root)

    if not shutil.which("git"):
        die("[archive] git not found")
    if run(["git", "rev-parse", "--is-inside-work-tree"], True) != 0:
        die("[archive] not a git repo")

    # Slug comes from the branch, never from feature.json (issue #33); only
    # source_issue is read from that file. Inlined so archive does not depend on
    # the git extension.
    slug = args[0] if args else ""
    if not slug:
        if os.environ.get("SPECIFY_FEATURE"):
            slug = os.environ["SPECIFY_FEATURE"]
        else:
            r = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               encoding="utf-8", errors="replace")
            slug = r.stdout.rstrip("\n").rpartition("/")[2]

    source_issue = ""
    feature_json = f"{repo_root}/.specify/feature.json"
    if os.path.exists(feature_json):
        for line in read_text(feature_json).split("\n"):
            # JS `.` stops at \r, U+2028 and U+2029 as well as \n.
            m = re.search(f'[^\n\r\u2028\u2029]*"source_issue"{JS_S}*:{JS_S}*([0-9]+)', line)
            if m:
                source_issue = m.group(1) or ""
                break

    if not slug or slug == "HEAD":
        die("[archive] feature slug not provided and could not be derived from the current branch")

    src = f"specs/{slug}"
    if slug.startswith("archive/"):
        die(f"[archive] {src} is already under specs/archive/")
    if not os.path.isdir(src):
        die(f"[archive] source {src} does not exist")

    tasks_file = f"{src}/tasks.md"
    if os.path.exists(tasks_file):
        open_tasks = [(i + 1, l) for i, l in enumerate(read_text(tasks_file).split("\n")) if l.startswith("- [ ]")]
        if open_tasks:
            if force:
                print(f"[archive] --force: archiving despite {len(open_tasks)} unchecked tasks in {tasks_file}",
                      file=sys.stderr)
            else:
                print(f"[archive] refusing to archive: {tasks_file} has unchecked tasks (use --force to override):",
                      file=sys.stderr)
                for n, l in open_tasks:
                    print(f"{n}:{l}", file=sys.stderr)
                return 2

    date = datetime.now().strftime("%Y-%m-%d")
    dest = f"specs/archive/{date}-{slug}"
    if os.path.exists(dest):
        die(f"[archive] destination {dest} already exists")

    title = slug
    if os.path.exists(f"{src}/spec.md"):
        title_re = re.compile(f"^#{JS_S}*Feature Specification:{JS_S}*")
        h1 = next((l for l in read_text(f"{src}/spec.md").split("\n") if title_re.search(l)), None)
        t = title_re.sub("", h1, count=1) if h1 is not None else None
        if t:
            title = t

    # Prefer CHANGELOG.md; fall back to CHANGES.md when that is what the repo uses.
    if os.path.exists(f"{repo_root}/CHANGELOG.md"):
        changes = f"{repo_root}/CHANGELOG.md"
    elif os.path.exists(f"{repo_root}/CHANGES.md"):
        changes = f"{repo_root}/CHANGES.md"
    else:
        changes = f"{repo_root}/CHANGELOG.md"
    date_h = f"## {date}"
    section = "### Changed"
    entry = f"- {title} — archived to `{dest}/`"
    if source_issue:
        entry += f" (closes #{source_issue})"

    if not os.path.exists(changes):
        write_text(
            changes,
            "# Changelog\n\nAll notable changes to this project will be documented in this file.\n\n"
            "The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).\n\n"
            f"{date_h}\n\n{section}\n\n{entry}\n",
        )
        print(f"[archive] created {os.path.basename(changes)}")
    else:
        text = read_text(changes)
        # awk record semantics: a trailing newline ends the last record, not a new one.
        lines = [] if text == "" else (text[:-1] if text.endswith("\n") else text).split("\n")
        out: list[str] = []
        if date_h in lines:
            # Line-for-line port of the bash awk, quirks included.
            in_date = False
            inserted = False
            for l in lines:
                if l == date_h:
                    in_date = True
                    out.append(l)
                    continue
                if in_date and l.startswith("## "):
                    if not inserted:
                        out.extend([section, "", entry, ""])
                        inserted = True
                    in_date = False
                if in_date and l == section:
                    out.extend([l, "", entry])
                    inserted = True
                    in_date = False
                    continue
                out.append(l)
            if in_date and not inserted:
                out.extend(["", section, "", entry])
            write_text(changes, "".join(f"{l}\n" for l in out))
            print(f"[archive] appended entry under {date} > Changed")
        else:
            inserted = False
            for l in lines:
                if not inserted and l.startswith("## "):
                    out.extend([date_h, "", section, "", entry, ""])
                    inserted = True
                out.append(l)
            if not inserted:
                out.extend(["", date_h, "", section, "", entry])
            write_text(changes, "".join(f"{l}\n" for l in out))
            print(f"[archive] inserted new {date} section")

    must(["git", "add", changes])
    os.makedirs("specs/archive", exist_ok=True)
    must(["git", "mv", src, dest])
    print(f"[archive] git mv {src} -> {dest}")

    if source_issue:
        if shutil.which("gh"):
            if run(["gh", "issue", "view", source_issue], True) == 0:
                if run(["gh", "issue", "close", source_issue, "-c",
                        f"Archived in `{dest}/`. See CHANGES.md ({date})."]) != 0:
                    print(f"[archive] warning: failed to close issue #{source_issue}", file=sys.stderr)
                print(f"[archive] closed issue #{source_issue}")
            else:
                print(f"[archive] issue #{source_issue} not visible to gh; skipping close", file=sys.stderr)
        else:
            print(f"[archive] gh CLI not found; skipping issue close (#{source_issue})", file=sys.stderr)
    else:
        print("[archive] no source_issue in .specify/feature.json; nothing to close")

    print(f"[OK] archived to {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
