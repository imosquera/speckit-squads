"""Shared manifest parsing for the repo-root tooling.

Deliberately a regex reader, not a YAML parser: it only needs `provides.scripts[]`
and must stay stdlib-only.
"""
import os
import re

KINDS = (
    ("extensions", "extension.yml"),
    ("presets", "preset.yml"),
)


def scripts_block(text):
    """The body of `provides:` -> `scripts:` in a manifest, or "" when absent."""
    m = re.search(r"^provides:[ \t]*$\n(.*?)(?=^\S)", text + "\n\x00", re.M | re.S)
    if not m:
        return ""
    s = re.search(r"^ {2}scripts:[ \t]*$\n(.*?)(?=^ {2}\S|\Z)", m.group(1), re.M | re.S)
    return s.group(1) if s else ""


def manifests(base, kind, manifest):
    """Equivalent of `sorted(glob(join(base, kind, "*", manifest)))`: every existing
    `<base>/<kind>/<id>/<manifest>`, hidden ids skipped, sorted by full path.
    Returns a list of {"path", "id"} dicts."""
    d = kind if base == "" else os.path.join(base, kind)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for i in names:
        if i.startswith("."):
            continue
        path = f"{kind}/{i}/{manifest}" if base == "" else os.path.join(base, kind, i, manifest)
        if os.path.exists(path):
            out.append({"path": path, "id": i})
    out.sort(key=lambda e: e["path"])
    return out


def command_files(kind):
    """Equivalent of glob("<kind>/*/commands/*.md"), unsorted, hidden entries skipped."""
    out = []
    for e in manifests("", kind, "commands"):
        path = e["path"]
        try:
            names = os.listdir(path)
        except OSError:
            continue
        for n in names:
            if not n.startswith(".") and n.endswith(".md"):
                out.append(f"{path}/{n}")
    return out


# ---- stack-based preset selection (install.py) -------------------------------
# A preset `X-ios` pairs with a base `X` that wraps the same command: the base is
# the TypeScript/web member, `X-ios` the Swift one. Paired presets are the only
# language-specific ones. The user picks: "none" (no flag) installs neither member
# of any pair, "ts" (--ts) the bases, "ios" (--ios) the -ios members, and "both"
# (--ts --ios, a mixed project such as an Xcode app with a TypeScript backend)
# every preset. Pairs are derived from names; no hand-kept list.

IOS_SUFFIX = "-ios"

STACKS = ("none", "ts", "ios", "both")


def ios_base(i):
    """`X` for `X-ios`, else None."""
    if i.endswith(IOS_SUFFIX) and len(i) > len(IOS_SUFFIX):
        return i[: -len(IOS_SUFFIX)]
    return None


def select_presets(ids, stack):
    """Which presets to install for a stack. For each `X-ios` whose base `X` is in
    `ids`, "ios" keeps `X-ios` and skips `X`; "ts" the reverse; "none" skips both;
    "both" keeps both. An `X-ios` with no base is iOS-only. `counterpart` maps each
    installed id to the skipped member of its pair (what --force removes when
    switching between ts and ios); "none" and "both" have none, so they never
    remove anything. Order of `ids` is preserved."""
    all_ids = set(ids)
    bases = {b for b in map(ios_base, ids) if b is not None and b in all_ids}
    skip = set()
    counterpart = {}
    for i in ids:
        base = ios_base(i)
        language_specific = base is not None or i in bases
        if not language_specific:
            continue
        is_ios = base is not None
        wanted = stack == "both" or (stack == "ios" and is_ios) or (stack == "ts" and not is_ios)
        if not wanted:
            skip.add(i)
            continue
        if is_ios:
            twin = base if base in all_ids else None
        else:
            twin = f"{i}{IOS_SUFFIX}"
        if stack in ("ts", "ios") and twin is not None:
            counterpart[i] = twin
    return {
        "install": [i for i in ids if i not in skip],
        "skip": [i for i in ids if i in skip],
        "counterpart": counterpart,
    }


def preset_priority(priorities, i, dflt=10):
    """A preset's priority: its own entry, else its base's (for `X-ios`), else `dflt`."""
    if i in priorities:
        return priorities[i]
    base = ios_base(i)
    if base is not None and base in priorities:
        return priorities[base]
    return dflt


def plan_python(env, runs):
    """The interpreter core Spec Kit's `common.sh` (`_python3_command`) composes preset
    templates with, or None when that interpreter cannot `import yaml`. Core takes the
    SPECKIT_PYTHON_EXECUTABLE / SPECKIT_PYTHON override only if it is Python 3 with
    PyYAML, else the first Python 3 of python3/python, with or without it (issue #129).
    `runs(py, code)` reports whether `py -c code` exits 0."""

    def v3(p):
        return runs(p, "import sys; raise SystemExit(sys.version_info.major != 3)")

    override = env.get("SPECKIT_PYTHON_EXECUTABLE") or env.get("SPECKIT_PYTHON")
    if override and v3(override) and runs(override, "import yaml"):
        return override
    py = next((p for p in ("python3", "python") if v3(p)), None)
    return py if py and runs(py, "import yaml") else None


def yaml_target(env, runs):
    """Where to install PyYAML when plan_python() is None: a Python 3 override (the one
    the user asked core to use), else the python3/python core falls back to; None when
    there is none."""

    def v3(p):
        return runs(p, "import sys; raise SystemExit(sys.version_info.major != 3)")

    override = env.get("SPECKIT_PYTHON_EXECUTABLE") or env.get("SPECKIT_PYTHON")
    if override and v3(override):
        return override
    return next((p for p in ("python3", "python") if v3(p)), None)
