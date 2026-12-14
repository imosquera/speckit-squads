# progress-report preset

Maintains a live **branch-status card** per branch in an agent-os dashboard repo as
a feature moves through the SpecKit cycle (specify → plan → tasks → implement →
review). The card is `<dashboard>/branches/<branch-slug>.md`; the dashboard's Astro
site renders it in the "Active branches" panel.

It works by **wrapping** the five cycle commands (`strategy: wrap`), so the card
updates whether **autopilot or a human** drives the cycle — both invoke the same
`/speckit-*` commands. Because it wraps (not replaces), it composes with the other
presets that touch these commands (`spec-minimal`, `parse-dont-validate`, `tdd`, …).

### Companion `progress` extension (install both)

This preset's `wrap` on `/speckit-tasks` and `/speckit-implement` is clobbered
whenever another installed preset **replaces** those command bodies (e.g.
`explicit-task-dependencies`, `parse-dont-validate`) — see [wrap vs replace](../../README.md#preset-composition-wrap-vs-replace)
in the repo README. The sibling **`progress` extension** covers exactly that
gap: its `before_tasks` / `before_implement` lifecycle hooks mark those two
phases active regardless of who owns the command body. It ships no writer of
its own — its commands resolve *this preset's* `progress_report.py` and no-op
if it's absent (a present preset with no `python3` on PATH is a loud warning).
Install the two together for full, clobber-immune coverage;
the preset alone still covers specify/plan/review and any project without a
replace-strategy preset.

## Configuration

- **Dashboard path** — default `~/Code/agent-os`, overridable with the
  `AGENT_OS_DASHBOARD` env var (or `--dashboard` on the script). If
  `<dashboard>/branches/` doesn't exist, every write is a quiet no-op — progress
  reporting never breaks the pipeline it observes.
- **Branch → file** — the current git branch with `/` → `-`
  (`feature/lead-scoring` → `branches/feature-lead-scoring.yaml`).

## The card

Frontmatter + one-line note, rewritten in full on every transition (never patched):

- `branch` (real git branch), `title`, `spec`, `updated` (bumped to now every write).
- `phases`: `specify plan tasks implement review`, each `done | active | pending |
  blocked`. The running phase is `active`; everything before it `done`, after it
  `pending`. A blocker sets that phase `blocked` with the reason in its `summary` and
  the trailing note.
- `review.substeps`: `code arch comments tests errors types simplify pr` (the review
  extension's passes), each updated as it runs. A substep also takes `skipped` — the
  pass was never launched — so a review that ran three of seven passes reads as three
  `done` and four `skipped`, not seven `done`. `skipped` is substep-only, and the
  `substep` verb exits 1 on a status it does not know, so a typo cannot land as
  `pending`.

**Update the dashboard before you refresh a consumer.** The agent-os content schema
validates substeps against `done | active | pending | blocked`, and a single card
containing `skipped` fails the **whole** `astro build` and a cold `astro dev` start
(`InvalidContentEntryDataError`), not just that card — and it persists, because the
writer keeps the value across rewrites. Teach `src/content.config.ts` (the
`substeps: z.record(phaseStatus)` line) to accept it first, e.g.
`z.record(z.enum([...phaseStatus.options, "skipped"]))`, and only then run
`./install.py --force` on any consumer.

A reference template lives at `<dashboard>/branches/_TEMPLATE.md` (files starting
with `_` are ignored by the dashboard).

## The writer

`scripts/py/progress_report.py` is the single deterministic writer, run with
`python3` (3.11+, standard library only). A missing `python3` fails the wrapped
command loudly rather than silently skipping the card.
The command wrappers just call it at each transition:

```bash
progress_report.py enter <phase> [--summary S]     # phase active; priors done; laters pending
progress_report.py done  <phase> [--summary S]     # phase done (+ priors done)
progress_report.py block <phase> --reason R        # phase blocked; reason -> summary + note
progress_report.py substep k=v [k=v ...]           # review substeps (review -> active)
progress_report.py done-all                        # all five phases done
```

It reads the existing card first (a stdlib block-YAML reader, with a tolerant line reader as fallback) so earlier
phases' summaries are preserved across rewrites, then emits the exact schema.
`scripts/py/selftest-progress-report.py` drives every phase/substep transition
(including the unknown-substep hard exit) against a temp dashboard:
`python3 scripts/py/selftest-progress-report.py`.

## Install

```bash
specify preset add --dev /path/to/speckit-squads/presets/progress-report
# or, for the whole repo:  /path/to/speckit-squads/install.py <project>
```
