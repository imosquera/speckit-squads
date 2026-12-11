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
card — mark it `active` when you start it and `done` when it returns a review. A pass
you do not launch gets no update here; the closing block marks it `skipped`. The substep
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
phase done. Every one of the seven passes is in exactly one of three cases:

- **`done`** — the pass was launched and returned a review. That includes a degraded
  pass (the reviewer hung and you re-ran the aspect inline); the summary must name it
  as degraded.
- **`skipped`** — the pass was never launched: not requested, disabled in config, not
  applicable, or dropped on the fast path.
- **`blocked`** — the pass was launched but produced no review: the reviewer crashed,
  returned `SCOPE ERROR:`, or was stopped and not re-run.

A review whose passes are a mix of `done` and `skipped` is still a finished review.
The `substep` line below is the **shape**, not the answer: replace each placeholder
with what actually happened to that pass in this run. If a pass surfaced findings you
fixed, say so in the summary; if it surfaced a blocker you can't resolve, mark the
phase blocked instead.

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/ts/progress_report.ts"
command -v bun >/dev/null || { echo "progress-report: bun not found on PATH — install bun (https://bun.sh); the dashboard writer is TypeScript run by bun" >&2; exit 1; }
# One k=v per review pass, all seven. Each STATUS is done, skipped or blocked for THAT
# pass in THIS run — never copy the line as written; an unfilled STATUS is a hard exit.
bun "$REPORT" substep code=STATUS arch=STATUS comments=STATUS tests=STATUS errors=STATUS types=STATUS simplify=STATUS
bun "$REPORT" done review --summary "<pass/fail + what was fixed; which passes were skipped, degraded or blocked>"
# blocked instead:  bun "$REPORT" block review --reason "<what's blocking>"
```

The `pr` substep tracks the PR itself; when the PR is opened by a later
step (e.g. autopilot's draft-PR step or `/speckit-git-pr`), mark it there with
`bun "$REPORT" substep pr=done`. When all five phases read `done`, the dashboard
auto-renders the card as complete.
