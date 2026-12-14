#!/usr/bin/env python3
"""Resolve an `xcodebuild -destination` for an iOS Simulator, so unattended build
and test gates never depend on whichever device a human last picked in Xcode.
Usage: sim-destination.py [--json <file>]      (default: xcrun simctl list devices available -j)
       sim-destination.py --selftest
Prints one line on stdout, `platform=iOS Simulator,id=<udid>`, and a human note on
stderr naming the device and runtime. Exit 1 when no available iOS simulator exists
(a Missing-capability stop: an unattended run cannot create one), 2 on usage errors.

Pick order: $SPECKIT_AUTOPILOT_SIM_DESTINATION verbatim when set; else a Booted
iPhone (already warm, and likely the one a human is watching); else an iPhone on
the newest installed iOS runtime; else any device on the newest iOS runtime.

Also warns (stderr only, so `DEST="$(python3 sim-destination.py)"` is unaffected) when
the project's own test entry point in the cwd (package.json `test`, a script it
names, the Makefile `test` recipe) already pins `-destination`: run that as is,
since appending $DEST gives xcodebuild two destinations (issue #139).
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import functools
import json
import os
import re
import shutil
import subprocess
import sys

# JavaScript's \s (Python's adds \x1c-\x1f and \x85, and drops ﻿).
_WS = "[\t\n\x0b\x0c\r \xa0  -     　﻿]"
_WS_CHARS = "\t\n\x0b\x0c\r \xa0                　﻿"


def ios_version(runtime):
    """`com.apple.CoreSimulator.SimRuntime.iOS-18-2` → [18, 2]; None for non-iOS runtimes."""
    m = re.search(r"SimRuntime\.iOS-([0-9-]+)\Z", runtime)
    return [int(x) if x else 0 for x in m.group(1).split("-")] if m else None


def _cmp_ver(a, b):
    for i in range(max(len(a), len(b))):
        d = (a[i] if i < len(a) else 0) - (b[i] if i < len(b) else 0)
        if d:
            return d
    return 0


def pick(listing, override=None):
    """{"destination", "note"} for the simulator to use, or None when there is none."""
    if override:
        return {"destination": override, "note": "from SPECKIT_AUTOPILOT_SIM_DESTINATION"}
    devices = listing.get("devices") if isinstance(listing, dict) else None
    runtimes = []
    for rt, devs in (devices or {}).items():
        ver = ios_version(rt)
        avail = [d for d in devs if d.get("isAvailable") is not False]
        if ver is not None and avail:
            runtimes.append({"ver": ver, "devs": avail})
    runtimes.sort(key=functools.cmp_to_key(lambda a, b: _cmp_ver(b["ver"], a["ver"])))  # newest first

    def iphone(d):
        return d["name"].startswith("iPhone")

    def as_pick(d, ver, why):
        return {"destination": f"platform=iOS Simulator,id={d['udid']}",
                "note": f"{d['name']} (iOS {'.'.join(str(v) for v in ver)}, {why})"}

    for r in runtimes:
        d = next((x for x in r["devs"] if x.get("state") == "Booted" and iphone(x)), None)
        if d:
            return as_pick(d, r["ver"], "booted")
    if not runtimes:
        return None
    newest = runtimes[0]
    d = next((x for x in newest["devs"] if iphone(x)), None) or newest["devs"][0]
    return as_pick(d, newest["ver"], "newest runtime")


def _make_test_recipe(mk):
    """Make's `test` target recipe: the target line's own `; cmd` plus the tab-indented
    lines under it. `test := …` / `test = …` are variables, not the target."""
    lines = mk.split("\n")
    i = next((k for k, l in enumerate(lines) if re.match(f"test{_WS}*::?(?!=)", l)), -1)
    if i < 0:
        return None
    body = [re.sub(r"^[^;]*;?", "", lines[i], count=1)]
    for l in lines[i + 1 :]:
        if not l.startswith("\t") and l.strip(_WS_CHARS) != "":
            break
        body.append(l)
    return "\n".join(body)


_PIN = re.compile(r"-destination(?![A-Za-z0-9_-])")  # not -destination-timeout


def _no_constant(name):
    """JSON.parse rejects NaN/Infinity; json.loads would accept them."""
    raise ValueError(f"Unexpected identifier {name!r}")


def pinned_test_entries(read):
    """Test entry points that already pin `-destination`: package.json `scripts.test`, a
    script file it names (inside the project only), or the Makefile `test` recipe.
    `read` is relative to the project root and returns None for a missing file."""
    hits = []
    test = None
    try:
        pkg = json.loads(read("package.json") or "{}", parse_constant=_no_constant)
        scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
        test = scripts.get("test") if isinstance(scripts, dict) else None
    except ValueError:
        pass  # not JSON: no script
    if isinstance(test, str):
        if _PIN.search(test):
            hits.append("package.json scripts.test")
        for tok in re.split(f"{_WS}+", test):
            tok = re.sub(r"^\./", "", re.sub("^['\"]|['\"]\\Z", "", tok))
            if (re.search(r"/|\.(sh|ts|js|mjs|cjs|py|rb)\Z", tok) and not re.match(r"[/~]", tok)
                    and ".." not in tok.split("/") and _PIN.search(read(tok) or "")):
                hits.append(tok)
    recipe = _make_test_recipe(read("Makefile") or "")
    if recipe is not None and _PIN.search(recipe):
        hits.append("Makefile test target")
    return hits


def selftest():
    failures = 0

    def check(name, cond):
        nonlocal failures
        if not cond:
            sys.stderr.write(f"FAIL: {name}\n")
            failures += 1

    def dev(udid, name, state="Shutdown", is_available=True):
        return {"udid": udid, "name": name, "state": state, "isAvailable": is_available}

    def L(devices):
        return {"devices": devices}

    def RT(v):
        return f"com.apple.CoreSimulator.SimRuntime.{v}"

    def dest(p):
        return p["destination"] if p else None

    check("empty → null", pick(L({})) is None)
    check("watchOS only → null", pick(L({RT("watchOS-11-0"): [dev("W", "Apple Watch")]})) is None)
    check("override wins", dest(pick(L({}), "platform=iOS Simulator,name=iPhone 16")) == "platform=iOS Simulator,name=iPhone 16")
    two = L({
        RT("iOS-17-5"): [dev("OLD", "iPhone 15")],
        RT("iOS-18-2"): [dev("IPAD", "iPad Air"), dev("NEW", "iPhone 16")],
    })
    check("newest runtime iPhone", dest(pick(two)) == "platform=iOS Simulator,id=NEW")
    check("note names device", (pick(two) or {}).get("note", "").startswith("iPhone 16 (iOS 18.2"))
    booted = L({
        RT("iOS-17-5"): [dev("OLD", "iPhone 15", "Booted")],
        RT("iOS-18-2"): [dev("NEW", "iPhone 16")],
    })
    check("booted iPhone wins", dest(pick(booted)) == "platform=iOS Simulator,id=OLD")
    check("unavailable skipped", dest(pick(L({RT("iOS-18-2"): [dev("X", "iPhone 16", "Booted", False), dev("Y", "iPhone 16 Pro")]}))) == "platform=iOS Simulator,id=Y")
    check("iPad-only falls back", dest(pick(L({RT("iOS-18-0"): [dev("P", "iPad Pro")]}))) == "platform=iOS Simulator,id=P")
    check("18.10 > 18.2", dest(pick(L({RT("iOS-18-2"): [dev("A", "iPhone 16")], RT("iOS-18-10"): [dev("B", "iPhone 16")]}))) == "platform=iOS Simulator,id=B")

    def fs(files):
        return lambda p: files.get(p)

    def pkg(test):
        return json.dumps({"scripts": {"test": test}})

    def pinned(files):
        return ",".join(pinned_test_entries(fs(files)))

    check("no entry point → none", pinned({}) == "")
    check("inline pin", pinned({"package.json": pkg("xcodebuild test -scheme A -destination 'platform=iOS Simulator,name=iPhone 17'")}) == "package.json scripts.test")
    check("wrapper file pin", pinned({"package.json": pkg("bun scripts/test.ts"), "scripts/test.ts": '["-destination", "platform=iOS Simulator,name=iPhone 17"]'}) == "scripts/test.ts")
    check("wrapper shell pin", pinned({"package.json": pkg("./scripts/test.sh"), "scripts/test.sh": 'xcodebuild test -destination "$D"\n'}) == "scripts/test.sh")
    check("-destination-timeout is no pin", pinned({"package.json": pkg("xcodebuild test -destination-timeout 60")}) == "")
    check("unpinned wrapper", pinned({"package.json": pkg("bun scripts/test.ts"), "scripts/test.ts": "xcodebuild test -scheme A"}) == "")
    check("Makefile test target", pinned({"Makefile": 'D = platform=iOS Simulator,name=iPhone 17\ntest:\n\txcodebuild test -destination "$(D)"\n'}) == "Makefile test target")
    check("Makefile without test target", pinned({"Makefile": "build:\n\txcodebuild build -destination x\n"}) == "")
    check("test := is a variable", pinned({"Makefile": "test := -destination x\nbuild:\n\txcodebuild build\n"}) == "")
    check("pin in another target only", pinned({"Makefile": "test:\n\txcodebuild test -scheme A\n\nbuild:\n\txcodebuild build -destination x\n"}) == "")
    check("Makefile one-line recipe", pinned({"Makefile": "test: deps ; xcodebuild test -destination x\n"}) == "Makefile test target")
    check("prerequisite named -destination is no recipe", pinned({"Makefile": "test: -destination\n\txcodebuild test\n"}) == "")
    check("path outside project ignored", pinned({"package.json": pkg("bash ../x/test.sh /abs/t.sh"), "../x/test.sh": "-destination x", "/abs/t.sh": "-destination x"}) == "")
    check("bad package.json ignored", pinned({"package.json": "{"}) == "")
    check("python wrapper pin", pinned({"package.json": pkg("python3 scripts/test.py"), "scripts/test.py": '"-destination", d'}) == "scripts/test.py")

    if failures:
        sys.exit(1)
    print("OK: sim-destination selftest")


def _read_rel(p):
    try:
        # newline="": readFileSync keeps a lone CR as is.
        with open(os.path.join(os.getcwd(), p), encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def main():
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        selftest()
        sys.exit(0)
    if not args or args[0] == "--json":
        for hit in pinned_test_entries(_read_rel):
            sys.stderr.write(f"[autopilot] warn: {hit} already pins -destination — run it as is, adding no second -destination; $DEST and SPECKIT_AUTOPILOT_SIM_DESTINATION do not change its device unless it reads its destination from a variable\n")
    if args[:1] == ["--json"]:
        if len(args) < 2 or not args[1]:
            sys.stderr.write("[autopilot] Usage: sim-destination.py [--json <file>]\n")
            sys.exit(2)
        try:
            with open(args[1], encoding="utf-8", errors="replace", newline="") as f:
                raw = f.read()
        except OSError as e:
            sys.stderr.write(f"[autopilot] Error: cannot read {args[1]}: {e.strerror}\n")
            sys.exit(1)
    elif args:
        sys.stderr.write("[autopilot] Usage: sim-destination.py [--json <file>] | --selftest\n")
        sys.exit(2)
    else:
        override = os.environ.get("SPECKIT_AUTOPILOT_SIM_DESTINATION")
        if override:
            print(override, flush=True)
            sys.stderr.write("[autopilot] simulator: from SPECKIT_AUTOPILOT_SIM_DESTINATION\n")
            sys.exit(0)
        if not shutil.which("xcrun"):
            sys.stderr.write("[autopilot] Error: xcrun not found — install Xcode and run `xcode-select -s`\n")
            sys.exit(1)
        r = subprocess.run(["xcrun", "simctl", "list", "devices", "available", "-j"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            sys.stderr.write(f"[autopilot] Error: xcrun simctl failed: {r.stderr.strip(_WS_CHARS)}\n")
            sys.exit(1)
        raw = r.stdout
    try:
        listing = json.loads(raw, parse_constant=_no_constant)
    except ValueError as e:
        sys.stderr.write(f"[autopilot] Error: unreadable simctl JSON: {e}\n")
        sys.exit(1)
    p = pick(listing)
    if not p:
        sys.stderr.write("[autopilot] Error: no available iOS simulator — install an iOS runtime (Xcode → Settings → Components) or set SPECKIT_AUTOPILOT_SIM_DESTINATION\n")
        sys.exit(1)
    print(p["destination"], flush=True)
    sys.stderr.write(f"[autopilot] simulator: {p['note']}\n")


if __name__ == "__main__":
    main()
