#!/usr/bin/env python3
"""Checks extensions/archive/scripts/py/archive-feature.py on temp repos with a stub gh."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "extensions/archive/scripts/py/archive-feature.py")

failures = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global failures
    if not cond:
        print(f"FAIL: {name}" + (f"\n{detail}" if detail else ""), file=sys.stderr)
        failures += 1


tmps: list[str] = []


def tmp(prefix: str) -> str:
    d = tempfile.mkdtemp(prefix=prefix)
    tmps.append(d)
    return d


def sh(cwd: str, *cmd: str) -> None:
    r = subprocess.run(list(cmd), cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stderr}")


def read(p: str) -> str:
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def write(p: str, text: str) -> None:
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# Stub gh: logs argv; GH_VIEW_FAIL / GH_CLOSE_FAIL force failures.
stub_bin = tmp("archive-gh-")
write(
    os.path.join(stub_bin, "gh"),
    '#!/bin/sh\necho "gh $*" >> "$GH_LOG"\ncase "$2" in view) [ -z "$GH_VIEW_FAIL" ];; '
    'close) [ -z "$GH_CLOSE_FAIL" ] && echo "closed stub";; esac\n',
)
os.chmod(os.path.join(stub_bin, "gh"), 0o755)

today = datetime.now().strftime("%Y-%m-%d")


@dataclass
class Result:
    code: int
    out: str
    err: str
    tree: str
    gh: str


@dataclass
class Scenario:
    name: str
    expect: int
    branch: str | None = None
    files: dict[str, str] = field(default_factory=dict)
    setup: Callable[[str], None] | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    no_gh: bool = False
    verify: Callable[[Result], None] | None = None


def tree(d: str, rel: str = "") -> list[str]:
    acc: list[str] = []
    for n in sorted(os.listdir(os.path.join(d, rel))):
        p = f"{rel}/{n}" if rel else n
        if p in (".git", ".specify/extensions"):
            continue
        if os.path.isdir(os.path.join(d, p)):
            acc.extend([f"{p}/", *tree(d, p)])
        else:
            acc.append(f"== {p}\n{read(os.path.join(d, p))}")
    return acc


def run_one(s: Scenario, script: str) -> Result:
    repo = tmp("archive-repo-")
    sh(repo, "git", "init", "-q", "-b", s.branch or "042-demo")
    for p, c in s.files.items():
        os.makedirs(os.path.dirname(os.path.join(repo, p)), exist_ok=True)
        write(os.path.join(repo, p), c)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    if s.setup:
        s.setup(repo)
    # The script finds its project root by walking up from its own location.
    dest = os.path.join(repo, ".specify/extensions/archive/scripts/py")
    os.makedirs(dest, exist_ok=True)
    shutil.copy(script, os.path.join(dest, os.path.basename(script)))
    log = os.path.join(repo, "..", f"{os.path.basename(repo)}.ghlog")
    tmps.append(log)
    cmd = [sys.executable, os.path.join(dest, "archive-feature.py")]
    env = {"HOME": os.environ.get("HOME", ""), "GH_LOG": log,
           "PATH": f"{'' if s.no_gh else f'{stub_bin}:'}/usr/bin:/bin", **s.env}
    r = subprocess.run([*cmd, *s.args], cwd=repo, env=env, capture_output=True, encoding="utf-8", errors="replace")
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, encoding="utf-8", errors="replace").stdout
    return Result(
        code=r.returncode,
        out=r.stdout,
        err=r.stderr,
        tree="\n".join(tree(repo)) + f"\n-- status\n{status}",
        gh=read(log) if os.path.exists(log) else "",
    )


spec = "# Feature Specification: Demo Thing\n\nbody\n"
done = "- [x] T001 a\n- [x] T002 b\n"
base = {"specs/042-demo/spec.md": spec, "specs/042-demo/tasks.md": done}
with_issue = {**base, ".specify/feature.json": '{"source_issue":7,"feature_directory":"specs/042-demo"}\n'}
header = "# Changelog\n\nIntro.\n\n"


def cl(r: Result) -> str:
    i = r.tree.find("== CHANGELOG.md")
    return r.tree[i:] if i >= 0 else r.tree[-1:]


def v_fresh(r: Result) -> None:
    check("fresh: moved", f"specs/archive/{today}-042-demo/spec.md" in r.tree)
    check("fresh: entry", f"- Demo Thing — archived to `specs/archive/{today}-042-demo/` (closes #7)" in r.tree)
    check("fresh: gh close", "gh issue close 7 -c" in r.gh)
    check("fresh: ok line", r.out.endswith(f"[OK] archived to specs/archive/{today}-042-demo\n"))


scenarios: list[Scenario] = [
    Scenario("fresh changelog, closes issue", 0, files=with_issue, verify=v_fresh),
    Scenario("no feature.json", 0, files=base,
             verify=lambda r: check("nofj: notice", "nothing to close" in r.out and r.gh == "")),
    Scenario("CHANGES.md with older section", 0,
             files={**base, "CHANGES.md": f"{header}## 2000-01-01\n\n### Added\n\n- old\n"},
             verify=lambda r: check("older: inserted", f"inserted new {today} section" in r.out
                                    and "== CHANGELOG.md" not in r.tree)),
    Scenario("today section with Changed", 0,
             files={**base, "CHANGELOG.md": f"{header}## {today}\n\n### Changed\n\n- earlier\n\n## 2000-01-01\n\n- old\n"},
             verify=lambda r: check("changed: appended", "### Changed\n\n- Demo Thing" in cl(r))),
    Scenario("today section without Changed", 0,
             files={**base, "CHANGELOG.md": f"{header}## {today}\n\n### Added\n\n- x\n\n## 2000-01-01\n\n- old\n"}),
    Scenario("today section at EOF, no newline", 0,
             files={**base, "CHANGELOG.md": f"{header}## {today}\n\n### Fixed\n\n- x"}),
    Scenario("changelog without headings", 0, files={**base, "CHANGELOG.md": "just text"}),
    Scenario("unchecked tasks refused", 2,
             files={**base, "specs/042-demo/tasks.md": "- [x] T1\n- [ ] T2 open\n- [ ] T3 open\n"},
             verify=lambda r: check("unchecked: list", "2:- [ ] T2 open\n3:- [ ] T3 open" in r.err)),
    Scenario("unchecked tasks forced", 0, files={**base, "specs/042-demo/tasks.md": "- [ ] T2\n"}, args=["--force"]),
    Scenario("unchecked tasks -f with slug", 0, files={**base, "specs/042-demo/tasks.md": "- [ ] T2\n"},
             branch="main", args=["042-demo", "-f"]),
    Scenario("already archived", 1, files=base, args=["archive/x"]),
    Scenario("missing source", 1, files=base, args=["999-nope"]),
    Scenario("destination exists", 1, files={**base, f"specs/archive/{today}-042-demo/x": "x\n"}),
    Scenario("prefixed branch", 0, branch="feat/042-demo", files=base),
    Scenario("SPECIFY_FEATURE wins", 0, branch="main", files=base, env={"SPECIFY_FEATURE": "042-demo"}),
    Scenario("detached HEAD", 1, files=base, setup=lambda r: sh(r, "git", "checkout", "-q", "--detach")),
    Scenario("spec without title", 0, files={**base, "specs/042-demo/spec.md": "# Other\n"},
             verify=lambda r: check("notitle: slug", "- 042-demo — archived" in r.tree)),
    Scenario("gh view fails", 0, files=with_issue, env={"GH_VIEW_FAIL": "1"},
             verify=lambda r: check("view: skip", "not visible to gh" in r.err)),
    Scenario("gh close fails", 0, files=with_issue, env={"GH_CLOSE_FAIL": "1"},
             verify=lambda r: check("close: warn", "failed to close issue #7" in r.err)),
    Scenario("no gh on PATH", 0, files=with_issue, no_gh=True,
             verify=lambda r: check("nogh: notice", "gh CLI not found" in r.err)),
]

try:
    for s in scenarios:
        t = run_one(s, PY)
        check(f"{s.name}: exit {s.expect}", t.code == s.expect, f"got {t.code}\n{t.err}")
        if s.verify:
            s.verify(t)
finally:
    for p in tmps:
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.exists(p):
            os.remove(p)

if failures:
    print(f"{failures} failure(s)", file=sys.stderr)
    sys.exit(1)
print(f"test-archive-feature: {len(scenarios)} scenarios OK")
