#!/usr/bin/env python3
# ponytail-plan preset: selftest-ponytail-plan.py
# Self-contained test for check-ladder.py. The checker is read-only, so every
# case asserts the exit code AND that plan.md was left byte-identical.
#
# Usage: python3 presets/ponytail-plan/scripts/py/selftest-ponytail-plan.py
import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

# Report as bun does, in UTF-8 whatever the locale ("—" in every FAIL line).
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="replace")

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-ladder.py")
WORK = tempfile.mkdtemp(prefix="selftest-ponytail-plan-")
atexit.register(shutil.rmtree, WORK, True)
failures = 0


def run(*args: str) -> tuple[int, str]:
    p = subprocess.run([sys.executable, CHECK, *args], capture_output=True, encoding="utf-8", errors="replace")
    return p.returncode, re.sub(r"\n+\Z", "", p.stderr)


def fail(msg: str) -> None:
    global failures
    print(f"FAIL: {msg}")
    failures += 1


def case(name: str, want: int, needle: str, body: str) -> None:
    d = os.path.join(WORK, name)
    os.makedirs(d, exist_ok=True)
    plan = os.path.join(d, "plan.md")
    with open(plan, "w", encoding="utf-8", newline="") as f:
        f.write(body)
    rc, err = run(plan)
    if rc != want:
        return fail(f"{name} — expected rc={want}, got rc={rc} (stderr: {err})")
    if needle and needle not in err:
        return fail(f"{name} — stderr missing '{needle}' (stderr: {err})")
    with open(plan, encoding="utf-8", newline="") as f:
        if f.read() != body:
            return fail(f"{name} — plan.md was modified")
    print(f"PASS: {name}")


HEAD = """# Implementation Plan: thing

## Summary

Add a thing.
"""
TABLE = """| Item | Kind | Rung | Reason |
|------|------|------|--------|"""

case("pass-table", 0, "", f"""{HEAD}
## Ladder

{TABLE}
| `src/cache.ts` | file | 1 | cut: no measured latency problem |
| RetryPolicy | abstraction | 2 | reuse `withBackoff()` |
| `zod` | dependency | 5 | already installed |
| `p-queue` | dependency | 7 | concurrency cap |

**Dependency justification:** `p-queue` — nothing in rungs 2-6 caps
concurrency across workers.

## Project Structure

- src/
""")

case("pass-wrapped-justification", 0, "", f"""{HEAD}
## Ladder

| Item | Kind | Rung | Reason |
|---|---|---|---|
| `p-queue` | dependency | **7** | concurrency cap |

**Dependency justification:**
`p-queue` — no installed dependency caps concurrency.
""")

case("none-line", 0, "", f"""{HEAD}
## Ladder

None — extends existing code only.
""")

case("missing-section", 1, "missing `## Ladder` section", f"""{HEAD}
## Project Structure

- src/
""")

case("section-only-in-fence", 1, "missing `## Ladder` section", f"""{HEAD}
```markdown
## Ladder

None — extends existing code only.
```
""")

case("empty-section", 1, "no table rows", f"""{HEAD}
## Ladder

Nothing to say.

## Next
""")

case("bad-rung", 1, "Rung must be a single integer 1-7", f"""{HEAD}
## Ladder

{TABLE}
| `src/a.ts` | file | 8 | too high |
""")

case("bad-rung-range", 1, "plan.md:11: Rung", f"""{HEAD}
## Ladder

{TABLE}
| `src/a.ts` | file | 2-3 | ambiguous |
""")

case("bad-kind", 1, "Kind must be", f"""{HEAD}
## Ladder

{TABLE}
| `src/a.ts` | module | 7 | new |
""")

case("dependency-without-justification", 1, "without a populated", f"""{HEAD}
## Ladder

{TABLE}
| `p-queue` | dependency | 7 | concurrency cap |
""")

case("dependency-placeholder-justification", 1, "without a populated", f"""{HEAD}
## Ladder

{TABLE}
| `p-queue` | dependency | 7 | concurrency cap |

**Dependency justification:** <why rungs 2-6 fail>
""")

case("justification-outside-section", 1, "without a populated", f"""{HEAD}
## Ladder

{TABLE}
| `p-queue` | dependency | 7 | concurrency cap |

## Elsewhere

**Dependency justification:** `p-queue` — stated in the wrong section.
""")

# Usage errors.
for name, want, args in [
    ("no-args", 2, []),
    ("missing-file", 2, [os.path.join(WORK, "does-not-exist.md")]),
    ("feature-dir-arg", 0, [os.path.join(WORK, "none-line")]),
]:
    rc, _ = run(*args)
    if rc == want:
        print(f"PASS: {name}")
    else:
        fail(f"{name} — rc={rc}")

print()
if failures == 0:
    print("all ponytail-plan selftests passed")
    sys.exit(0)
print(f"{failures} ponytail-plan selftest(s) failed")
sys.exit(1)
