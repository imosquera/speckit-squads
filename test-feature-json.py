#!/usr/bin/env python3
"""Self-check for the feature.json sidecar contract (issue #78): core Spec Kit
overwrites .specify/feature.json and drops source_issue; the sidecar restores it.
Run: ./test-feature-json.py
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.dont_write_bytecode = True  # importing git_common must not leave __pycache__ beside it
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensions", "git", "scripts", "py"))
import git_common as gc  # noqa: E402

TMP = tempfile.mkdtemp(prefix="feature-json-")
JSON = f"{TMP}/.specify/feature.json"


def read() -> str:
    try:
        with open(JSON, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return ""


def write(text: str) -> None:
    with open(JSON, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def quiet(f):
    with contextlib.redirect_stderr(io.StringIO()):
        return f()


def check(cond: bool, msg: str) -> None:
    if cond:
        return
    print(f"FAIL: {msg} (feature.json: {read()})", file=sys.stderr)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


try:
    subprocess.run(["git", "-C", TMP, "init", "-q"], capture_output=True)
    subprocess.run(["git", "-C", TMP, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init"], capture_output=True)
    sidecar = gc.source_issue_sidecar(TMP)

    # 1. Writing the link merges (issue #70) and mirrors to the sidecar.
    os.makedirs(f"{TMP}/.specify", exist_ok=True)
    write('{"feature_directory":"specs/078-x"}\n')
    quiet(lambda: gc.write_feature_json(TMP, "78"))
    check('"feature_directory":"specs/078-x"' in read(), "merge dropped feature_directory")
    check(gc.feature_source_issue(TMP) == "78", "merge dropped source_issue")
    check(os.path.exists(sidecar) and os.path.getsize(sidecar) > 0, "sidecar not written")

    # 2. A foreign writer clobbering the file is recovered from the sidecar.
    write('{"feature_directory":"specs/078-x"}\n')
    check(quiet(lambda: gc.feature_source_issue(TMP)) == "78", "no recovery after clobber")
    check('"source_issue"' in read(), "recovery did not heal the file")
    check('"feature_directory"' in read(), "recovery dropped feature_directory")

    # 3. Re-linking updates in place instead of appending a second key.
    quiet(lambda: gc.write_feature_json(TMP, "99"))
    check(len(read().split('"source_issue"')) == 2, "duplicate source_issue key")
    check(gc.feature_source_issue(TMP) == "99", "re-link did not update")

    # 4. Never linked, never clobbered -> silence, not a phantom issue.
    for p in (JSON, sidecar):
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)
    check(quiet(lambda: gc.feature_source_issue(TMP)) == "", "phantom source_issue")

    print("OK: feature.json sidecar recovery")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
