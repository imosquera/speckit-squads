#!/usr/bin/env python3
"""Manage the per-repo launchd agent that runs one autopilot pass on an interval.
Opt-in, macOS only. Usage text is in HELP below.

Importable (autopilot-run.py and selftest-login-expiry.py use it); the CLI entry
point is autopilot-schedule.py beside it.
"""
import hashlib
import json
import math
import os
import platform
import pwd
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone

HELP = """Manage a launchd agent that runs /speckit-autopilot-run on a fixed interval,
so the backlog drains itself without a human kicking off each pass.

NOT scheduled by default — the user opts in by running `install`. One agent per
git repo (labelled by repo), so several projects can each be scheduled
independently. macOS only (launchd).

Subcommands:
  install [--interval-hours N] [--project DIR]   schedule (default N=2, DIR=cwd)
  uninstall [--project DIR]                       unschedule + remove the plist
  status  [--project DIR]                         is it loaded? interval, log tail
  run-now [--project DIR]                          fire one pass immediately
  label   [--project DIR]                          print this repo's launchd label

The interval is configurable: re-run `install --interval-hours N` to change it
(the agent is reloaded so the new cadence takes effect right away).
"""

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "autopilot-run.py")
DEFAULT_INTERVAL_HOURS = "2"
# Every script the scheduled pass runs needs this; /usr/bin/python3 on macOS is 3.9.
MIN_PYTHON = (3, 11)


def die(msg):
    sys.stderr.write(f"error: {msg}\n")
    sys.exit(1)


def run(argv, quiet=False):
    out = subprocess.DEVNULL if quiet else None
    try:
        return subprocess.run(argv, stdout=out, stderr=out).returncode
    except OSError:
        return 127


def require_macos():
    kind = platform.system()
    if kind != "Darwin":
        die(f"launchd scheduling is macOS-only (got {kind}).")


def home_dir():
    return os.path.expanduser("~")


def project_root(d):
    cwd = d or os.getcwd()
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        out = r.stdout.rstrip("\n")
        if r.returncode == 0:
            return out
    except OSError:
        pass  # cwd missing
    die(f"not inside a git repo: {cwd}")


def _basename(p):
    """node's path.basename: trailing slashes do not make the name empty."""
    stripped = p.rstrip("/")
    return os.path.basename(stripped) if stripped else ""


def slug_for(root):
    """Readable-but-unique slug so two repos with the same basename don't collide.
    autopilot-run.py imports this so its raw log stays a sibling of the decoded log."""
    # One "-" per UTF-16 code unit, as the JS regex replace did.
    base = "".join(
        ch if re.fullmatch(r"[A-Za-z0-9._-]", ch) else ("--" if ord(ch) > 0xFFFF else "-")
        for ch in _basename(root)
    )
    digest = hashlib.sha1(root.encode("utf-8", "surrogateescape")).hexdigest()[:6]
    return f"{base}-{digest}"


def label_for(root):
    return f"com.speckit.autopilot.{slug_for(root)}"


def plist_for(root):
    return f"{home_dir()}/Library/LaunchAgents/{label_for(root)}.plist"


def log_for(root):
    return f"{home_dir()}/Library/Logs/speckit-autopilot/{slug_for(root)}.log"


# Scheduled runs use the CLI's OAuth login, which lapses silently (issue #142).
LOGIN_WARN_DAYS = 14
LOGIN_COMMENT_DAYS = 3


def job_path(home):
    """launchd starts with a minimal PATH, so the plist spells out where claude/gh/git live."""
    return f"{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def _join(*parts):
    """node's path.join: joined, then normalized."""
    return os.path.normpath(os.path.join(*parts))


def token_file_for(env):
    """Where a `claude setup-token` token lives for unattended runs: the plist is
    rewritten by every `install`, so the token is never in it (nor in a log line)."""
    base = env.get("XDG_CONFIG_HOME") or _join(env.get("HOME") or home_dir(), ".config")
    return _join(base, "speckit-squads", "claude-oauth-token")


_JS_WS = "\t\n\x0b\x0c\r \xa0                　﻿"


def oauth_token(env):
    """CLAUDE_CODE_OAUTH_TOKEN from env, else the token file. `warning` never carries the value."""
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return {"token": env["CLAUDE_CODE_OAUTH_TOKEN"], "warning": ""}
    path = token_file_for(env)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            token = f.read().strip(_JS_WS)
        loose = (os.stat(path).st_mode & 0o077) != 0
        return {"token": token, "warning": f"{path} is readable by group/others; run `chmod 600 {path}`" if loose else ""}
    except (OSError, ValueError):
        return {"token": "", "warning": ""}


def _parse_date(at):
    """Date.parse for the ISO-8601 forms the CLI prints: a date alone is UTC, a
    date-time without an offset is local time. None when it isn't a date."""
    try:
        dt = datetime.fromisoformat(at.replace("Z", "+00:00") if at.endswith("Z") else at)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc) if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", at) else dt.astimezone()
    return dt


def login_expiry_warning(status_json, now, token_file):
    """Pure: `claude auth status --json` output + now -> {days, warning, expires_at},
    or None when there is nothing to warn about (unparseable, no loginExpiresAt as
    with a setup-token, or more than LOGIN_WARN_DAYS away). selftest-login-expiry.py
    is the check."""
    try:
        st = json.loads(status_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(st, dict):
        return None
    advice = f"For unattended jobs, run `claude setup-token` and save the token to {token_file} with `chmod 600`."
    if st.get("loggedIn") is False:
        return {"days": 0, "expires_at": "logged-out",
                "warning": f"the Claude CLI is not logged in; scheduled autopilot runs will fail. {advice}"}
    at = st.get("loginExpiresAt")
    if not isinstance(at, str):
        return None
    dt = _parse_date(at)
    if dt is None:
        return None
    if now.tzinfo is None:
        now = now.astimezone()
    days = (dt - now).total_seconds() / 86400
    if days >= LOGIN_WARN_DAYS:
        return None
    date = at[:10]
    when = f"expired on {date}" if days <= 0 else f"expires in {math.ceil(days)} day(s) ({date})"
    return {"days": days, "expires_at": date,
            "warning": f"the Claude CLI login {when}; scheduled autopilot runs fail once it lapses. {advice}"}


def claude_login_warning(env, now=None):
    """Never raises: a missing or slow `claude` just means no warning. Run with the
    job's env, not the caller's, so a token exported only in a shell doesn't hide
    an expiring login. A logged-out CLI exits 1 but still prints the JSON."""
    try:
        claude = shutil.which("claude", path=env.get("PATH") or "")
        if not claude:
            return None
        r = subprocess.run([claude, "auth", "status", "--json"],
                           env={k: v for k, v in env.items() if v is not None},
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                           errors="replace", timeout=15)
        return login_expiry_warning(r.stdout, now or datetime.now(timezone.utc), token_file_for(env))
    except Exception:
        return None


def job_python():
    """Absolute path of a Python >= 3.11 for the plist to run autopilot-run.py with.
    The interpreter running this install, never a PATH lookup at job time (launchd's
    PATH finds /usr/bin/python3, which is 3.9). The `python3` on PATH is preferred
    only when it IS this interpreter: a Homebrew/uv version-specific path is deleted
    by an upgrade, while the PATH symlink survives it."""
    if sys.version_info < MIN_PYTHON:
        die(f"scheduled autopilot runs need Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}; "
            f"this is {sys.version_info[0]}.{sys.version_info[1]} ({sys.executable}). Re-run install with a newer python3.")
    exe = sys.executable
    if not exe or not os.path.isabs(exe):
        die("cannot resolve the absolute path of this Python interpreter")
    cand = shutil.which("python3")
    if cand:
        try:
            if os.path.samefile(cand, exe):
                return os.path.abspath(cand)
        except OSError:
            pass
    return exe


def job_env_path(home, python):
    """The plist's PATH: job_path(home), with the job's interpreter directory first
    unless `python3` on job_path(home) already IS that interpreter, so the
    `python3` every command of a scheduled session runs is that one too. Having
    the directory somewhere in job_path(home) is not enough: an earlier entry's
    `python3` (a 3.9 in ~/.local/bin, say) would shadow it."""
    base = job_path(home)
    found = shutil.which("python3", path=base)
    try:
        if found and os.path.samefile(found, python):
            return base
    except OSError:
        pass
    return f"{os.path.dirname(python)}:{base}"


def print_job_login_warnings(path_env=None):
    """install/status: check with the env the launchd job runs with (the plist sets
    PATH and HOME; launchd itself supplies USER, which the CLI needs to find its
    keychain login) plus the token autopilot-run.py would load from the file."""
    home = home_dir()
    user = pwd.getpwuid(os.getuid()).pw_name
    env = {"PATH": path_env or job_path(home), "HOME": home, "USER": user, "LOGNAME": user}
    tok = oauth_token(env)
    if tok["token"]:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = tok["token"]
    login = claude_login_warning(env)
    for w in (tok["warning"], login["warning"] if login else None):
        if w:
            print(f"  WARNING  {w}", flush=True)


def parse_common(args):
    project = os.getcwd()
    hours = DEFAULT_INTERVAL_HOURS
    for i in range(0, len(args), 2):
        flag = args[i]
        val = args[i + 1] if i + 1 < len(args) else None
        if flag == "--project":
            project = val or die("--project needs a path")
        elif flag == "--interval-hours":
            hours = val or die("--interval-hours needs a number")
        else:
            die(f"unknown arg: {flag}")
    return project, hours


def install(args):
    require_macos()
    project, hours = parse_common(args)
    if not re.fullmatch(r"[0-9]+", hours) or int(hours) < 1:
        die("--interval-hours must be a positive integer (hours)")
    if not os.path.exists(RUNNER):
        die(f"runner not found: {RUNNER}")

    root = project_root(project)
    label, plist, log = label_for(root), plist_for(root), log_for(root)
    seconds = int(hours) * 3600
    uid = os.getuid()
    home = home_dir()
    # launchd starts with a minimal PATH: python is pinned by absolute path, and
    # PATH spells out where claude/gh/git live (and puts that python first).
    python = job_python()
    path_env = job_env_path(home, python)

    os.makedirs(os.path.dirname(plist), exist_ok=True)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(plist, "w", encoding="utf-8") as f:
        f.write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{python}</string>
    <string>{RUNNER}</string>
    <string>{root}</string>
  </array>
  <key>StartInterval</key><integer>{seconds}</integer>
  <key>RunAtLoad</key><false/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>{path_env}</string>
    <key>HOME</key><string>{home}</string>
  </dict>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
""")

    # Reload so a changed interval takes effect; fall back to load/unload on older macOS.
    if run(["launchctl", "bootout", f"gui/{uid}/{label}"], True) != 0:
        run(["launchctl", "unload", plist], True)
    if run(["launchctl", "bootstrap", f"gui/{uid}", plist], True) != 0 and run(["launchctl", "load", plist]) != 0:
        die(f"launchctl failed to load {plist}")

    print(f"scheduled  {label}")
    print(f"  every    {hours}h (StartInterval={seconds}s)")
    print(f"  repo     {root}")
    print(f"  plist    {plist}")
    print(f"  log      {log}")
    print(f"  note     RunAtLoad is off — first pass fires in ~{hours}h; use 'run-now' to trigger one immediately.", flush=True)
    print_job_login_warnings(path_env)


def uninstall(args):
    require_macos()
    root = project_root(parse_common(args)[0])
    label, plist = label_for(root), plist_for(root)
    if run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], True) != 0:
        run(["launchctl", "unload", plist], True)
    try:
        os.remove(plist)
    except FileNotFoundError:
        pass
    print(f"unscheduled {label} (plist removed)")


def _plist_path_env(plist):
    """The PATH an installed plist gives the job, so status checks with that."""
    try:
        with open(plist, encoding="utf-8", errors="replace") as f:
            m = re.search(r"<key>PATH</key><string>([^<]*)</string>", f.read())
        return m.group(1) if m else None
    except OSError:
        return None


def status(args):
    require_macos()
    root = project_root(parse_common(args)[0])
    label, plist, log = label_for(root), plist_for(root), log_for(root)

    loaded = run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], True) == 0
    if not loaded:
        try:
            out = subprocess.run(["launchctl", "list"], stdout=subprocess.PIPE, encoding="utf-8",
                                 errors="replace").stdout
        except OSError:
            out = ""
        loaded = label in out
    if loaded:
        print(f"SCHEDULED  {label}")
    else:
        print(f"NOT SCHEDULED  {label}")
        print(f"  schedule it with: install --interval-hours N --project {root}")
    sys.stdout.flush()
    print_job_login_warnings(_plist_path_env(plist))
    if os.path.exists(plist):
        # First number on the StartInterval line or the one after it.
        with open(plist, encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
        i = next((k for k, l in enumerate(lines) if "StartInterval" in l), -1)
        n = ""
        if i >= 0:
            m = re.search(r"[0-9]+", "\n".join(lines[i : i + 2]))
            n = m.group(0) if m else ""
        print(f"  plist  {plist}  (interval {n}s)")
    if os.path.exists(log):
        print(f"  log    {log}")
        print("  --- last log lines ---")
        try:
            tail = subprocess.run(["tail", "-n", "5", log], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  encoding="utf-8", errors="replace").stdout
        except OSError:
            tail = ""
        if tail:
            for l in re.sub(r"\n\Z", "", tail).split("\n"):
                print(f"  {l}")


def run_now(args):
    require_macos()
    root = project_root(parse_common(args)[0])
    label = label_for(root)
    try:
        rc = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"],
                            stderr=subprocess.DEVNULL).returncode
    except OSError:
        rc = 127
    if rc != 0:
        die("not scheduled yet — run 'install' first")
    print(f"kicked off one pass for {label} (watch {log_for(root)})")


def main(argv=None):
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    sub = argv[0] if argv else ""
    rest = argv[1:]
    if sub == "install":
        install(rest)
    elif sub == "uninstall":
        uninstall(rest)
    elif sub == "status":
        status(rest)
    elif sub == "run-now":
        run_now(rest)
    elif sub == "label":
        sys.stdout.write(label_for(project_root(parse_common(rest)[0])))  # no trailing newline, as before
    elif sub in ("", "help", "-h", "--help"):
        sys.stdout.write(HELP)
    else:
        die(f"unknown subcommand: {sub} (try: install | uninstall | status | run-now | label)")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
