#!/usr/bin/env python3
"""launchd entry point: run ONE unattended autopilot pass in <project-dir>.
Invoked by the agent autopilot-schedule.py installs; everything printed goes
to the per-repo log the plist points at.
  * Single-flight lock per project on this machine; `autopilot:claimed` (set by
    the skill body, not here) serializes across machines.
  * Keeps the RAW stream-json beside the decoded log (<slug>.raw.jsonl) so a
    pass can be re-decoded later without re-running it.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import atexit
import hashlib
import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
from datetime import datetime

# bun writes UTF-8 whatever the locale; never crash on an unencodable character.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, HERE)
from autopilot_schedule import LOGIN_COMMENT_DAYS, claude_login_warning, oauth_token, slug_for  # noqa: E402

# claim-issue.py is a CLI with a kebab-case name, so it is loaded by path.
_claim_spec = importlib.util.spec_from_file_location("claim_issue", os.path.join(HERE, "claim-issue.py"))
_claim = importlib.util.module_from_spec(_claim_spec)
_claim_spec.loader.exec_module(_claim)
CLAIM_FILE_ENV, claim_to_release = _claim.CLAIM_FILE_ENV, _claim.claim_to_release

DECODER = os.path.join(HERE, "stream-decode.py")
PREFLIGHT = os.path.join(HERE, "preflight-issues.py")
FETCH = os.path.join(HERE, "fetch-open-issues.py")
PARK = os.path.join(HERE, "park-issue.py")
PY = sys.executable
RAW_MAX_BYTES = 64 * 1024 * 1024
TMP = os.environ.get("TMPDIR") or "/tmp"
QUIET = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def ts():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def write_all(fd, data):
    while data:
        n = os.write(fd, data)
        data = data[n:]


def log(msg):
    # Unbuffered, so our lines interleave correctly with the children's in the shared log.
    write_all(1, f"{ts()} {msg}\n".encode("utf-8", "surrogateescape"))


def sha1(s):
    return hashlib.sha1(s.encode("utf-8", "surrogateescape")).hexdigest()


def spawn(argv, **kw):
    """subprocess.run that reports a missing executable as a failed command."""
    try:
        return subprocess.run(argv, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, -1, "", "")
    except OSError:
        return subprocess.CompletedProcess(argv, 127, "", "")


def raw_log_for(project):
    root = ""
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=project, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            root = re.sub(r"\n+\Z", "", r.stdout)
    except OSError:
        pass  # unreadable dir
    return f"{os.path.expanduser('~')}/Library/Logs/speckit-autopilot/{slug_for(root or project)}.raw.jsonl"


def status_of(code):
    """claude's exit status, with a signal death as 128+N, as the shell reports it."""
    return 128 - code if code < 0 else code


def main():
    project = sys.argv[1] if len(sys.argv) > 1 else ""
    if not project:
        sys.stderr.write("usage: autopilot-run.py <project-dir>\n")
        sys.exit(1)
    try:
        os.chdir(project)
    except OSError:
        log(f"FATAL cannot cd into {project}")
        sys.exit(1)

    lock = f"{TMP}/speckit-autopilot-{sha1(project)[:8]}.lock"
    try:
        os.mkdir(lock)
    except OSError:
        log(f"previous pass still active ({lock}) — skipping this tick")
        sys.exit(0)

    picked = {"issue": ""}
    # claim-issue.py writes the issue number here only when THIS run claimed it.
    claim_file = f"{lock}.claim"

    def rm_claim_file():
        try:
            os.remove(claim_file)
        except FileNotFoundError:
            pass  # rmSync force: a missing file is fine

    rm_claim_file()

    # Runs on every exit. Removing `autopilot:claimed` is a safety net for a session
    # that died before its own cleanup, and only for a claim the session recorded as
    # its own: a run that yielded must not strip the winner's label (issue #147).
    # `autopilot:blocked` is never touched here.
    # A second signal must not cut it short (bun's spawnSync defers it): a killed
    # `gh` leaves the claim, and a skipped rmdir wedges every later tick on the lock.
    def cleanup():
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, lambda *_: None)  # not SIG_IGN: gh would inherit that
        try:
            recorded = None
            try:
                with open(claim_file, encoding="utf-8", errors="replace") as f:
                    recorded = f.read()
            except OSError:
                pass  # never claimed
            claimed = claim_to_release(recorded)
            if claimed:
                spawn(["gh", "issue", "edit", claimed, "--remove-label", "autopilot:claimed"],
                      stderr=subprocess.DEVNULL)
        finally:
            try:
                rm_claim_file()
            except OSError:
                pass  # already gone
            try:
                os.rmdir(lock)
            except OSError:
                pass  # already gone

    atexit.register(cleanup)

    def on_signal(signum, _frame):
        sys.exit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, on_signal)

    if not shutil.which("claude"):
        log(f"FATAL 'claude' CLI not on PATH ({os.environ.get('PATH', '')}) — cannot run autopilot")
        sys.exit(127)

    # A `claude setup-token` token never sits in the plist (install rewrites it):
    # load it from the token file into the env the claude children get. Never logged.
    oauth = oauth_token(os.environ)
    if oauth["warning"]:
        log(f"WARNING {oauth['warning']}")
    if oauth["token"]:
        os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = oauth["token"]

    # --- Backlog preflight: log what we're about to work on, or skip the tick. ---
    # This wrapper only picks; the skill body is the sole claimer, and it binds to
    # the issue passed here so the two never disagree.
    issues_tmp = f"{TMP}/speckit-autopilot-issues-{os.getpid()}.json"

    def rm_issues():
        try:
            os.remove(issues_tmp)
        except OSError:
            pass

    fetched = (bool(shutil.which("gh"))
               and spawn([PY, FETCH, issues_tmp], **QUIET).returncode == 0
               and os.path.exists(issues_tmp) and os.stat(issues_tmp).st_size > 0)
    if fetched:
        # --cross-repo: a fix shipped in ANOTHER repo is invisible to every other check (issue #34).
        r = spawn([PY, PREFLIGHT, issues_tmp, "--cross-repo"], stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        preflight = re.sub(r"\n+\Z", "", r.stdout) if r.returncode == 0 else ""
        rm_issues()

        if not preflight:
            log("preflight: could not evaluate issues — proceeding anyway")
        else:
            # Verdict is the FIRST line; `DELIVERED: <n> <pr>` park requests follow.
            lines = preflight.split("\n")
            verdict = lines[0]
            # Park deliveries before acting on the verdict: SKIP exits without launching
            # the skill, so otherwise they would be rediscovered every tick.
            for line in lines:
                if not line.startswith("DELIVERED: "):
                    continue
                parts = line.split()
                num = parts[1] if len(parts) > 1 else ""
                pr = " ".join(parts[2:])
                log(f"preflight: #{num} already delivered by {pr} — parking")
                parked = spawn([PY, PARK, num,
                                f"delivered by {pr} — close this issue, or clear the autopilot:blocked label if that PR does not resolve it",
                                "--title", "✅ **Already delivered**"], **QUIET).returncode == 0
                if not parked:
                    log(f"preflight: WARNING could not park #{num}; it will be re-checked next tick")
            if verdict.startswith("SKIP:"):
                log(f"preflight: {verdict}")
                sys.exit(0)
            m = re.search(r"#([0-9]+)", verdict)
            picked["issue"] = m.group(1) if m else ""
            log(f"preflight: {verdict}")
    else:
        rm_issues()
        log("preflight: gh unavailable or no issues fetched — proceeding anyway")

    # Tells preflight-issues.py nobody is reading: a STALE branch/worktree stays a
    # hard SKIP instead of a resume-or-clean offer (issue #60). The claude children
    # inherit it through os.environ.
    os.environ["SPECKIT_AUTOPILOT_UNATTENDED"] = "1"
    os.environ[CLAIM_FILE_ENV] = claim_file
    picked_issue = picked["issue"]

    log(f"=== autopilot pass start :: {project} ===")
    # A lapsed OAuth login fails every tick silently (issue #142): say so in the
    # log header, and on the picked issue once it is close. The marker names the
    # expiry, so a re-picked issue gets one comment per login cycle, not per tick.
    login = claude_login_warning(dict(os.environ))
    if login:
        log(f"WARNING {login['warning']}")
        if picked_issue and login["days"] < LOGIN_COMMENT_DAYS:
            marker = f"<!-- autopilot:login-expiry {login['expires_at']} -->"
            seen = spawn(["gh", "issue", "view", picked_issue, "--json", "comments", "-q", ".comments[].body"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                         timeout=30)
            if seen.returncode == 0 and marker not in seen.stdout:
                if login["expires_at"] == "logged-out":
                    headline = "Autopilot is not logged in"
                elif login["days"] <= 0:
                    headline = "Autopilot login expired"
                else:
                    headline = "Autopilot login expiring"
                body = f"⚠️ **{headline}** — {login['warning']}\n\n{marker}"
                if spawn(["gh", "issue", "comment", picked_issue, "--body", body], timeout=30, **QUIET).returncode != 0:
                    log(f"WARNING could not comment the login warning on #{picked_issue}")
    prompt = f"/speckit-autopilot-run {picked_issue}" if picked_issue else "/speckit-autopilot-run"

    if os.path.exists(DECODER):
        raw = os.environ.get("AUTOPILOT_RAW_LOG")
        if raw is None:
            raw = raw_log_for(project)
        fd = None
        if raw:
            try:
                os.makedirs(os.path.dirname(raw), exist_ok=True)
                # Cheap rotation so an unattended repo can't fill the disk.
                if os.path.exists(raw) and os.stat(raw).st_size > RAW_MAX_BYTES:
                    try:
                        os.rename(raw, f"{raw}.1")
                    except OSError:
                        pass  # keep appending
                fd = os.open(raw, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
                log(f"raw stream -> {raw}")
            except OSError:
                log(f"WARNING cannot write raw stream to {raw} — decoding only")
                raw = ""
        # `exec … 2>&1` folds stderr into the stream exactly as the bash pipe did;
        # the decoder passes non-JSON lines through.
        claude = subprocess.Popen(["/bin/sh", "-c", 'exec "$@" 2>&1', "sh",
                                   "claude", "-p", prompt, "--dangerously-skip-permissions", "--verbose",
                                   "--output-format", "stream-json"], stdout=subprocess.PIPE)
        decoder = subprocess.Popen([PY, DECODER], stdin=subprocess.PIPE)
        out = claude.stdout.fileno()
        dec_open = True
        while True:
            chunk = os.read(out, 65536)
            if not chunk:
                break
            if fd is not None:
                write_all(fd, chunk)
            if dec_open:
                try:
                    decoder.stdin.write(chunk)
                    decoder.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    dec_open = False  # decoder gone; keep the raw copy
        try:
            decoder.stdin.close()
        except (BrokenPipeError, OSError):
            pass  # already closed
        decoder.wait()
        if fd is not None:
            os.close(fd)
        # claude's own exit code, not the decoder's (bash used PIPESTATUS[0]).
        status = status_of(claude.wait())
    else:
        status = status_of(subprocess.Popen(["claude", "-p", prompt, "--dangerously-skip-permissions"]).wait())
    log(f"=== autopilot pass end (exit {status}) ===")
    sys.exit(status)


if __name__ == "__main__":
    main()
