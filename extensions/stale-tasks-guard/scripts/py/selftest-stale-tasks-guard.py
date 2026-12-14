#!/usr/bin/env python3
"""stale-tasks-guard extension: selftest-stale-tasks-guard.py
Self-contained test for stale-tasks-guard.py. No test framework required.

Usage: python3 extensions/stale-tasks-guard/scripts/py/selftest-stale-tasks-guard.py
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stale-tasks-guard.py")
WORK = tempfile.mkdtemp(prefix="selftest-stale-tasks-guard-")
failures = 0


def run(cmd: list[str], cwd: str, env: dict[str, str | None] | None = None) -> tuple[int, str, str]:
    base: dict[str, str | None] = dict(os.environ)
    base.pop("SPECIFY_FEATURE", None)
    base.pop("SPECIFY_FEATURE_DIRECTORY", None)
    # The operator's shell may export TYPESAFE_API_KEY: never reach the real API.
    base["SPECKIT_JEV"] = "off"
    base.update(env or {})
    final = {k: v for k, v in base.items() if v is not None}
    r = subprocess.run(cmd, cwd=cwd, env=final, capture_output=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout, r.stderr


def guard(cwd: str, env: dict[str, str | None] | None = None) -> tuple[int, str, str]:
    return run([sys.executable, GUARD], cwd, env)


GIT_ID = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def git(cwd: str, *args: str) -> None:
    code, _, err = run([*GIT_ID, *args], cwd)
    if code != 0:
        raise RuntimeError(f"git {' '.join(args)}: {err}")


def check(name: str, r: tuple[int, str, str], code: int, out: str | None, err: str | None) -> None:
    global failures
    rc, rout, rerr = r
    problems: list[str] = []
    if rc != code:
        problems.append(f"exit {rc}, want {code}")
    if (not re.search(out, rout)) if out else rout != "":
        problems.append(f"stdout {json.dumps(rout)}")
    if (not re.search(err, rerr)) if err else rerr != "":
        problems.append(f"stderr {json.dumps(rerr)}")
    if not problems:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} — {'; '.join(problems)}")
        failures += 1


def set_time(path: str, epoch: int) -> None:
    os.utime(path, (epoch, epoch))


def write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


STALE = (r"\ASTALE TASKS DETECTED\n   spec\.md was modified (\d+)m after tasks\.md was last generated\.\n"
         r"   Run /speckit-tasks to reconcile, then re-run /speckit-implement\.\n"
         r"   To bypass: /speckit-implement --force\n\Z")


def stale_minutes(out: str) -> str | None:
    m = re.search(STALE, out)
    return m.group(1) if m else None


class FakeJev:
    """Fake TypeSafe server: `reply` is "ok" or "500", `p` the noul answer."""

    def __init__(self) -> None:
        self.reply = "ok"
        self.p = 0.5
        self.hits = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                fake.hits += 1
                if fake.reply == "500":
                    status, body = 500, '{"error":"boom"}'
                else:
                    status = 200
                    body = json.dumps({"model": "jev-fake", "answers": {"q": {"type": "noul", "noul": fake.p}},
                                       "usage": {"input_tokens": 1, "output_tokens": 1}}, separators=(",", ":"))
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = _answer

            def log_message(self, *a: object) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def main() -> int:
    global failures
    try:
        now = int(time.time())

        # 1. Not a git repo, no env: unresolvable, skip with advisory.
        plain = os.path.join(WORK, "plain")
        os.mkdir(plain)
        check("no repo, no env -> skip", guard(plain), 0, None,
              r"\Astale-tasks-guard: could not resolve a feature directory for <unknown branch>; skipping guard\n\Z")

        # 2. SPECIFY_FEATURE naming a missing dir.
        check("SPECIFY_FEATURE missing dir -> skip", guard(plain, {"SPECIFY_FEATURE": "009-x"}), 0, None,
              r"for 009-x; skipping guard\n\Z")

        # 3. SPECIFY_FEATURE_DIRECTORY with missing files: silent 0.
        fd = os.path.join(plain, "feat")
        os.mkdir(fd)
        check("env dir, files missing -> 0 silent", guard(plain, {"SPECIFY_FEATURE_DIRECTORY": "feat"}), 0, None, None)

        # 4. spec newer than tasks (no git): stale, delta in minutes.
        write(os.path.join(fd, "spec.md"), "s\n")
        write(os.path.join(fd, "tasks.md"), "t\n")
        set_time(os.path.join(fd, "tasks.md"), now - 3600)
        set_time(os.path.join(fd, "spec.md"), now - 600)
        r4 = guard(plain, {"SPECIFY_FEATURE_DIRECTORY": fd})
        check("spec newer (mtime) -> stale", r4, 1, STALE, None)
        if stale_minutes(r4[1]) != "50":
            print(f"FAIL: delta minutes — {r4[1]}")
            failures += 1

        # 5. spec older: not stale.
        set_time(os.path.join(fd, "spec.md"), now - 7200)
        check("spec older (mtime) -> 0", guard(plain, {"SPECIFY_FEATURE_DIRECTORY": "feat"}), 0, None, None)

        # 6. Git repo, branch with a slash resolves specs/<last segment>; commit time wins over mtime.
        repo = os.path.join(WORK, "repo")
        os.mkdir(repo)
        git(repo, "init", "-q", "-b", "feat/001-thing")
        sd = os.path.join(repo, "specs", "001-thing")
        os.makedirs(sd)
        write(os.path.join(sd, "spec.md"), "s\n")
        write(os.path.join(sd, "tasks.md"), "t\n")
        git(repo, "add", "specs/001-thing/spec.md")
        run([*GIT_ID, "commit", "-qm", "spec"], repo,
            {"GIT_COMMITTER_DATE": f"@{now - 7200} +0000", "GIT_AUTHOR_DATE": f"@{now - 7200} +0000"})
        git(repo, "add", "specs/001-thing/tasks.md")
        run([*GIT_ID, "commit", "-qm", "tasks"], repo,
            {"GIT_COMMITTER_DATE": f"@{now - 3600} +0000", "GIT_AUTHOR_DATE": f"@{now - 3600} +0000"})
        # Checkout-like mtimes that would say "stale" if raw mtime were used.
        set_time(os.path.join(sd, "tasks.md"), now - 100)
        set_time(os.path.join(sd, "spec.md"), now - 10)
        check("clean files use commit time -> 0", guard(repo), 0, None, None)

        # 7. Dirty spec.md uses its mtime -> stale vs tasks commit time.
        write(os.path.join(sd, "spec.md"), "s2\n")
        set_time(os.path.join(sd, "spec.md"), now - 60)
        r7 = guard(repo)
        check("dirty spec newer than tasks commit -> stale", r7, 1, STALE, None)
        if stale_minutes(r7[1]) != "59":
            print(f"FAIL: dirty delta minutes — {r7[1]}")
            failures += 1

        # 8. SPECIFY_FEATURE overrides the branch.
        check("SPECIFY_FEATURE overrides branch", guard(repo, {"SPECIFY_FEATURE": "nope"}), 0, None,
              r"for nope; skipping guard\n\Z")

        # 8a. SPECIFY_FEATURE joins like Node's path.join: an absolute value stays
        # under specs/ (so an existing absolute dir is NOT used), and `..` is normalised.
        check("absolute SPECIFY_FEATURE stays under specs/", guard(repo, {"SPECIFY_FEATURE": sd}), 0, None,
              rf"for {re.escape(sd)}; skipping guard\n\Z")
        check("SPECIFY_FEATURE with .. is normalised", guard(repo, {"SPECIFY_FEATURE": "nope/../001-thing"}),
              1, STALE, None)

        # 8b. A spec.md diff with a non-UTF-8 byte still halts (no decode crash).
        with open(os.path.join(sd, "spec.md"), "ab") as fh:
            fh.write(b"caf\xe9\n")
        set_time(os.path.join(sd, "spec.md"), now - 60)
        check("non-UTF-8 spec diff -> stale, no crash", guard(repo), 1, STALE, None)

        # 9. Jev assist against a fake Jev, served from a thread. Repo state from
        # 6/7: tasks.md committed and clean, spec.md dirty and newer, so a
        # non-empty diff exists.
        fake = FakeJev()

        def jev_guard() -> tuple[int, str, str]:
            env = dict(os.environ)
            env.update({"SPECKIT_JEV": "", "SPECKIT_JEV_AUTOMATE": "",
                        "TYPESAFE_BASE_URL": fake.origin, "TYPESAFE_API_KEY": "test-key"})
            env.pop("SPECIFY_FEATURE", None)
            env.pop("SPECIFY_FEATURE_DIRECTORY", None)
            r = subprocess.run([sys.executable, GUARD], cwd=repo, env=env, capture_output=True, encoding="utf-8", errors="replace")
            return r.returncode, r.stdout, r.stderr

        stale_jev = (r"\ASTALE TASKS DETECTED\n[\s\S]*To bypass: /speckit-implement --force\n"
                     r"   jev spec-change p\(requirement\)=[\d.]+ → .+\n\Z")
        stale_only = r"\ASTALE TASKS DETECTED\n[\s\S]*To bypass: /speckit-implement --force\n\Z"
        try:
            fake.p = 0.05
            check("jev: wording (p=0.05) -> proceed", jev_guard(), 0, None,
                  r"\Astale-tasks-guard: spec\.md changed after tasks\.md, but only in wording — proceeding "
                  r"\(jev spec-change p\(requirement\)=0\.05 → wording\)\n\Z")
            fake.p = 0.95
            check("jev: requirement (p=0.95) -> halt, record appended", jev_guard(), 1, stale_jev, None)
            fake.p = 0.5
            check("jev: undecided (p=0.5) -> halt, record appended", jev_guard(), 1, stale_jev, None)
            fake.reply = "500"
            check("jev: HTTP 500 -> halt as today", jev_guard(), 1, stale_only, None)
            # Dirty tasks.md: no trustworthy baseline, so Jev is never asked.
            fake.reply = "ok"
            fake.p = 0.05
            write(os.path.join(sd, "tasks.md"), "t2\n")
            set_time(os.path.join(sd, "tasks.md"), now - 120)
            before = fake.hits
            check("jev: dirty tasks.md -> skip Jev, halt", jev_guard(), 1, stale_only, None)
            if fake.hits != before:
                print("FAIL: dirty tasks.md must not call Jev")
                failures += 1
        finally:
            fake.stop()
    finally:
        shutil.rmtree(WORK, ignore_errors=True)

    if failures > 0:
        print(f"{failures} failure(s)")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
