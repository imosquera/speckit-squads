#!/usr/bin/env python3
"""autopilot extension: install_stamp.py — is this project's vendored copy behind its source? (issue #146)

`install.py` copies every item (specify `add --dev` never symlinks), so a project
keeps running whatever it was last installed with. install.py writes STAMP: the
source checkout it ran from (`~` for $HOME, since consumers commit `.specify/`)
and, per item, the source commit it was copied from ("" when unknown), whether
that tree was dirty, and the --ts/--ios/--go flags. specify records none of that (its
.registry says only `"source": "local"`), and the file is ours, so no
`specify add`/`remove` rewrites it.

The comparison is against the source's DEFAULT BRANCH tip (origin/HEAD's branch as
last fetched, else local main), never the checkout's HEAD: a feature branch there
is not a fix, and a stale local main hides landed ones. Nothing is fetched.

Usage: install-stamp.py [<project-dir>]   (default: the git toplevel of $PWD)
Prints one `INSTALL:` line — `current`, `behind` (plus `update:`, a pathless
`summary:` and the `#N:` changes since), or `unknown`. Always exits 0: advice, never a gate.

Importable (install.py, uninstall.py and selftest-install-stamp.py use it);
install-stamp.py beside it is the CLI entry point.
"""
import json
import os
import re
import subprocess
import sys

STAMP = ".specify/speckit-squads-install.json"
FLAGS = ("--ts", "--ios", "--go")
MAX_CHANGES = 20

# An Entry is {"commit": str ("" when unknown), "dirty": bool, "flags": [str]}.
# A Stamp is {"source": str, "items": {"extensions/<id>"|"presets/<id>": Entry}}.

_COMMIT_RE = re.compile(r"[0-9a-f]{7,64}")
_ISSUE_RE = re.compile(r"#([0-9]+):")
_SAFE_RE = re.compile(r"[\w@%+=:,./-]+", re.ASCII)
_INDEX_RE = re.compile(r"0|[1-9][0-9]*")
_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def _js_order(d):
    """A dict in JavaScript property order: array-index keys first, ascending, then
    the rest in insertion order."""
    idx = sorted((k for k in d if _INDEX_RE.fullmatch(k) and int(k) < 2**32 - 1), key=int)
    s = set(idx)
    return {**{k: d[k] for k in idx}, **{k: v for k, v in d.items() if k not in s}}


def _reject_constant(name):
    raise ValueError(f"not JSON: {name}")


def node_homedir():
    """os.homedir(): $HOME verbatim when set (even empty), else the passwd entry."""
    if "HOME" in os.environ:
        return os.environ["HOME"]
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError):
        return os.path.expanduser("~")


def node_join(*parts):
    """Node's posix path.join: join with "/", then path.normalize."""
    joined = "/".join(p for p in parts if p)
    if not joined:
        return "."
    absolute = joined.startswith("/")
    trailing = joined.endswith("/")
    out = []
    for seg in joined.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if out and out[-1] != "..":
                out.pop()
            elif not absolute:
                out.append("..")
            continue
        out.append(seg)
    p = "/".join(out)
    if not p and not absolute:
        p = "."
    if p and trailing:
        p += "/"
    return ("/" + p) if absolute else p


def tildify(p, home):
    """`$HOME/x` -> `~/x`, so a committed stamp carries no username."""
    return f"~{p[len(home):]}" if home and (p == home or p.startswith(f"{home}/")) else p


def expand_home(p, home):
    return home + p[1:] if p == "~" or p.startswith("~/") else p


def parse_stamp(text):
    """Parse the stamp file's text; None for anything that is not a usable stamp."""
    try:
        j = json.loads(text, parse_constant=_reject_constant)
    except ValueError:
        return None
    if not isinstance(j, dict):
        return None
    source, items = j.get("source"), j.get("items")
    if not isinstance(source, str) or not source:
        return None
    if isinstance(items, list):
        items = {str(i): v for i, v in enumerate(items)}
    elif isinstance(items, dict):
        items = _js_order(items)
    else:
        return None
    out = {}
    for k, e in items.items():
        if k == "__proto__":  # JS assignment sets the prototype: never an entry
            continue
        if not isinstance(e, dict) or not isinstance(e.get("commit"), str):
            continue
        flags = [f for f in e["flags"] if isinstance(f, str) and f in FLAGS] if isinstance(e.get("flags"), list) else []
        out[k] = {"commit": e["commit"] if _COMMIT_RE.fullmatch(e["commit"]) else "", "dirty": e.get("dirty") is True, "flags": flags}
    return {"source": source, "items": out}


def update_stamp(prev, source, entry, installed, removed, kept=None):
    """The stamp after one install run. `installed` items get `entry`; `removed` items
    drop out; `kept` items (found installed but not copied: a plain run's "already
    installed", or a skipped language preset) keep their entry, or get an
    unknown-commit one with the given flags, so the check never reads them as current.
    Every other entry survives, a source change included: commit hashes do not depend
    on the clone."""
    items = dict(prev["items"]) if prev else {}
    for k in removed:
        items.pop(k, None)
    for k, flags in (kept or {}).items():
        # A --force stack switch records the other stack as kept, then removes it.
        if k not in removed and items.get(k) is None:
            items[k] = {"commit": "", "dirty": False, "flags": list(flags)}
    for k in installed:
        items[k] = {**entry, "flags": list(entry["flags"])}
    keys = sorted(items, key=lambda s: s.encode("utf-16-be", "surrogatepass"))  # JS sort: UTF-16 code units
    return {"source": source, "items": _js_order({k: items[k] for k in keys})}


def stamp_text(stamp):
    """JSON.stringify(stamp, null, 2) + "\\n"."""
    text = json.dumps(stamp, indent=2, ensure_ascii=False)
    return _SURROGATE_RE.sub(lambda m: "\\u%04x" % ord(m.group()), text) + "\n"


def _q(s):
    return s if _SAFE_RE.fullmatch(s) else "'" + s.replace("'", "'\\''") + "'"


def report(stamp, src, project, home):
    """The report lines. Pure: the CLI below feeds it git; the selftest feeds it fakes.

    `src` is None or a dict: base (the default branch's name), tip (its commit),
    checkoutOnTip (HEAD is that branch and contains the tip), dirty, and since(c) ->
    None when the source lacks c, else {"onBase": bool, "subjects": [str]}."""
    if not stamp:
        return ["INSTALL: unknown — no install stamp (installed before #146, or not by install.py)"]
    entries = list(stamp["items"].values())
    if not entries:
        return ["INSTALL: unknown — the install stamp lists no items"]
    d = expand_home(stamp["source"], home)
    if not d.startswith("/"):
        return [f"INSTALL: unknown — the stamp's source {stamp['source']} is not an absolute path"]
    if not src:
        return [f"INSTALL: unknown — source {stamp['source']} is not reachable from here"]

    def short(c):
        return c[:7]

    unknown = []  # one reason per item we cannot place
    behind = {}  # commit -> subjects up to the tip
    off_base = False
    seen = {}
    for e in entries:
        c = e["commit"]
        if not c:
            unknown.append("installed with no recorded commit")
            continue
        if c == src["tip"]:
            if e["dirty"]:
                unknown.append(f"installed from uncommitted changes at {short(c)}")
            continue
        if c not in seen:
            seen[c] = src["since"](c)
        s = seen[c]
        if s is None:
            unknown.append(f"install commit {short(c)} is not in the source")
        elif len(s["subjects"]) == 0:
            unknown.append(f"install commit {short(c)} is not behind {src['base']}")
        else:
            behind[c] = s["subjects"]
            if not s["onBase"]:
                off_base = True
    note = "; the source checkout has uncommitted changes" if src["dirty"] else ""
    if not behind:
        if unknown:
            return [f"INSTALL: unknown — {len(unknown)} of {len(entries)} item(s): {'; '.join(dict.fromkeys(unknown))}"]
        return [f"INSTALL: current ({src['base']} at {short(src['tip'])}{note})"]

    stale = sum(1 for e in entries if e["commit"] in behind)
    ahead = max(len(s) for s in behind.values())
    flags = [f for f in FLAGS if any(f in e["flags"] for e in entries)]
    changes, nums = [], []
    for subjects in behind.values():
        for s in subjects:
            m = _ISSUE_RE.match(s)
            if m and m.group(1) not in nums:
                nums.append(m.group(1))
                changes.append(s)
    install = " ".join([_q(node_join(d, "install.py")), "--force", *flags, _q(project)])
    update = install if src["checkoutOnTip"] else f"git -C {_q(d)} switch {_q(src['base'])} && git -C {_q(d)} pull --ff-only && {install}"
    more = f"; {len(unknown)} more unknown" if unknown else ""
    summary = f"  summary: installed speckit-squads copy is {ahead} commit(s) behind {src['base']}"
    if nums:
        summary += f"; changes: {', '.join('#' + n for n in nums[:MAX_CHANGES])}{', ...' if len(nums) > MAX_CHANGES else ''}"
    out = [
        f"INSTALL: behind — {stale} of {len(entries)} item(s) are up to {ahead} commit(s) behind {src['base']} ({short(src['tip'])}) in {stamp['source']}{more}{note}",
        f"  update: {update}",
        summary,
    ]
    if changes:
        out.append(f"  changes since install ({len(changes)}):")
        out.extend(f"    {s}" for s in changes[:MAX_CHANGES])
        if len(changes) > MAX_CHANGES:
            out.append(f"    ... and {len(changes) - MAX_CHANGES} more")
    if off_base:
        out.append(f"  note: some items came from a commit not on {src['base']}; the list runs from where it branched and may repeat changes the copy already has")
    return out


def git(d, args):
    """`git -C d args`, stdout without trailing newlines; None on any failure."""
    try:
        r = subprocess.run(["git", "-C", d, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except (OSError, ValueError):
        return None
    return r.stdout.decode("utf-8", "replace").rstrip("\n") if r.returncode == 0 else None


def read_source(d):
    """The source checkout's state, or None when it is not a reachable git work tree with a default branch."""
    if not os.path.exists(d):
        return None
    status = git(d, ["status", "--porcelain"])
    if status is None:
        return None
    # origin/HEAD as last fetched (e.g. "origin/main"), else local main.
    remote = git(d, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
    remote_tip = git(d, ["rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}^{{commit}}"]) if remote else None
    base = (remote_tip and re.sub(r"^origin/", "", remote)) or "main"
    tip = remote_tip if remote_tip is not None else git(d, ["rev-parse", "--verify", "--quiet", "refs/heads/main^{commit}"])
    if not tip:
        return None
    on_branch = git(d, ["symbolic-ref", "--quiet", "--short", "HEAD"]) == base

    def is_ancestor(a, b):
        return git(d, ["merge-base", "--is-ancestor", a, b]) is not None

    def log(rng):
        return [s for s in (git(d, ["log", "--format=%s", rng]) or "").split("\n") if s]

    def since(c):
        if git(d, ["cat-file", "-e", f"{c}^{{commit}}"]) is None:
            return None
        if is_ancestor(c, tip):
            return {"onBase": True, "subjects": log(f"{c}..{tip}")}
        mb = git(d, ["merge-base", c, tip])
        return {"onBase": False, "subjects": log(f"{mb}..{tip}") if mb else []}

    return {"base": base, "tip": tip, "checkoutOnTip": on_branch and is_ancestor(tip, "HEAD"), "dirty": status != "", "since": since}


def main():
    # bun writes UTF-8 whatever the locale; never crash on an unencodable character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    home = node_homedir()
    if len(sys.argv) > 1:
        project = sys.argv[1]
    else:
        top = git(os.getcwd(), ["rev-parse", "--show-toplevel"])
        project = top if top is not None else os.getcwd()
    stamp = None
    try:
        with open(node_join(project, STAMP), encoding="utf-8", errors="replace", newline="") as fh:
            stamp = parse_stamp(fh.read())
    except (OSError, ValueError):
        pass  # no stamp
    d = expand_home(stamp["source"], home) if stamp else ""
    src = read_source(d) if d and d.startswith("/") else None
    print("\n".join(report(stamp, src, project, home)))


if __name__ == "__main__":
    main()
