#!/usr/bin/env bun
// Self-check for install.ts's preset selection: the pure selectPresets() for every
// stack (none/ts/ios/both), presetPriority() and planPython(). Run: ./test-install-mode.ts
import { planPython, presetPriority, selectPresets } from "./scripts/manifest.ts";

let failures = 0;
const eq = (a: unknown, b: unknown, msg: string): void => {
  if (JSON.stringify(a) === JSON.stringify(b)) return;
  console.error(`FAIL: ${msg}: got ${JSON.stringify(a)}, want ${JSON.stringify(b)}`);
  failures++;
};

// selection
const ids = ["button-design", "button-design-ios", "diff-minimal", "tdd", "tdd-ios", "watch-only-ios"];
eq(
  selectPresets(ids, "ios"),
  {
    install: ["button-design-ios", "diff-minimal", "tdd-ios", "watch-only-ios"],
    skip: ["button-design", "tdd"],
    counterpart: { "button-design-ios": "button-design", "tdd-ios": "tdd" },
  },
  "ios stack",
);
eq(
  selectPresets(ids, "ts"),
  {
    install: ["button-design", "diff-minimal", "tdd"],
    skip: ["button-design-ios", "tdd-ios", "watch-only-ios"],
    counterpart: { "button-design": "button-design-ios", tdd: "tdd-ios" },
  },
  "ts stack (base-less -ios preset skipped)",
);
eq(selectPresets(ids, "both"), { install: ids, skip: [], counterpart: {} }, "both stack installs every preset");
eq(selectPresets(["-ios"], "ts").install, ["-ios"], "bare -ios is not a pair");
eq(
  selectPresets(ids, "none"),
  {
    install: ["diff-minimal"],
    skip: ["button-design", "button-design-ios", "tdd", "tdd-ios", "watch-only-ios"],
    counterpart: {},
  },
  "no flag: language-neutral presets only, and nothing to remove",
);

// priority
const P = { tdd: 11, "parse-dont-validate": 9, "tdd-special-ios": 3 };
eq(presetPriority(P, "tdd-ios"), 11, "tdd-ios inherits tdd");
eq(presetPriority(P, "parse-dont-validate-ios"), 9, "pdv-ios inherits pdv");
eq(presetPriority(P, "tdd-special-ios"), 3, "own entry wins");
eq(presetPriority(P, "diff-minimal"), 10, "default");

// planPython: core's interpreter choice, then whether it has PyYAML (issue #129)
const fake = (have: Record<string, string[]>) => (py: string, code: string) =>
  (have[py] ?? []).some((c) => code.startsWith(c));
const py3 = ["import sys"], py3yaml = ["import sys", "import yaml"];
eq(planPython({}, fake({ python3: py3yaml })), "python3", "python3 with yaml");
eq(planPython({}, fake({ python3: py3, python: py3yaml })), null, "python3 without yaml: core never tries python");
eq(planPython({}, fake({ python: py3yaml })), "python", "no python3: python");
eq(planPython({ SPECKIT_PYTHON_EXECUTABLE: "/v/py" }, fake({ "/v/py": py3yaml, python3: py3 })), "/v/py", "override with yaml wins");
eq(planPython({ SPECKIT_PYTHON: "/v/py" }, fake({ "/v/py": py3, python3: py3yaml })), "python3", "override without yaml falls back");
eq(planPython({}, fake({})), null, "no python at all");
eq(planPython({ SPECKIT_PYTHON: "/v/py2" }, fake({ "/v/py2": ["import yaml"], python3: py3 })), null, "python 2 override skipped, as core does");

if (failures) {
  console.error(`${failures} failure(s)`);
  process.exit(1);
}
console.log("test-install-mode: all passed");
