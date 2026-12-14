#!/usr/bin/env python3
# jev.py — answers speckit-squads' bounded judgment calls with Jev (TypeSafe's
# System One model) through the typesafe-sdk Python package. The agent still
# does the work; this only replaces the classification pauses around it.
#
# This file (scripts/jev.py) is the canonical copy. Every item that asks Jev
# ships a byte-identical copy at scripts/py/jev.py, because each item installs
# into a consumer on its own; check-script-paths fails on a drifted copy.
#
# Usage:
#   jev.py <case> --<arg> VALUE ...      one judgment (cases listed in CASES)
#   jev.py measure [--case C] --records FILE.jsonl
# A file argument may be `-` for stdin (at most one per call).
#
# Prints one JSON line. `verdict` is Jev's confident answer (null when unsure),
# `decision` is the verdict when it may be acted on, and `record` goes in the
# caller's report so a wrong auto-decision can be traced.
#
# Exit codes:
#   0  decided: act on `decision`
#   3  fall back to the caller's non-Jev behaviour, unchanged: SPECKIT_JEV=off,
#      no TYPESAFE_API_KEY, no SDK, any API error, confidence under 0.85,
#      `none_of_these`, or a gated verdict in shadow mode. A shadowed `verdict`
#      may still be shown to a human as the recommended answer.
#   2  usage error
#
# Shadow mode: a gated verdict (red-reason, duplicate, finding=false_positive)
# decides only when its case is listed in SPECKIT_JEV_AUTOMATE (comma-separated,
# or `all`), after `measure` has replayed past records. TDD_JEV_AUTOMATE_RED=1
# still lifts red-reason.
#
# The API key comes from TYPESAFE_API_KEY, else the user's key file
# ($XDG_CONFIG_HOME/typesafe/key, then ~/.typesafe_key): Jev is on wherever that
# file exists. The key is never printed, logged, or accepted as an argument.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import errno
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from decimal import ROUND_HALF_UP, Decimal

SDK = "typesafe-sdk"
SDK_MODULE = "typesafe_sdk"
SDK_VERSION = "0.7.6"
DECIDE = 0.85  # at or above: automate. Below: today's behaviour.
TIMEOUT = 15.0  # seconds per attempt, body included, as the JS SDK's 15_000 ms
LIMIT = 8000  # chars (UTF-16 code units, as the TS counted) per state field; keeps each call fast
OK, FALLBACK, USAGE = 0, 3, 2


def noul(instructions, yes, no, always=False):
    return {"type": "noul", "instructions": instructions, "yes": yes, "no": no, "always": always}


# One bounded question per judgment. Every criterion is one sentence with no
# "and"/"or"; every Choice carries none_of_these. A Noul decides at p >= 0.85
# (yes) or p <= 0.15 (no); `always` makes anything short of yes a no.
NONE = "No other option fits."
CASES = {
    # ------------------------------------------------------------ tdd preset
    "red-reason": {
        "args": {"scenario": {"key": "scenario"}, "test": {"key": "test_source", "file": "head"}, "output": {"key": "suite_output", "file": "tail"}},
        "gated": True,
        "q": {
            "type": "choice",
            "instructions": "The new test in `test_source` was just run as part of the suite. Which option describes its result in `suite_output`?",
            # A missing symbol under test is expected Red, but it also never reaches an
            # assertion: one "behavior missing" option lost it to harness_error at 0.86.
            # Separate options for each shape, folded back into expected_red.
            "criteria": {
                "expected_red": "An assertion in the test fails.",
                "missing_code": "The test cannot run because the function under test does not exist yet.",
                "missing_module": "The test cannot run because the file under test does not exist yet.",
                "harness_error": "A defect in the test file itself stops the test.",
                "passes_immediately": "The test passes.",
                "none_of_these": "No other option describes the result.",
            },
            "fold": {"missing_code": "expected_red", "missing_module": "expected_red"},
        },
    },
    "baseline": {
        "args": {"failure": {"key": "failing_test_output", "file": "tail"}, "baseline": {"key": "baseline_run", "file": "tail"}},
        "q": noul("Was the test failing in `failing_test_output` passing in `baseline_run`?",
                  ["regression", "The baseline run shows this test passing."],
                  ["baseline_failure", "The baseline run shows this test failing."]),
    },
    "covers": {
        "args": {"scenario": {"key": "scenario"}, "test": {"key": "test", "file": "head"}},
        "q": noul("Does `test` exercise `scenario`?",
                  ["covered", "The test checks the behavior the scenario describes."],
                  ["flag", "The test checks some other behavior."], True),
    },
    "exempt": {
        "args": {"path": {"key": "path"}, "diff": {"key": "diff", "file": "head"}},
        "tag": "path",
        "q": noul("Is the file at `path` untestable: docs, pure configuration, or generated output?",
                  ["exempt", "The file holds no executable logic."],
                  ["refused", "The file holds logic a test could exercise."], True),
    },
    # ------------------------------------------------------------ git extension
    "duplicate": {
        "args": {"new": {"key": "new_issue", "file": "head"}, "candidate": {"key": "candidate_issue", "file": "head"}},
        "tag": "candidate",
        "gated": ["duplicate"],
        "q": noul("Would resolving `candidate_issue` also resolve `new_issue`?",
                  ["duplicate", "Fixing one issue would resolve the other."],
                  ["distinct", "The two issues describe different problems."]),
    },
    "priority": {
        "args": {"issue": {"key": "issue", "file": "head"}},
        "q": {
            "type": "choice",
            "instructions": "How urgent is the work `issue` describes?",
            "criteria": {
                "p0": "The issue reports an emergency that blocks everyone right now.",
                "p1": "The issue reports a user-facing feature that is broken with no workaround.",
                "p2_defect": "The issue reports an ordinary defect that has a workaround.",
                "p2_feature": "The issue asks for an ordinary new capability.",
                "p3": "The issue asks for polish that nothing depends on.",
                "none_of_these": NONE,
            },
            "fold": {"p2_defect": "p2", "p2_feature": "p2"},
        },
    },
    "kind": {
        "args": {"issue": {"key": "issue", "file": "head"}},
        "q": {
            "type": "choice",
            "instructions": "What kind of work does `issue` describe?",
            "criteria": {
                "bug": "The issue describes behavior that is broken today.",
                "feature": "The issue asks for a capability that does not exist yet.",
                "none_of_these": NONE,
            },
        },
    },
    "layer": {
        "args": {"spec": {"key": "spec", "file": "head"}},
        "q": {
            "type": "choice",
            "instructions": "Which layers do the requirements in `spec` change?",
            "criteria": {
                "frontend": "Every requirement concerns what the user sees on screen.",
                "backend": "Every requirement concerns server logic behind an API.",
                "full_stack": "The requirements need changes on both sides of an API.",
                "no_layer": "The requirements touch no user interface, no network API.",
                "none_of_these": NONE,
            },
        },
    },
    # ------------------------------------------------------------ autopilot
    "fast-path": {
        "args": {"issue": {"key": "issue", "file": "head"}, "change": {"key": "planned_change", "file": "head"}},
        "q": {
            "type": "choice",
            "instructions": "Given `issue` and the agent's `planned_change` after reading the code, how big is the change?",
            "criteria": {
                "fast_path": "The change alters one behavior in at most three files.",
                "structural": "The change adds a dependency, a schema change, an API change, a migration, a new screen, or a wide rename.",
                "ambiguous": "The issue leaves open what exactly to change.",
                "none_of_these": NONE,
            },
            "fold": {"structural": "full_pipeline", "ambiguous": "full_pipeline"},
        },
    },
    # ------------------------------------------------------------ review
    "finding": {
        "args": {"finding": {"key": "finding", "file": "head"}, "code": {"key": "code", "file": "head"}},
        "gated": ["false_positive"],
        "q": {
            "type": "choice",
            "instructions": "A reviewer reported `finding` about `code`. Which option describes the finding?",
            "criteria": {
                "defect": "The finding names code that behaves wrongly.",
                "style": "The finding names code that works but could read better.",
                "false_positive": "The finding is wrong about what the code does.",
                "none_of_these": NONE,
            },
        },
    },
    "same-finding": {
        "args": {"a": {"key": "finding_a", "file": "head"}, "b": {"key": "finding_b", "file": "head"}},
        "q": noul("Do `finding_a` and `finding_b` report the same problem?",
                  ["same", "Both findings point at the same underlying problem."],
                  ["distinct", "The findings point at different problems."]),
    },
    # ------------------------------------------------------------ stale-tasks-guard
    "spec-change": {
        "args": {"diff": {"key": "spec_diff", "file": "head"}},
        "q": noul("Does `spec_diff` change what the feature must do?",
                  ["requirement", "The diff changes a requirement."],
                  ["wording", "The diff only changes wording."]),
    },
    # ------------------------------------------------------------ preset applicability
    "applies-ui": {
        "args": {"spec": {"key": "spec", "file": "head"}},
        "q": noul("Does `spec` change a user interface?",
                  ["applies", "The spec changes what a user sees on screen."],
                  ["skip", "The spec changes nothing a user sees on screen."]),
    },
    "applies-library": {
        "args": {"plan": {"key": "plan", "file": "head"}},
        "q": noul("Does `plan` build something a library could provide?",
                  ["applies", "The plan hand-rolls a general-purpose capability."],
                  ["skip", "The plan builds only logic specific to this project."]),
    },
}


# ---------------------------------------------------------------- JS-compatible output
# Output must stay byte-identical to the TS version's JSON.stringify, whose
# number format differs from Python's (1 not 1.0, 1e-7 not 1e-07).
def js_num(x):
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    if x != x or x in (float("inf"), float("-inf")):
        return "null"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    d = Decimal(repr(abs(x))).normalize()
    _, digits, exp = d.as_tuple()
    s = "".join(map(str, digits))
    k = len(s)
    n = exp + k
    if k <= n <= 21:
        out = s + "0" * (n - k)
    elif 0 < n <= 21:
        out = s[:n] + "." + s[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + s
    else:
        e = n - 1
        mant = s if k == 1 else s[0] + "." + s[1:]
        out = mant + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + out


def js_dumps(obj):
    parts = []
    for k, v in obj.items():
        if v is None:
            val = "null"
        elif isinstance(v, str):
            val = json.dumps(v, ensure_ascii=False)
        else:
            val = js_num(v)
        parts.append(json.dumps(k, ensure_ascii=False) + ":" + val)
    return "{" + ",".join(parts) + "}"


def pct(x):
    # Number.prototype.toFixed(2): exact binary value, ties away from zero.
    return str(Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


JS_WS = "\t\n\v\f\r                  　﻿"


def js_trim(s):
    return s.strip(JS_WS)


# UTF-8 out whatever the locale, as bun writes: a Latin-1 locale cannot encode "→".
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def emit(out, code):
    sys.stdout.write(js_dumps(out) + "\n")
    sys.stdout.flush()
    sys.exit(code)


def usage(msg):
    sys.stderr.write(f"jev: {msg}\n")
    sys.stderr.flush()
    sys.exit(USAGE)


# ---------------------------------------------------------------- arguments
argv = [os.fsencode(a).decode("utf-8", "replace") for a in sys.argv[1:]]
raw_argv = sys.argv[1:]
cmd = argv[0] if argv else None
# argv as JS saw it (undecodable bytes become U+FFFD); raw_argv keeps the
# values as given, for opening files.
rest = argv[1:]
args = {}
paths = {}
for i in range(0, len(rest), 2):
    k = rest[i]
    v = rest[i + 1] if i + 1 < len(rest) else None
    if not k.startswith("--") or v is None:
        usage(f"bad argument near {k}")
    args[k[2:]] = v
    paths[k[2:]] = raw_argv[i + 2]
stdin_used = False


def need(name):
    v = args.get(name)
    if v is None or v == "":
        usage(f"{cmd} needs --{name}")
    return v


def u16len(text):
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def u16slice(text, start, end=None):
    # A cut through a surrogate pair leaves half of it, which the TS sent as a
    # lone surrogate; the Python SDK cannot encode one, so it becomes U+FFFD.
    b = text.encode("utf-16-le", "surrogatepass")
    s = b[start * 2:None if end is None else end * 2].decode("utf-16-le", "surrogatepass")
    return re.sub("[\ud800-\udfff]", "\ufffd", s)


def clip(text, keep):
    n = u16len(text)
    if n <= LIMIT:
        return text
    if keep == "head":
        return u16slice(text, 0, LIMIT) + "\n…[truncated]"
    return "…[truncated]\n" + u16slice(text, n - LIMIT)


def read_error(p, e):
    code = errno.errorcode.get(e.errno or 0, "")
    if e.errno == errno.EISDIR:
        return "EISDIR: illegal operation on a directory, read"
    msg = e.strerror or str(e)
    msg = msg[:1].lower() + msg[1:]
    return f"{code}: {msg}, open '{p}'" if code else str(e)


def file(name, keep):
    global stdin_used
    p = need(name)
    if p == "-":
        if stdin_used:
            usage("only one argument may read stdin")
        stdin_used = True
    try:
        if p == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(paths[name], "rb") as fh:
                data = fh.read()
    except OSError as e:
        usage(f"cannot read --{name} {p}: {read_error(p, e)}")
    return clip(data.decode("utf-8", "replace"), keep)


# ---------------------------------------------------------------- the SDK
# Resolved at runtime, never bundled: one importable by this interpreter
# already (an active venv, PYTHONPATH), then a .venv beside this script (a
# speckit-squads checkout), then a machine-level cache that the first use fills
# with a pinned `uv pip install --target` (fallback pip). Never .specify/
# (consumers commit it) and never the project's dependency list. None found is
# a fallback, not an error. The cache is per Python minor version: the SDK
# pulls in compiled wheels (pydantic-core).
PYVER = f"python{sys.version_info[0]}.{sys.version_info[1]}"
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "speckit-squads", "jev")
TARGET = os.path.join(CACHE, PYVER)


def has_sdk(site):
    return os.path.isfile(os.path.join(site, SDK_MODULE, "__init__.py"))


def resolve_sdk():
    try:
        if importlib.util.find_spec(SDK_MODULE) is not None:
            return True
    except (ImportError, ValueError):
        pass
    d = os.path.dirname(os.path.abspath(__file__))
    while True:
        site = os.path.join(d, ".venv", "lib", PYVER, "site-packages")
        if has_sdk(site):
            sys.path.insert(0, site)
            return True
        if d == os.path.dirname(d):
            break
        d = os.path.dirname(d)
    if has_sdk(TARGET):
        sys.path.insert(0, TARGET)
        return True
    return False


def install_sdk():
    spec = f"{SDK}=={SDK_VERSION}"
    try:
        os.makedirs(TARGET, exist_ok=True)
    except OSError:
        return
    uv = shutil.which("uv")
    cmds = []
    if uv:
        cmds.append([uv, "pip", "install", "--quiet", "--target", TARGET, "--python", sys.executable, spec])
    cmds.append([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", TARGET, spec])
    for c in cmds:
        try:
            r = subprocess.run(c, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            if r.returncode == 0 and has_sdk(TARGET):
                return
        except (OSError, subprocess.SubprocessError):
            pass  # resolve_sdk reports it


def client(case_name):
    def fallback(reason):
        emit({"case": case_name, "source": "fallback", "decision": None, "reason": reason, "record": f"jev {case_name}: unavailable ({reason})"}, FALLBACK)

    if os.environ.get("SPECKIT_JEV") == "off":
        fallback("SPECKIT_JEV=off")
    if not js_trim(os.environ.get("TYPESAFE_API_KEY") or ""):
        # No key in the environment (launchd, a shell that never sourced a profile):
        # read the user's key file, into this process's env only, never printed.
        home = os.path.expanduser("~")
        config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        for p in (os.path.join(config, "typesafe", "key"), os.path.join(home, ".typesafe_key")):
            try:
                with open(p, "rb") as fh:
                    key =js_trim(fh.read().decode("utf-8", "replace"))
            except OSError:
                continue
            if key:
                os.environ["TYPESAFE_API_KEY"] = key
                break
    if not js_trim(os.environ.get("TYPESAFE_API_KEY") or ""):
        fallback("no TYPESAFE_API_KEY")
    found = resolve_sdk()
    if not found:
        install_sdk()
        found = resolve_sdk()
    if not found:
        fallback(f"{SDK} not installed")
    try:
        import httpx2
        import typesafe_sdk as mod

        class Deadline(httpx2.BaseTransport):
            # httpx's timeout bounds each socket wait, not the attempt: a server
            # trickling one byte at a time never trips it. The JS SDK aborts the
            # whole attempt, body included, at the timeout; so does this. A
            # ReadTimeout becomes the SDK's APITimeoutError, retried once as in JS.
            def __init__(self):
                self.inner = httpx2.HTTPTransport()

            def handle_request(self, request):
                box = {}

                def run():
                    try:
                        r = self.inner.handle_request(request)
                        try:
                            box["r"] = (r, b"".join(r.iter_raw()))
                        finally:
                            r.close()
                    except BaseException as e:
                        box["e"] = e
                t = threading.Thread(target=run, daemon=True)
                t.start()
                t.join(TIMEOUT)
                if t.is_alive():
                    raise httpx2.ReadTimeout(f"Request timed out after {int(TIMEOUT * 1000)}ms.", request=request)
                if "e" in box:
                    raise box["e"]
                r, body = box["r"]
                return httpx2.Response(r.status_code, headers=r.headers, stream=httpx2.ByteStream(body),
                                       request=request, extensions=r.extensions)

            def close(self):
                self.inner.close()

        # compression=False: plain JSON bodies, the same wire the JS SDK sends.
        return mod.TypeSafeClient(timeout=TIMEOUT, retry=mod.RetryPolicy(max_retries=1), compression=False, transport=Deadline())
    except Exception as e:
        fallback(f"sdk: {e}")


sdk = None


def error_name(e):
    # The JS SDK's error names (BadRequestError, APIConnectionError, ...) are the
    # Python SDK's without its TypeSafe prefix; records keep the JS spelling.
    name = type(e).__name__
    if name.startswith("TypeSafe") and name != "TypeSafeError":
        name = name[len("TypeSafe"):]
    return name


# Asks one case. Choice: gate on the verdict's summed probability after the
# fold, not the top raw option's. Noul: confidence is distance toward the side.
def ask(name, c, state):
    global sdk
    if sdk is None:
        sdk = client(name)
    cq = c["q"]
    if cq["type"] == "choice":
        q = {"type": "choice", "instructions": cq["instructions"], "criteria": cq["criteria"]}
    else:
        q = {"type": "noul", "instructions": cq["instructions"], "criteria": {"true": cq["yes"][1], "false": cq["no"][1]}}
    try:
        r = sdk.system_one(state=state, questions={"q": q})
    except Exception as e:
        status = getattr(e, "status", None)
        reason = f"api error: {error_name(e)}{f' {status}' if status else ''}"
        emit({"case": name, "source": "fallback", "decision": None, "reason": reason, "record": f"jev {name}: {reason}"}, FALLBACK)
    a = r.answers["q"]
    if cq["type"] == "choice":
        if a.type != "choice":
            raise RuntimeError(f"expected a choice answer, got {a.type}")
        fold = cq.get("fold") or {}
        p = {}
        for k, v in a.probabilities.items():
            key = fold.get(k, k)
            p[key] = p.get(key, 0) + v
        keys = list(p)
        choice = keys[0]
        for k in keys[1:]:
            if p[k] > p[choice]:
                choice = k
        confidence = p[choice]
        verdict = choice if confidence >= DECIDE and choice != "none_of_these" else None
        return {"model": r.model, "verdict": verdict, "answer": choice, "raw": a.choice, "confidence": confidence}
    if a.type != "noul":
        raise RuntimeError(f"expected a noul answer, got {a.type}")
    p_yes = a.noul
    if p_yes >= DECIDE:
        verdict = cq["yes"][0]
    elif cq["always"] or p_yes <= 1 - DECIDE:
        verdict = cq["no"][0]
    else:
        verdict = None
    return {"model": r.model, "verdict": verdict, "answer": p_yes, "raw": None, "confidence": p_yes if p_yes >= 0.5 else 1 - p_yes}


def automated(name):
    lst = [js_trim(s) for s in (os.environ.get("SPECKIT_JEV_AUTOMATE") or "").split(",")]
    return "all" in lst or name in lst or (name == "red-reason" and os.environ.get("TDD_JEV_AUTOMATE_RED") == "1")


def parse_record(line):
    def reject(_):
        raise ValueError("not JSON")
    return json.loads(line, parse_constant=reject)


# ---------------------------------------------------------------- commands
if cmd == "measure":
    # Replays past records to decide whether a gated case may automate. One JSON
    # object per line: each of the case's --arg names holding the argument's
    # *content* (not a path), plus `label`, the right verdict.
    name = args.get("case", "red-reason")
    c = CASES.get(name)
    if c is None:
        usage(f"unknown case {name}")
    cq = c["q"]
    if cq["type"] == "choice":
        labels = list(dict.fromkeys((cq.get("fold") or {}).get(k) or k for k in cq["criteria"]))
    else:
        labels = [cq["yes"][0], cq["no"][0]]
    lines = [ln for ln in file("records", "head").split("\n") if js_trim(ln)]
    if not lines:
        usage("--records holds no records")
    agree = confident = confident_agree = 0
    for i, line in enumerate(lines):
        try:
            rec = parse_record(line)
        except ValueError:
            usage(f"record {i + 1} is not JSON")
        if not isinstance(rec, dict):
            rec = {}
        state = {}
        for flag, a in c["args"].items():
            v = rec.get(flag)
            if not isinstance(v, str):
                usage(f"record {i + 1} needs string {', '.join(c['args'])} and a label in {'|'.join(labels)}")
            state[a["key"]] = clip(v, a["file"]) if a.get("file") else v
        label = rec.get("label")
        if not isinstance(label, str) or label not in labels:
            usage(f"record {i + 1} needs a label in {'|'.join(labels)}")
        a = ask(name, c, state)
        said = a["verdict"] if a["verdict"] is not None else (a["answer"] if isinstance(a["answer"], str) else None)
        if said == label:
            agree += 1
        if a["verdict"]:
            confident += 1
            if a["verdict"] == label:
                confident_agree += 1
    n = len(lines)
    sys.stdout.write(js_dumps({
        "case": "measure", "measured": name, "n": n, "agreement": agree / n, "share_confident": confident / n,
        "confident_agreement": confident_agree / confident if confident else None,
    }) + "\n")
    sys.stdout.flush()
    sys.exit(OK)

c = CASES.get(cmd or "")
if c is None:
    usage(f"unknown command {cmd if cmd is not None else '(none)'}; expected {'|'.join(CASES)}|measure")
name = cmd
state = {}
for flag, a in c["args"].items():
    state[a["key"]] = file(flag, a["file"]) if a.get("file") else need(flag)
a = ask(name, c, state)
cg = c.get("gated")
gated = a["verdict"] is not None and (cg is True or (isinstance(cg, list) and a["verdict"] in cg))
shadow = gated and not automated(name)
decision = None if shadow else a["verdict"]
cq = c["q"]
if not isinstance(a["answer"], str):
    shown = f"p({cq['yes'][0] if cq['type'] == 'noul' else 'yes'})={pct(a['answer'])}"
else:
    raw = a["raw"]
    shown = f"{a['answer']}{f' ({raw})' if raw and raw != a['answer'] else ''} p={pct(a['confidence'])}"
tag = f" {args.get(c['tag'])}" if c.get("tag") else ""
out = {"case": name, "source": "jev", "model": a["model"], "answer": a["answer"]}
if a["raw"] is not None:
    out["raw"] = a["raw"]
out.update({
    "confidence": a["confidence"], "verdict": a["verdict"], "decision": decision,
    "record": f"jev {name}{tag} {shown} → {a['verdict'] or 'fallback: undecided'}{' (shadow)' if shadow else ''}",
})
emit(out, OK if decision else FALLBACK)
