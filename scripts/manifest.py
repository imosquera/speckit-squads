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


# ---- language-based preset selection (install.py) ----------------------------
# Language presets come in groups that wrap the same command, one member per
# stack: a base `X` (TypeScript/web), `X-ios` (Swift) and `X-go` (Go). Groups are
# derived from names; no hand-kept list. An `X-ios`/`X-go` with no base is still
# language-specific (iOS-only / Go-only); a preset that is neither suffixed nor
# the base of a suffixed one is language-neutral and always installs.
# The user selects a set of languages ({"ts", "ios", "go"}, any combination, from
# --ts/--ios/--go); the empty set installs only the language-neutral presets.

SUFFIXES = {"-ios": "ios", "-go": "go"}
LANGUAGES = ("ts", "ios", "go")
LANGUAGE_FLAGS = {"ts": "--ts", "ios": "--ios", "go": "--go"}


def split_suffix(i):
    """(`X`, language) for `X-ios`/`X-go`, else (None, None)."""
    for suffix, lang in SUFFIXES.items():
        if i.endswith(suffix) and len(i) > len(suffix):
            return i[: -len(suffix)], lang
    return None, None


def preset_language(i, ids):
    """The language of a preset among `ids`: "ios"/"go" for a suffixed id, "ts" for
    the base of a suffixed id, None for a language-neutral one."""
    base, lang = split_suffix(i)
    if lang is not None:
        return lang
    return "ts" if any(split_suffix(j)[0] == i for j in ids) else None


def preset_flag(i, ids):
    """The install.py flag that selects preset `i` (None when language-neutral)."""
    lang = preset_language(i, ids)
    return LANGUAGE_FLAGS[lang] if lang else None


def select_presets(ids, languages):
    """Which presets to install for a set of selected languages. Every language-
    neutral preset installs; a language preset installs when its language is
    selected. `counterparts` maps each installed language preset to the members of
    its group that were not selected (what --force removes, so the project never
    keeps two wrappers of one command for a stack it no longer selects). A group
    with no selected member is left alone, so no flags remove nothing and an
    orphan `X-ios`/`X-go` is never removed by another stack. Order of `ids` is
    preserved."""
    languages = set(languages)
    group = {}
    for i in ids:
        lang = preset_language(i, ids)
        if lang is not None:
            group.setdefault(split_suffix(i)[0] or i, []).append(i)
    skip = {i for i in ids if (lang := preset_language(i, ids)) is not None and lang not in languages}
    counterparts = {}
    for members in group.values():
        others = [m for m in members if m in skip]
        for m in members:
            if m not in skip and others:
                counterparts[m] = others
    return {
        "install": [i for i in ids if i not in skip],
        "skip": [i for i in ids if i in skip],
        "counterparts": counterparts,
    }


def preset_priority(priorities, i, dflt=10):
    """A preset's priority: its own entry, else its base's (for `X-ios`/`X-go`), else `dflt`."""
    if i in priorities:
        return priorities[i]
    base = split_suffix(i)[0]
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
