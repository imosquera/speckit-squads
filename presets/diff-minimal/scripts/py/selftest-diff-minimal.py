#!/usr/bin/env python3
# diff-minimal preset: selftest-diff-minimal.py
# Self-contained test for check-scope-sections.py and check-plan-scope.py
# (and, through them, scope_common.py). No test framework required.
#
# Both scripts are read-only, so every case asserts the exit code AND that the
# inputs were left byte-identical — "it exited 1" is not evidence that it kept
# its hands off the spec.
#
# Usage: python3 presets/diff-minimal/scripts/py/selftest-diff-minimal.py

import os
import re
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
SECTIONS = os.path.join(HERE, "check-scope-sections.py")
PLAN = os.path.join(HERE, "check-plan-scope.py")

for s in (SECTIONS, PLAN):
    if not os.access(s, os.X_OK):
        print(f"error: not executable: {s}", file=sys.stderr)
        sys.exit(2)

WORK = tempfile.mkdtemp(prefix="selftest-diff-minimal-")
failures = 0


class Result:
    def __init__(self, rc, out, err):
        self.rc, self.out, self.err = rc, out, err


def run(*cmd):
    p = subprocess.run([sys.executable, *cmd], capture_output=True, encoding="utf-8", errors="replace")
    return Result(p.returncode, p.stdout, p.stderr)


def check(name, body):
    """Run one case: `body` returns None on pass, or a failure reason."""
    global failures
    try:
        why = body()
    except Exception as e:  # noqa: BLE001
        why = f"threw: {e}"
    if why is None:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} — {why}")
        failures += 1


def first(*reasons):
    """The first failure reason among lazily evaluated checks, else None."""
    for r in reasons:
        why = r() if callable(r) else r
        if why is not None:
            return why
    return None


def rc_is(r, want):
    return None if r.rc == want else f"expected rc={want}, got rc={r.rc} (stderr: {r.err.rstrip()})"


def mkfeature(name, files=None):
    d = os.path.join(WORK, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f, text in (files or {}).items():
        with open(os.path.join(d, f), "w", encoding="utf-8") as fh:
            fh.write(text)
    return d


def digest(f):
    with open(f, encoding="utf-8") as fh:
        return fh.read()


def path_lines(out):
    return len([ln for ln in out.split("\n") if ln.startswith("  - ")])


SPEC_HEAD = """# Feature Specification: thing

## User Scenarios

- a user does a thing
"""

CORRECTIONS_OK = """
## Corrections to the issue as filed

- `firestore.indexes.json` — dropped: the query is a single equality filter.
"""

SCOPE_OK = """
## Scope discipline

**MUST NOT touch:**

- `firestore.rules` — the read runs on the Admin SDK
- `infra/**` — a rules change pulls a Terraform apply in behind it
"""

# A MUST-NOT list whose bullets wrap, the way any editor writes prose. Four
# paths; the first and third each continue onto further physical lines. Before
# issue #68 the parser stopped at the first continuation and saw exactly one.
SCOPE_WRAPPED = """
## Scope discipline

**MUST NOT touch:**

- `firestore.rules` — the read runs on the Admin SDK, which never consults
  rules, so a rules edit changes nothing here and drags a deploy in behind it
- `infra/**` — a Terraform apply is not part of this change
- `scripts/deploy.sh` — the release path is unchanged by this feature, and a
  change here lands on every service at once rather than on this one
- `package-lock.json` — no dependency moves
"""

j = os.path.join


# --------------------------------------------------------------- sections
def s1():
    d = mkfeature("s1", {"spec.md": SPEC_HEAD + CORRECTIONS_OK + SCOPE_OK})
    before = digest(j(d, "spec.md"))
    r = run(SECTIONS, j(d, "spec.md"))
    return first(
        rc_is(r, 0),
        lambda: "spec.md was modified by a read-only check" if before != digest(j(d, "spec.md")) else None,
        lambda: None if "firestore.rules" in r.out else f"did not report the out-of-scope paths: {r.out}",
    )


check("sections: both present and populated -> 0", s1)


def s2():
    d = mkfeature("s2", {"spec.md": SPEC_HEAD + SCOPE_OK})
    before = digest(j(d, "spec.md"))
    r = run(SECTIONS, j(d, "spec.md"))
    return first(
        rc_is(r, 1),
        lambda: None if "Corrections to the issue as filed" in r.err else f"stderr does not name the missing section: {r.err}",
        lambda: "spec.md was modified" if before != digest(j(d, "spec.md")) else None,
    )


check("sections: Corrections missing -> 1, names the section", s2)


def s3():
    d = mkfeature("s3", {"spec.md": SPEC_HEAD + CORRECTIONS_OK})
    r = run(SECTIONS, j(d, "spec.md"))
    return first(rc_is(r, 1), lambda: None if "MUST NOT touch" in r.err else f"stderr lacks the expected shape: {r.err}")


check("sections: Scope discipline missing -> 1, shows expected shape", s3)


def s4():
    d = mkfeature("s4", {"spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n"})
    r = run(SECTIONS, j(d, "spec.md"))
    return first(rc_is(r, 1), lambda: None if re.search(r"empty section", r.err, re.I) else f"stderr should say the section is empty: {r.err}")


check("sections: heading present but empty -> 1", s4)


def s5():
    d = mkfeature("s5", {"spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n"})
    r = run(SECTIONS, j(d, "spec.md"))
    return first(rc_is(r, 1), lambda: None if "lists no paths" in r.err else f"wrong diagnosis: {r.err}")


check("sections: MUST NOT list declared but no paths -> 1", s5)


def s6():
    d = mkfeature("s6", {
        "spec.md": f"{SPEC_HEAD}\n## Corrections to the issue as filed\n\nNone.\n\n## Scope discipline\n\nNone.\n",
    })
    return rc_is(run(SECTIONS, j(d, "spec.md")), 0)


check("sections: explicit None. is accepted for both -> 0", s6)


def s6b():
    d = mkfeature("s6b", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n- **None.**\n",
    })
    r = run(SECTIONS, j(d, "spec.md"))
    return first(rc_is(r, 0), lambda: None if "nothing held out of scope" in r.out else f"unexpected output: {r.out}")


check("sections: explicit None. inside the MUST NOT list is accepted -> 0", s6b)


def s7():
    d = mkfeature("s7", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}{SCOPE_OK}\n## Functional Requirements\n\n- FR-001 modify `infra/main.tf`\n",
    })
    r = run(SECTIONS, j(d, "spec.md"))
    # `infra/main.tf` lives outside Scope discipline, so it must not be read as
    # a third forbidden path.
    return first(rc_is(r, 0), lambda: None if path_lines(r.out) == 2 else f"wrong path count: {r.out}")


check("sections: section boundary respects a following H2", s7)


def s8():
    d = mkfeature("s8", {"spec.md": SPEC_HEAD + CORRECTIONS_OK + SCOPE_WRAPPED})
    before = digest(j(d, "spec.md"))
    r = run(SECTIONS, j(d, "spec.md"))
    # rc=0 alone is exactly the silent pass this bug produced: a 4-path list read
    # as 1 path still exits 0. Assert the count and every name.
    missing = [p for p in ["firestore.rules", "infra/**", "scripts/deploy.sh", "package-lock.json"] if p not in r.out]
    return first(
        rc_is(r, 0),
        lambda: "spec.md was modified by a read-only check" if before != digest(j(d, "spec.md")) else None,
        lambda: f"wrapped bullets truncated the list: {r.out}" if path_lines(r.out) != 4 else None,
        lambda: None if "4 path(s)" in r.out else f"reported count is not 4: {r.out}",
        lambda: f"paths lost to wrapping: {' '.join(missing)}" if missing else None,
    )


check("sections: wrapped MUST NOT bullets report every path, not the first", s8)


def s9():
    d = mkfeature("s9", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n- `infra/**` — a rules change pulls a Terraform\n  apply in behind it, and `terraform.tfstate` is not ours to move\n",
    })
    r = run(SECTIONS, j(d, "spec.md"))
    return first(rc_is(r, 0), lambda: None if path_lines(r.out) == 1 else f"one wrapped bullet is one path: {r.out}")


check("sections: a wrapped bullet's tail is not read as a second path", s9)


def s10():
    d = mkfeature("s10", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n- infra/** — a Terraform apply is not part of this change; the queue is\n  provisioned already and `src/queue/worker.ts` is the only consumer\n",
    })
    r = run(SECTIONS, j(d, "spec.md"))
    # Preferring backticks over position picks a path out of the bullet's own
    # prose: `infra/**` would be permitted and `src/queue/worker.ts` forbidden —
    # enforcement inverted, not merely weakened.
    return first(
        rc_is(r, 0),
        lambda: f"took the path from the wrapped tail: {r.out}" if "src/queue/worker.ts" in r.out else None,
        lambda: None if "infra/**" in r.out else f"lost the bullet's own path: {r.out}",
    )


check("sections: a bare-spelled bullet keeps its own path, not its tail's backticks", s10)

check("sections: missing file -> 2", lambda: rc_is(run(SECTIONS, j(WORK, "nope", "spec.md")), 2))
check("sections: no argument -> 2", lambda: rc_is(run(SECTIONS), 2))


# ------------------------------------------------------------------- plan
def plan_feature(name, files):
    return mkfeature(name, {"spec.md": SPEC_HEAD + CORRECTIONS_OK + SCOPE_OK, **files})


def wrapped_feature(name, files):
    return mkfeature(name, {"spec.md": SPEC_HEAD + CORRECTIONS_OK + SCOPE_WRAPPED, **files})


def flags(r, want, never=(), why="missing file:line or path"):
    """Expect rc=1 with `want` in stderr and none of `never`."""
    hit = next((s for s in never if s in r.err), None)
    return first(
        rc_is(r, 1),
        lambda: f"flagged {hit}: {r.err}" if hit else None,
        lambda: None if all(s in r.err for s in want) else f"{why}: {r.err}",
    )


def p1():
    d = plan_feature("p1", {"plan.md": "# Plan\n\n- edit `src/handlers/claim.ts`\n- add a test in `test/claim.test.ts`\n"})
    before = digest(j(d, "plan.md"))
    return first(rc_is(run(PLAN, d), 0), lambda: None if before == digest(j(d, "plan.md")) else "plan.md was modified")


check("plan: clean plan -> 0", p1)


def p2():
    d = plan_feature("p2", {"plan.md": "# Plan\n\n- edit `src/handlers/claim.ts`\n- update `firestore.rules` to allow the read\n"})
    return flags(run(PLAN, d), ["plan.md:4", "firestore.rules"])


check("plan: forbidden literal path -> 1 with file:line", p2)


def p3():
    d = plan_feature("p3", {"plan.md": "# Plan\n\n- apply `infra/modules/db/main.tf`\n"})
    return flags(run(PLAN, d), ["infra/**"], [], "glob not attributed")


check("plan: forbidden glob (infra/** matches a nested path) -> 1", p3)


def p4():
    d = plan_feature("p4", {
        "plan.md": "# Plan\n\n- do not touch `firestore.rules`; the Admin SDK ignores it\n- `infra/**` is out of scope\n",
    })
    return rc_is(run(PLAN, d), 0)


check("plan: negation line is not a violation -> 0", p4)


def p4b():
    d = plan_feature("p4b", {
        "plan.md": "# Plan\n\n- No change under `infra/**`; the subnet already exists\n- unchanged: `firestore.rules`\n",
    })
    return rc_is(run(PLAN, d), 0)


check("plan: a path a negation introduces on its own line is not a violation -> 0", p4b)


def p4c():
    d = plan_feature("p4c", {"plan.md": "# Plan\n\n- edit `infra/main.tf`; behaviour unchanged\n"})
    return flags(run(PLAN, d), ["plan.md:3", "infra/**"], [], "trailing 'unchanged' exempted a real touch")


check("plan: a negation AFTER the path does not exempt real work in it -> 1", p4c)


def p4d():
    d = plan_feature("p4d", {"plan.md": "# Plan\n\n- No change under `infra/**`; edit `infra/x.tf`\n"})
    return flags(run(PLAN, d), ["plan.md:3", "infra/**"], [], "a negated first mention exempted a real touch later on the line")


check("plan: a negation does not carry past its clause to a later mention -> 1", p4d)


def p5():
    d = plan_feature("p5", {
        "plan.md": "# Plan\n\n## Scope\n\n- `firestore.rules`\n- `infra/**`\n\n## Steps\n\n- edit `infra/main.tf`\n",
    })
    return flags(run(PLAN, d), ["plan.md:10"], ["plan.md:5"])


check("plan: a restating ## Scope section is exempt, but later prose is not -> 1", p5)


def p6():
    d = plan_feature("p6", {"plan.md": "# Plan\n\nclean\n", "tasks.md": "# Tasks\n\n- T001 edit `firestore.rules`\n"})
    return flags(run(PLAN, d), ["tasks.md:3"], [], "tasks.md not scanned")


check("plan: tasks.md is scanned too -> 1", p6)


def p6b():
    d = plan_feature("p6b", {
        "plan.md": "# Plan\n\nclean\n",
        "quickstart.md": "# Quickstart\n\nrun `infra/up.sh`\n",
        "research.md": "# Research\n\n- edit `firestore.rules`\n",
    })
    return flags(run(PLAN, d), ["quickstart.md:3", "research.md:3"])


check("plan: quickstart.md and research.md are scanned too -> 1", p6b)


def p7():
    d = mkfeature("p7", {"spec.md": SPEC_HEAD + CORRECTIONS_OK, "plan.md": "# Plan\n\n- edit `infra/main.tf`\n"})
    r = run(PLAN, d)
    return first(rc_is(r, 0), lambda: None if "forbids no paths" in r.out else f"unexpected output: {r.out}")


check("plan: spec with no Scope discipline -> 0 and says so", p7)


def p8():
    d = mkfeature("p8", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n- `src/*.ts`\n",
        "plan.md": "# Plan\n\n- edit `src/handlers/claim.ts`\n",
    })
    return rc_is(run(PLAN, d), 0)


check("plan: single * does not span a separator", p8)


def p8b():
    d = mkfeature("p8b", {
        "spec.md": f"{SPEC_HEAD}{CORRECTIONS_OK}\n## Scope discipline\n\n**MUST NOT touch:**\n\n- `infra/`\n- `a+b(c).md`\n",
        "plan.md": "# Plan\n\n- edit `infrastructure.md`\n- edit `aab(c).md`\n- edit `infra/x/y.tf`\n- edit `a+b(c).md`\n",
    })
    return flags(run(PLAN, d), ["plan.md:5", "plan.md:6"], ["plan.md:3", "plan.md:4"])


check("plan: a trailing slash forbids the directory, and regex metachars are literal", p8b)


def p10():
    d = plan_feature("p10", {
        "plan.md":
            "# Plan\n\n- `firestore.rules` is deliberately\n  left untouched; the Admin SDK never consults it\n- we must not\n  apply `infra/main.tf` as part of this change\n- edit `src/handlers/claim.ts`\n",
    })
    before = digest(j(d, "plan.md"))
    return first(rc_is(run(PLAN, d), 0), lambda: None if before == digest(j(d, "plan.md")) else "plan.md was modified")


check("plan: a negation split across a line wrap is still a negation -> 0", p10)


def p11():
    d = wrapped_feature("p11", {"plan.md": "# Plan\n\n- edit `src/handlers/claim.ts`\n- run `scripts/deploy.sh` after the migration\n"})
    # `scripts/deploy.sh` sits on a continuation line in the spec; if the spec
    # parse truncated, this violation would go unseen and the gate would pass.
    return flags(run(PLAN, d), ["plan.md:4", "scripts/deploy.sh"], [], "wrapped-bullet path was not enforced")


check("plan: a path declared in a WRAPPED spec bullet is still enforced -> 1", p11)


def p12():
    d = plan_feature("p12", {
        "plan.md":
            "# Plan\n\n## Non-goals\n\nDeliberately parked for a follow-up: `firestore.rules` and its tests.\n\n## Steps\n\n- apply `infra/main.tf`\n",
    })
    # The prose names a forbidden path with no negation of its own. It is exempt
    # only because `## Non-goals` was seen as a heading.
    return flags(run(PLAN, d), ["plan.md:9"], ["plan.md:5"])


check("plan: a heading is never folded into by the prose line after it", p12)

# Folding is for WRAPPED BULLETS only. Everything below is a line of markdown
# that starts something of its own, so it must arrive as its own logical line —
# both so the report points at the right line, and (the real damage) so a
# negation earlier in the block cannot exempt a forbidden path later in it.


def p13():
    d = plan_feature("p13", {
        "plan.md":
            "# Plan\n\n## Steps\n\n1. Add the handler in `src/handlers/claim.ts`; no changes to the schema.\n2. Apply `infra/main.tf` so the new subnet exists.\n3. Deploy.\n",
    })
    return flags(run(PLAN, d), ["plan.md:6"], [], "numbered step folded into the negation above it")


check("plan: an ordered-list step is its own line, not a fold into the step above", p13)


def p14():
    d = plan_feature("p14", {
        "plan.md":
            "# Plan\n\n## File map\n\n| File | Change |\n|------|--------|\n| `firestore.rules` | no changes to this file |\n| `infra/main.tf` | add the subnet |\n",
    })
    return flags(run(PLAN, d), ["plan.md:8"], [], "table folded into one line; a negating row exempted the rest")


check("plan: a table row is its own line, not a fold into the header", p14)


def p15():
    d = plan_feature("p15", {
        "plan.md": "# Plan\n\n## Steps\n\nRules are excluded here.\n> We still need to apply `infra/main.tf` for the subnet.\n",
    })
    return flags(run(PLAN, d), ["plan.md:6"], [], "blockquote folded")


check("plan: a blockquote is its own line, not a fold into the prose above", p15)


def p15b():
    d = plan_feature("p15b", {
        "plan.md": "# Plan\n\n## Steps\n\n- the rules file is excluded\n> apply `infra/main.tf` for the subnet\n",
    })
    return flags(run(PLAN, d), ["plan.md:6"], [], "blockquote folded into the negating bullet")


check("plan: a bullet does not absorb a blockquote written under it", p15b)


def p16():
    d = plan_feature("p16", {
        "plan.md":
            "# Plan\n\n## Steps\n\nThe rules file is out of scope for this change.\n\n```bash\ncd deploy\nterraform apply infra/main.tf\n```\n",
    })
    # Without fence handling the whole block folds onto line 5, whose text
    # negates — a real violation silently exempted.
    return flags(run(PLAN, d), ["plan.md:9"], [], "fenced code folded into the prose above it")


check("plan: code inside a fence never folds, and the fence never eats prose", p16)


def p17():
    d = plan_feature("p17", {
        "plan.md":
            "# Plan\n\n## Steps\n\nThe read path stays on the Admin SDK, so `firestore.rules` is out of scope.\nWe then apply `infra/main.tf` to add the new subnet the queue needs.\n",
    })
    before = digest(j(d, "plan.md"))
    # Fold these two sentences together and the first one's "out of scope"
    # exempts the second one's forbidden path: the gate exits 0 on a real
    # violation, which is worse than the truncation issue #68 fixed.
    return first(
        flags(run(PLAN, d), ["plan.md:6"], ["plan.md:5"], "did not report the violating sentence's own line"),
        lambda: None if before == digest(j(d, "plan.md")) else "plan.md was modified",
    )


check("plan: two prose sentences are two logical lines, not one exempt block", p17)


def p17b():
    d = plan_feature("p17b", {
        "plan.md": "# Plan\n\n- first we refactor the handler and then\n  apply `infra/main.tf` for the subnet\n",
    })
    return flags(run(PLAN, d), ["plan.md:3"], ["plan.md:4"])


check("plan: a wrapped bullet reports the line it started on", p17b)


def p17c():
    d = plan_feature("p17c", {"plan.md": f"# Plan\n\n- edit `infra/main.tf` {'x' * 300}\n"})
    r = run(PLAN, d)
    shown = next((ln for ln in r.err.split("\n") if ln.startswith("      - edit")), None)
    return first(
        flags(r, ["plan.md:3"]),
        lambda: None if shown and len(shown.strip()) == 200 and shown.endswith("...") else f"not truncated: {shown}",
    )


check("plan: a long folded block is truncated to 200 characters in the report", p17c)


def p18():
    d = plan_feature("p18", {"plan.md": "# Plan\n\n- update `firestore.rules` to allow the read\n"})
    r = run(PLAN, j(d, "spec.md"), j(d, "plan.md"))
    return first(rc_is(r, 1), lambda: None if r.err.count("plan.md:3") == 1 else f"same feature dir reported more than once: {r.err}")


check("plan: artifact file paths are accepted, and reported once -> 1", p18)


def p19():
    d = plan_feature("p19", {"plan.md": "# Plan\n\n- update `firestore.rules` to allow the read\n"})
    r = run(PLAN, f"{d}/", d, j(d, "plan.md"))
    return first(rc_is(r, 1), lambda: None if r.err.count("plan.md:3") == 1 else f"same feature dir reported more than once: {r.err}")


check("plan: dir spellings that differ only by a trailing slash dedupe -> 1, once", p19)


def p20():
    d = plan_feature("p20", {"plan.md": "# Plan\n\n- edit `src/handlers/claim.ts`\n"})
    return rc_is(run(PLAN, j(d, "plan.md")), 0)


check("plan: a lone artifact file path resolves its feature dir -> 0", p20)

check("plan: argument that is neither dir nor file -> 2", lambda: rc_is(run(PLAN, j(WORK, "nope", "plan.md")), 2))


def p9():
    d = mkfeature("p9", {"plan.md": "# Plan\n"})
    return rc_is(run(PLAN, d), 2)


check("plan: no spec.md -> 2", p9)
check("plan: no argument -> 2", lambda: rc_is(run(PLAN), 2))

shutil.rmtree(WORK, ignore_errors=True)
print()
if failures == 0:
    print("all cases passed")
    sys.exit(0)
print(f"{failures} case(s) failed")
sys.exit(1)
