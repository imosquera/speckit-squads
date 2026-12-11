---
description: "Wraps the review coordinator (/speckit-review-run) to drive the dashboard card's review phase and substeps live: mark review active on entry, flip each substep as its pass runs, and mark review done at the end. Composes with other review wrappers via the wrap seam."
---

## Dashboard — enter `review`

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/ts/progress_report.ts"
command -v bun >/dev/null || { echo "progress-report: bun not found on PATH — install bun (https://bun.sh); the dashboard writer is TypeScript run by bun" >&2; exit 1; }
bun "$REPORT" enter review
```

As you run each specialized review pass in the core flow, update its substep on the
card — mark it `active` when you start it and `done` when it returns. A pass you do
not launch gets no update here; the closing block marks it `skipped`. The substep
keys are exactly `code arch comments tests errors types simplify` (plus `pr`, which
tracks the draft PR opening rather than a review pass):

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/ts/progress_report.ts"
command -v bun >/dev/null || { echo "progress-report: bun not found on PATH — install bun (https://bun.sh); the dashboard writer is TypeScript run by bun" >&2; exit 1; }
bun "$REPORT" substep code=active     # when the code pass starts
bun "$REPORT" substep code=done       # when it returns
# ...and likewise for arch, comments, tests, errors, types, simplify
```

{CORE_TEMPLATE}

## Dashboard — `review` done

When every pass you launched has returned, close out the substeps and mark the review
phase done. A substep is `done` **only** if its pass was launched and returned;
every other pass — not requested, disabled in config, not applicable, or dropped on
the fast path — is `skipped`, never `done`. A review with skipped passes is still a
finished review. A pass that was degraded (hung and re-run inline) or failed may be
marked `done` only if the summary names it as such. If a pass surfaced findings you
fixed, say so in the summary; if it surfaced a blocker you can't resolve, mark the
phase blocked instead.

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/ts/progress_report.ts"
command -v bun >/dev/null || { echo "progress-report: bun not found on PATH — install bun (https://bun.sh); the dashboard writer is TypeScript run by bun" >&2; exit 1; }
# One k=v per review pass, all seven, each with its real outcome — e.g. a run of only
# the code, comments and simplify passes:
bun "$REPORT" substep code=done arch=skipped comments=done tests=skipped errors=skipped types=skipped simplify=done
bun "$REPORT" done review --summary "<pass/fail + what was fixed; which passes were skipped or degraded>"
# blocked instead:  bun "$REPORT" block review --reason "<what's blocking>"
```

The `pr` substep tracks the PR itself; when the PR is opened by a later
step (e.g. autopilot's draft-PR step or `/speckit-git-pr`), mark it there with
`bun "$REPORT" substep pr=done`. When all five phases read `done`, the dashboard
auto-renders the card as complete.
