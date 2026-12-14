#!/usr/bin/env python3
"""autopilot extension: selftest-login-expiry.py — checks autopilot_schedule.py's
login-expiry warning, token-file reader and the scheduled job's interpreter.
Usage: python3 extensions/autopilot/scripts/py/selftest-login-expiry.py"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from autopilot_schedule import (  # noqa: E402
    LOGIN_COMMENT_DAYS, LOGIN_WARN_DAYS, job_env_path, job_path, job_python, login_expiry_warning, oauth_token,
    token_file_for,
)

failures = 0


def _num(v):
    """JSON.stringify writes 2.0 as 2."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: _num(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_num(x) for x in v]
    return v


def js(v):
    return json.dumps(_num(v), separators=(",", ":"), ensure_ascii=False)


def eq(got, want, name):
    global failures
    ok = js(got) == js(want)
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — got {js(got)}, want {js(want)}'}")
    if not ok:
        failures += 1


now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
TF = "/home/u/.config/speckit-squads/claude-oauth-token"


def at(iso):
    return json.dumps({"loggedIn": True, "authMethod": "claude.ai", "loginExpiresAt": iso})


def w(text):
    return login_expiry_warning(text, now, TF)


def field(r, k, default=None):
    return r[k] if r else default


eq(LOGIN_WARN_DAYS, 14, "warn threshold is 14 days")
eq(LOGIN_COMMENT_DAYS, 3, "comment threshold is 3 days")

# nothing to warn about
eq(w(at("2027-01-30T00:00:00Z")), None, "far away")
eq(w(at("2026-12-26T12:00:00Z")), None, "exactly 14 days is not < 14")
eq(w(json.dumps({"loggedIn": True, "authMethod": "oauth_token"})), None, "no loginExpiresAt (setup-token)")
eq(w(json.dumps({"loginExpiresAt": None})), None, "null loginExpiresAt")
eq(w(at("not a date")), None, "unparseable date")
eq(w("Logged in as someone"), None, "text output, not JSON")
eq(w(""), None, "empty output")
eq(w("null"), None, "JSON null")

# warnings
soon = w(at("2026-12-19T09:39:25.417Z"))
eq("expires in 7 day(s) (2026-12-19)" in field(soon, "warning", ""), True, "7 days away names the days and date")
eq(f"run `claude setup-token` and save the token to {TF} with `chmod 600`" in field(soon, "warning", ""), True,
   "advice names setup-token, the token file and chmod 600")
eq(field(soon, "expires_at"), "2026-12-19", "expires_at is the date (comment marker)")
eq(field(soon, "days", 99) < LOGIN_COMMENT_DAYS, False, "7 days is not comment-worthy")
close = w(at("2026-12-14T12:00:00Z"))
eq(field(close, "days"), 2, "2 days away")
eq(field(close, "days", 99) < LOGIN_COMMENT_DAYS, True, "2 days is comment-worthy")
eq("expires in 14 day(s)" in field(w(at("2026-12-26T11:59:59Z")), "warning", ""), True, "just under 14 days warns")
eq("expired on 2026-12-10" in field(w(at("2026-12-10T00:00:00Z")), "warning", ""), True, "already expired")

# logged out: `claude auth status` exits 1 but still prints this
out = w(json.dumps({"loggedIn": False, "loginExpiresAt": None}))
eq(field(out, "warning", "").startswith("the Claude CLI is not logged in; scheduled autopilot runs will fail."), True, "logged out warns")
eq("claude setup-token" in field(out, "warning", ""), True, "logged out recommends setup-token")
eq(field(out, "days", 99) <= 0 and field(out, "days", 99) < LOGIN_COMMENT_DAYS, True, "logged out is comment-worthy")
eq(field(out, "expires_at"), "logged-out", "logged out marker")

# token file
eq(token_file_for({"HOME": "/home/u"}), TF, "token file defaults under ~/.config")
eq(token_file_for({"HOME": "/home/u", "XDG_CONFIG_HOME": "/x"}), "/x/speckit-squads/claude-oauth-token", "token file honours XDG_CONFIG_HOME")
d = tempfile.mkdtemp(prefix="login-expiry-")
try:
    env = {"HOME": d, "XDG_CONFIG_HOME": os.path.join(d, "cfg")}
    eq(oauth_token(env), {"token": "", "warning": ""}, "no token file → no token, no warning")
    path = token_file_for(env)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("sk-test-token\n")
    os.chmod(path, 0o600)
    eq(oauth_token(env), {"token": "sk-test-token", "warning": ""}, "chmod 600 file is read and trimmed")
    os.chmod(path, 0o644)
    loose = oauth_token(env)
    eq(loose["token"], "sk-test-token", "group/world-readable file is still used")
    eq("readable by group/others" in loose["warning"] and "sk-test-token" not in loose["warning"], True, "loose file warns without the value")
    eq(oauth_token({**env, "CLAUDE_CODE_OAUTH_TOKEN": "from-env"}), {"token": "from-env", "warning": ""}, "CLAUDE_CODE_OAUTH_TOKEN wins over the file")
finally:
    shutil.rmtree(d, ignore_errors=True)

# the scheduled job's interpreter: this one (>= 3.11, absolute), never a PATH lookup at job time
py = job_python()
eq(os.path.isabs(py) and os.path.samefile(py, sys.executable), True, "job python is this interpreter, by absolute path")
eq(job_env_path("/home/u", "/opt/py/bin/python3").split(":")[0], "/opt/py/bin", "job PATH puts the job python's directory first")
h = tempfile.mkdtemp(prefix="login-expiry-home-")
try:
    lb = os.path.join(h, ".local", "bin")
    os.makedirs(lb)
    os.symlink(sys.executable, os.path.join(lb, "python3"))
    eq(job_env_path(h, os.path.join(lb, "python3")), job_path(h), "job PATH unchanged when its python3 already is the job python")
    os.remove(os.path.join(lb, "python3"))
    os.symlink("/usr/bin/true", os.path.join(lb, "python3"))
    eq(job_env_path(h, "/usr/local/bin/python3").split(":")[0], "/usr/local/bin",
       "job PATH puts the job python's directory first when an earlier python3 would shadow it")
finally:
    shutil.rmtree(h, ignore_errors=True)

print(f"login-expiry selftest: {failures} FAILED" if failures else "login-expiry selftest: ok")
sys.exit(1 if failures else 0)
