#!/usr/bin/env python3
"""autopilot extension: selftest-install-stamp.py — checks install_stamp.py's stamp merge and report.
Usage: python3 extensions/autopilot/scripts/py/selftest-install-stamp.py"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import json
import os
import shutil
import subprocess
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from install_stamp import expand_home, parse_stamp, read_source, report, stamp_text, tildify, update_stamp  # noqa: E402

failures = 0


def js(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def eq(got, want, name):
    global failures
    ok = js(got) == js(want)
    print(f"{'PASS' if ok else 'FAIL'}: {name}{'' if ok else f' — got {js(got)}, want {js(want)}'}")
    if not ok:
        failures += 1


def starts(got, want, name):
    eq(got.startswith(want) if isinstance(got, str) else None, True, f"{name} ({got})")


A, B, C, D = "a" * 40, "b" * 40, "c" * 40, "d" * 40


def e(commit, flags=None, dirty=False):
    return {"commit": commit, "dirty": dirty, "flags": list(flags or [])}


H = "/Users/me"

# home
eq(tildify("/Users/me/Code/squads", H), "~/Code/squads", "tildify under $HOME")
eq(tildify("/Users/meme/x", H), "/Users/meme/x", "tildify needs a path boundary")
eq(expand_home("~/Code/squads", H), "/Users/me/Code/squads", "expandHome")

# parse
eq(parse_stamp("not json"), None, "garbage is no stamp")
eq(parse_stamp('{"items":{}}'), None, "no source is no stamp")
eq(parse_stamp(f'{{"source":"~/s","items":{{"extensions/git":{{"commit":"{A}","dirty":true,"flags":["--ts","--go","--rm"]}},"x":{{"commit":"nope"}},"y":1}}}}'),
   {"source": "~/s", "items": {"extensions/git": e(A, ["--ts", "--go"], True), "x": e("")}}, "bad commit is unknown, unknown flags dropped")

# merge
s1 = update_stamp(None, "~/s", e(A, ["--ts"]), ["presets/tdd", "extensions/git"], [])
eq(s1, {"source": "~/s", "items": {"extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"])}}, "first install stamps every item")
eq(update_stamp(s1, "~/s", e(B), ["extensions/git"], ["presets/tdd"])["items"], {"extensions/git": e(B)}, "reinstalled item moves, removed counterpart drops")
eq(update_stamp(s1, "~/s", e(B), [], [], {"presets/tdd": []})["items"]["presets/tdd"], e(A, ["--ts"]), "kept item keeps its old commit")
eq("presets/tdd" in update_stamp(s1, "~/s", e(B), [], ["presets/tdd"], {"presets/tdd": []})["items"], False, "a --force stack switch keeps nothing it removed")
eq(update_stamp(s1, "~/other", e(B), ["extensions/git"], [])["items"]["presets/tdd"], e(A, ["--ts"]), "a new source keeps earlier entries")
eq(update_stamp(None, "~/s", e(B), ["extensions/git"], [], {"extensions/review": [], "presets/tdd": ["--ts"]})["items"],
   {"extensions/git": e(B), "extensions/review": e(""), "presets/tdd": e("", ["--ts"])}, "kept item with no entry gets an unknown commit")


# report
def src(tip, logs, **o):
    return {"base": "main", "tip": tip, "checkoutOnTip": True, "dirty": False, "since": lambda c: logs.get(c), **o}


def on(*subjects):
    return {"onBase": True, "subjects": list(subjects)}


def st(items, source="~/src/squads"):
    return {"source": source, "items": items}


def r(stamp, s, project="/p"):
    return report(stamp, s, project, H)


starts(r(None, None)[0], "INSTALL: unknown — no install stamp", "missing stamp is neutral")
starts(r(st({}), None)[0], "INSTALL: unknown — the install stamp lists no items", "empty stamp is neutral")
starts(r(st({"extensions/git": e(A)}, "src/squads"), src(A, {}))[0], "INSTALL: unknown — the stamp's source src/squads is not an absolute path", "relative source is neutral")
starts(r(st({"extensions/git": e(A)}), None)[0], "INSTALL: unknown — source ~/src/squads is not reachable", "unreachable source is neutral")
eq(r(st({"extensions/git": e(A)}), src(A, {})), ["INSTALL: current (main at aaaaaaa)"], "same commit as the base tip is current")
eq(r(st({"extensions/git": e(A)}), src(A, {}, dirty=True)), ["INSTALL: current (main at aaaaaaa; the source checkout has uncommitted changes)"], "dirty source now is a note")
starts(r(st({"extensions/git": e(A, [], True)}), src(A, {}))[0], "INSTALL: unknown — 1 of 1 item(s): installed from uncommitted changes", "dirty at install, same commit, is neutral")
starts(r(st({"extensions/git": e(A)}), src(B, {}))[0], "INSTALL: unknown — 1 of 1 item(s): install commit aaaaaaa is not in the source", "commit missing from source is neutral")
starts(r(st({"extensions/git": e(A)}), src(B, {A: {"onBase": False, "subjects": []}}))[0], "INSTALL: unknown — 1 of 1 item(s): install commit aaaaaaa is not behind main", "a commit ahead of the base is neutral")
starts(r(st({"extensions/git": e(A), "extensions/review": e("")}), src(A, {}))[0], "INSTALL: unknown — 1 of 2 item(s): installed with no recorded commit", "an item with no recorded commit is never current")

behind = r(
    st({"extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"]), "presets/tdd-ios": e(B, ["--ios"]), "presets/tdd-go": e(B, ["--go"]), "extensions/review": e(C, ["--ios"]), "extensions/clean": e(D)}),
    src(C, {A: on("#128: merge-on-green", "ci: drop job", "#124: create-pr fixes (#134)"), B: on("#128: merge-on-green")}),
    "/my project",
)
eq(behind, [
    "INSTALL: behind — 4 of 6 item(s) are up to 3 commit(s) behind main (ccccccc) in ~/src/squads; 1 more unknown",
    "  update: /Users/me/src/squads/install.py --force --ts --ios --go '/my project'",
    "  summary: installed speckit-squads copy is 3 commit(s) behind main; changes: #128, #124",
    "  changes since install (2):",
    "    #128: merge-on-green",
    "    #124: create-pr fixes (#134)",
], "behind: flags repeated, changes deduped by #N, one missing commit does not hide the rest")
eq(r(st({"extensions/git": e(A)}), src(B, {A: on("#9: x")}, checkoutOnTip=False))[1],
   "  update: git -C /Users/me/src/squads switch main && git -C /Users/me/src/squads pull --ff-only && /Users/me/src/squads/install.py --force /p",
   "checkout off the base tip: switch and pull first")
eq(r(st({"extensions/git": e(A)}), src(B, {A: {"onBase": False, "subjects": ["#9: squash of the install"]}}))[-1],
   "  note: some items came from a commit not on main; the list runs from where it branched and may repeat changes the copy already has",
   "install commit off the base is flagged")
many = [f"#{i + 1}: fix {i + 1}" for i in range(25)]
eq(r(st({"extensions/git": e(A)}), src(B, {A: on(*many)}))[-1], "    ... and 5 more", "long change list is capped")
eq(len(r(st({"extensions/git": e(A)}), src(B, {A: on("chore")}))), 3, "behind with no #N: changes lists none")

# stamp file text: JSON.stringify(stamp, null, 2) + "\n"
eq(stamp_text(update_stamp(None, "~/s", e(A), ["extensions/git"], [])),
   '{\n  "source": "~/s",\n  "items": {\n    "extensions/git": {\n      "commit": "' + A + '",\n      "dirty": false,\n      "flags": []\n    }\n  }\n}\n',
   "stamp text is JSON.stringify(_, null, 2) plus a newline")

# read_source against real repos: a clone whose origin/HEAD is main, checked out on a feature branch
d = tempfile.mkdtemp(prefix="install-stamp-")


def g(cwd, *a):
    r_ = subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r_.stdout.decode("utf-8", "replace").strip()


try:
    up, clone = os.path.join(d, "up"), os.path.join(d, "clone")
    g(d, "init", "-q", "-b", "main", up)

    def commit(cwd, msg):
        with open(os.path.join(cwd, "f"), "w", encoding="utf-8") as fh:
            fh.write(msg)
        g(cwd, "add", "f")
        g(cwd, "commit", "-qm", msg)
        return g(cwd, "rev-parse", "HEAD")

    first = commit(up, "#1: first")
    g(d, "clone", "-q", up, clone)
    g(up, "switch", "-qc", "feat")
    feat = commit(up, "#3: feature wip")
    g(up, "switch", "-q", "main")
    second = commit(up, "#2: second")
    g(clone, "fetch", "-q", "origin", "main:refs/remotes/origin/main", "feat:refs/remotes/origin/feat")
    g(clone, "switch", "-qc", "wip")
    commit(clone, "#4: local wip")
    s = read_source(clone)
    eq([s["base"], s["tip"] == second, s["checkoutOnTip"], s["dirty"]], ["main", True, False, False], "readSource: base is origin/HEAD's branch, not the checkout")
    eq(s["since"](first), {"onBase": True, "subjects": ["#2: second"]}, "readSource: an ancestor lists only base commits, not the checkout's wip")
    eq(s["since"](feat), {"onBase": False, "subjects": ["#2: second"]}, "readSource: an off-base commit lists from the merge-base")
    eq(s["since"]("0" * 40), None, "readSource: unknown commit")
    g(clone, "switch", "-q", "main")
    eq(read_source(clone)["checkoutOnTip"], False, "readSource: a stale local main is not on the tip")
    g(clone, "merge", "-q", "--ff-only", "origin/main")
    with open(os.path.join(clone, "g"), "w", encoding="utf-8") as fh:
        fh.write("x")
    eq([read_source(clone)["checkoutOnTip"], read_source(clone)["dirty"]], [True, True], "readSource: main at the tip; untracked file is dirty")
    eq(read_source(up)["tip"] == second, True, "readSource: no origin falls back to local main")
    eq(read_source(os.path.join(d, "missing")), None, "readSource: missing dir is unreachable")
finally:
    shutil.rmtree(d, ignore_errors=True)

print(f"install-stamp selftest: {failures} FAILED" if failures else "install-stamp selftest: ok")
sys.exit(1 if failures else 0)
