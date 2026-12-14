#!/usr/bin/env python3
# selftest-jev.py — every jev.py case, driven through the real SDK against a
# fake Jev (TYPESAFE_BASE_URL), plus a check that every shipped copy of jev.py
# is byte-identical to scripts/jev.py.
#
# The fake answers from markers in the state it is sent: `PICK:<option>` picks
# a Choice option at 0.93, `P:<n>` answers a Noul with p(yes)=n, `SPLIT` spreads
# a Choice across the options a fold sums, `FORCE_400` fails the request.
#
# The SDK comes from the real machine cache (XDG_CACHE_HOME is kept pointing at
# the user's own cache even though HOME is faked), so a run installs it at most
# once per Python version.
#
# Usage: python3 scripts/selftest-jev.py

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JEV = os.path.join(HERE, "jev.py")
WORK = tempfile.mkdtemp(prefix="selftest-jev-")
failures = 0


def report(ok, name, detail):
    global failures
    if ok:
        print(f"PASS: {name}", flush=True)
    else:
        print(f"FAIL: {name} — {detail}", flush=True)
        failures += 1


last_request = None


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, status, body):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        global last_request
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw)
        auth = self.headers.get("Authorization")
        last_request = {"auth": auth, "body": body}
        if auth != "Bearer test-key":
            return self.send(401, "{}")
        text, q = json.dumps(body["state"]), body["questions"]["q"]
        if "FORCE_400" in text:
            return self.send(400, '{"error":"bad"}')
        if q["type"] == "noul":
            m = re.search(r"P:([\d.]+)", text)
            answer = {"type": "noul", "noul": float(m.group(1)) if m else 0.5}
        else:
            keys = list(q["criteria"])
            split = "SPLIT" in text
            m = re.search(r"PICK:(\w+)", text)
            pick = m.group(1) if m else "none_of_these"
            probs = {k: ((0.45 if i in (1, 2) else 0.1 / (len(keys) - 2)) if split
                         else (0.93 if k == pick else 0.07 / (len(keys) - 1))) for i, k in enumerate(keys)}
            answer = {"type": "choice", "choice": keys[1] if split else pick, "confidence": 0.45 if split else 0.93, "probabilities": probs}
        self.send(200, json.dumps({"model": "jev-fake", "answers": {"q": answer}, "usage": {"input_tokens": 1, "output_tokens": 1}}))


server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=server.serve_forever, daemon=True).start()
ORIGIN = f"http://127.0.0.1:{server.server_address[1]}"

# HOME and XDG_CONFIG_HOME point at an empty dir: the real key file never leaks in.
HOME = os.path.join(WORK, "home")
CACHE_HOME = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")


def env(extra=None):
    e = dict(os.environ)
    e.update({"HOME": HOME, "XDG_CONFIG_HOME": os.path.join(HOME, ".config"), "XDG_CACHE_HOME": CACHE_HOME,
              "TYPESAFE_BASE_URL": ORIGIN, "TYPESAFE_API_KEY": "test-key",
              "SPECKIT_JEV": "", "SPECKIT_JEV_AUTOMATE": "", "TDD_JEV_AUTOMATE_RED": ""})
    e.update(extra or {})
    return e


def run(args, extra=None):
    p = subprocess.run([sys.executable, JEV, *args], cwd=WORK, env=env(extra), capture_output=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


n = 0


def f(body):
    global n
    p = os.path.join(WORK, f"f{n}")
    n += 1
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(body)
    return p


MISSING = object()


def jev(name, want, want_decision, args, extra=None, want_verdict=MISSING):
    code, out = run(args, extra)
    try:
        o = json.loads(out)
        if not isinstance(o, dict):
            o = {}
    except ValueError:
        o = {}
    decision = o.get("decision", MISSING)
    ok = (code == want and (decision is want_decision if want_decision in (None, MISSING) else decision == want_decision)
          and "test-key" not in out
          and (want_verdict is MISSING or o.get("verdict", MISSING) == want_verdict)
          and (want == 2 or isinstance(o.get("record"), str)))
    shown = "undefined" if want_decision is MISSING else ("null" if want_decision is None else want_decision)
    report(ok, name, f"want rc={want} decision={shown}, got rc={code}\n    {out.strip()}")


def choice(c, opt, *args):
    return [c, *[f(f"PICK:{opt} {a}") if i % 2 else a for i, a in enumerate(args)]]


def yn(c, p, *args):
    return [c, *[f(f"P:{p} {a}") if i % 2 else a for i, a in enumerate(args)]]


def red(marker):
    return ["red-reason", "--scenario", "adds", "--test", f("t"), "--output", f(marker)]


# red-reason: gated (shadow) until automated, fold sums missing_* into expected_red
jev("red automated", 0, "expected_red", red("PICK:expected_red"), {"TDD_JEV_AUTOMATE_RED": "1"})
jev("red automate list", 0, "harness_error", red("PICK:harness_error"), {"SPECKIT_JEV_AUTOMATE": "tdd,red-reason"})
jev("red fold", 0, "expected_red", red("SPLIT"), {"SPECKIT_JEV_AUTOMATE": "all"})
jev("red shadow", 3, None, red("PICK:expected_red"), {}, "expected_red")
jev("red none_of_these", 3, None, red("PICK:none_of_these"), {"SPECKIT_JEV_AUTOMATE": "all"}, None)

# Noul cases: yes, no, undecided
NOULS = [
    ("baseline", ["--failure", "x", "--baseline", "x"], "regression", "baseline_failure", False),
    ("covers", ["--scenario", "x", "--test", "x"], "covered", "flag", True),
    ("exempt", ["--path", "x", "--diff", "x"], "exempt", "refused", True),
    ("duplicate", ["--new", "x", "--candidate", "x"], "duplicate", "distinct", False),
    ("same-finding", ["--a", "x", "--b", "x"], "same", "distinct", False),
    ("spec-change", ["--diff", "x"], "requirement", "wording", False),
    ("applies-ui", ["--spec", "x"], "applies", "skip", False),
    ("applies-library", ["--plan", "x"], "applies", "skip", False),
]
for c, cargs, yes, no, always in NOULS:
    # Only file args carry the marker: scalar args (--scenario, --path) stay plain.
    def build(p, c=c, cargs=cargs):
        return [c, *[a if i % 2 == 0 else (f"P:{p}" if cargs[i - 1] in ("--scenario", "--path") else f(f"P:{p}"))
                     for i, a in enumerate(cargs)]]
    gated_yes = c == "duplicate"
    jev(f"{c} yes", 3 if gated_yes else 0, None if gated_yes else yes, build(0.95), {}, yes)
    jev(f"{c} no", 0, no, build(0.05))
    jev(f"{c} undecided", 0 if always else 3, no if always else None, build(0.5))
jev("duplicate automated", 0, "duplicate", yn("duplicate", 0.95, "--new", "x", "--candidate", "x"), {"SPECKIT_JEV_AUTOMATE": "duplicate"})

# Choice cases: every non-fold option decides, none_of_these falls back
CHOICES = [
    ("priority", ["--issue", "x"], ["p0", "p1", "p3"]),
    ("kind", ["--issue", "x"], ["bug", "feature"]),
    ("layer", ["--spec", "x"], ["frontend", "backend", "full_stack", "no_layer"]),
    ("fast-path", ["--issue", "x", "--change", "x"], ["fast_path"]),
    ("finding", ["--finding", "x", "--code", "x"], ["defect", "style"]),
]
for c, cargs, opts in CHOICES:
    for o in opts:
        jev(f"{c} {o}", 0, o, choice(c, o, *cargs))
    jev(f"{c} none_of_these", 3, None, choice(c, "none_of_these", *cargs))
jev("priority p2 fold", 0, "p2", choice("priority", "p2_feature", "--issue", "x"))
jev("fast-path structural", 0, "full_pipeline", choice("fast-path", "structural", "--issue", "x", "--change", "x"))
jev("finding false_positive shadow", 3, None, choice("finding", "false_positive", "--finding", "x", "--code", "x"), {}, "false_positive")
jev("finding false_positive automated", 0, "false_positive",
    choice("finding", "false_positive", "--finding", "x", "--code", "x"), {"SPECKIT_JEV_AUTOMATE": "finding"})

# fallback paths: the caller then behaves exactly as without Jev
jev("off", 3, None, choice("kind", "bug", "--issue", "x"), {"SPECKIT_JEV": "off"})
jev("no key", 3, None, choice("kind", "bug", "--issue", "x"), {"TYPESAFE_API_KEY": ""})
# the key file stands in for the environment: ~/.config/typesafe/key, then ~/.typesafe_key
os.makedirs(os.path.join(HOME, ".config", "typesafe"), exist_ok=True)
with open(os.path.join(HOME, ".typesafe_key"), "w") as fh:
    fh.write("test-key\n")
jev("key from ~/.typesafe_key", 0, "bug", choice("kind", "bug", "--issue", "x"), {"TYPESAFE_API_KEY": ""})
with open(os.path.join(HOME, ".config", "typesafe", "key"), "w") as fh:
    fh.write("wrong-key\n")
jev("~/.config/typesafe/key wins", 3, None, choice("kind", "bug", "--issue", "x"), {"TYPESAFE_API_KEY": ""})
shutil.rmtree(os.path.join(HOME, ".config"))
os.remove(os.path.join(HOME, ".typesafe_key"))
jev("api error", 3, None, ["kind", "--issue", f("FORCE_400")])
jev("bad usage", 2, MISSING, ["kind"])
jev("unknown case", 2, MISSING, ["nope"])

# the request itself: key only in the header, none_of_these offered
last_request = None
run(choice("layer", "frontend", "--spec", "x"))
req = last_request
report(bool(req) and req["auth"] == "Bearer test-key" and "none_of_these" in req["body"]["questions"]["q"]["criteria"]
       and "test-key" not in json.dumps(req["body"]), "request shape", json.dumps(req))

# measure: agreement and confident share over past records
recs = [
    {"scenario": "a", "test": "t", "output": "PICK:expected_red", "label": "expected_red"},
    {"scenario": "a", "test": "t", "output": "PICK:harness_error", "label": "harness_error"},
    {"scenario": "a", "test": "t", "output": "PICK:passes_immediately", "label": "expected_red"},
]
code, out = run(["measure", "--records", f("\n".join(json.dumps(x) for x in recs))])
try:
    m = json.loads(out)
except ValueError:
    m = {}
report(m.get("n") == 3 and round(m.get("agreement", 0) * 3) == 2 and m.get("share_confident") == 1, "measure red-reason", out.strip())
code, out = run(["measure", "--case", "duplicate", "--records",
                 f(json.dumps({"new": "P:0.95", "candidate": "c", "label": "duplicate"}) + "\n")])
try:
    m = json.loads(out)
except ValueError:
    m = {}
report(m.get("measured") == "duplicate" and m.get("agreement") == 1, "measure duplicate", out.strip())

# every shipped copy matches the canonical one
with open(JEV, "rb") as fh:
    canon = fh.read()
copies = sorted(os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "extensions", "*", "scripts", "py", "jev.py"))
                + glob.glob(os.path.join(ROOT, "presets", "*", "scripts", "py", "jev.py")))
drift = []
for p in copies:
    with open(os.path.join(ROOT, p), "rb") as fh:
        if fh.read() != canon:
            drift.append(p)
report(len(copies) > 0 and not drift, f"copies in sync ({len(copies)})", f"drifted: {', '.join(drift)}")

server.shutdown()
shutil.rmtree(WORK, ignore_errors=True)
print(f"{failures} failure(s)" if failures else "all passed")
sys.exit(1 if failures else 0)
