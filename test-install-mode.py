#!/usr/bin/env python3
# Self-check for install.py's preset selection: the pure select_presets() for every
# stack (none/ts/ios/both), preset_priority() and plan_python(). Run: ./test-install-mode.py
import json
import os
import sys

# No __pycache__/ beside manifest.py (a consumer commits .specify/).
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
from manifest import plan_python, preset_priority, select_presets, yaml_target  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

failures = 0


def js(x):
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def eq(a, b, msg):
    global failures
    if js(a) == js(b):
        return
    print(f"FAIL: {msg}: got {js(a)}, want {js(b)}", file=sys.stderr)
    failures += 1


# selection
ids = ["button-design", "button-design-ios", "diff-minimal", "tdd", "tdd-ios", "watch-only-ios"]
eq(
    select_presets(ids, "ios"),
    {
        "install": ["button-design-ios", "diff-minimal", "tdd-ios", "watch-only-ios"],
        "skip": ["button-design", "tdd"],
        "counterpart": {"button-design-ios": "button-design", "tdd-ios": "tdd"},
    },
    "ios stack",
)
eq(
    select_presets(ids, "ts"),
    {
        "install": ["button-design", "diff-minimal", "tdd"],
        "skip": ["button-design-ios", "tdd-ios", "watch-only-ios"],
        "counterpart": {"button-design": "button-design-ios", "tdd": "tdd-ios"},
    },
    "ts stack (base-less -ios preset skipped)",
)
eq(select_presets(ids, "both"), {"install": ids, "skip": [], "counterpart": {}}, "both stack installs every preset")
eq(select_presets(["-ios"], "ts")["install"], ["-ios"], "bare -ios is not a pair")
eq(
    select_presets(ids, "none"),
    {
        "install": ["diff-minimal"],
        "skip": ["button-design", "button-design-ios", "tdd", "tdd-ios", "watch-only-ios"],
        "counterpart": {},
    },
    "no flag: language-neutral presets only, and nothing to remove",
)

# priority
P = {"tdd": 11, "parse-dont-validate": 9, "tdd-special-ios": 3}
eq(preset_priority(P, "tdd-ios"), 11, "tdd-ios inherits tdd")
eq(preset_priority(P, "parse-dont-validate-ios"), 9, "pdv-ios inherits pdv")
eq(preset_priority(P, "tdd-special-ios"), 3, "own entry wins")
eq(preset_priority(P, "diff-minimal"), 10, "default")


# plan_python: core's interpreter choice, then whether it has PyYAML (issue #129)
def fake(have):
    return lambda py, code: any(code.startswith(c) for c in have.get(py, []))


py3, py3yaml = ["import sys"], ["import sys", "import yaml"]
eq(plan_python({}, fake({"python3": py3yaml})), "python3", "python3 with yaml")
eq(plan_python({}, fake({"python3": py3, "python": py3yaml})), None, "python3 without yaml: core never tries python")
eq(plan_python({}, fake({"python": py3yaml})), "python", "no python3: python")
eq(plan_python({"SPECKIT_PYTHON_EXECUTABLE": "/v/py"}, fake({"/v/py": py3yaml, "python3": py3})), "/v/py", "override with yaml wins")
eq(plan_python({"SPECKIT_PYTHON": "/v/py"}, fake({"/v/py": py3, "python3": py3yaml})), "python3", "override without yaml falls back")
eq(plan_python({}, fake({})), None, "no python at all")
eq(plan_python({"SPECKIT_PYTHON": "/v/py2"}, fake({"/v/py2": ["import yaml"], "python3": py3})), None, "python 2 override skipped, as core does")
# yaml_target: the interpreter install.py puts PyYAML into
eq(yaml_target({}, fake({"python3": py3, "python": py3})), "python3", "target: python3 first")
eq(yaml_target({"SPECKIT_PYTHON": "/v/py"}, fake({"/v/py": py3, "python3": py3})), "/v/py", "target: a python 3 override")
eq(yaml_target({"SPECKIT_PYTHON": "/v/py2"}, fake({"/v/py2": [], "python": py3})), "python", "target: python 2 override skipped")
eq(yaml_target({}, fake({})), None, "target: none")

if failures:
    print(f"{failures} failure(s)", file=sys.stderr)
    sys.exit(1)
print("test-install-mode: all passed")
