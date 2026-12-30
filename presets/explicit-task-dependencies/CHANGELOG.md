# Changelog

## 1.6.1 (2026-12-30)

- Codex implement subagents are spawned with `reasoning_effort: "medium"`. Without it they ran at `low`.

## 1.6.0 (2026-12-30)

- `/speckit-implement` runs every task in a subagent on the harness's cheaper model: `sonnet` in Claude Code, `gpt-6.1-terra` in Codex. Tasks without `[P]` used to run inline on the session's model; they now go to subagents one at a time. A task that fails is retried once on the session's model.

## 1.5.0 (2026-12-12)

- Scripts are Python now: `scripts/py/mark-tasks.py` (and its selftest) replaces the TypeScript copy, run with `python3` (3.11+, standard library only) instead of bun (issue #165).

## 1.4.0 (2026-12-12)

- `/speckit-tasks` must mark a task `[P]` when its file set (every file it actually edits, all named in its description) is disjoint from those of the other tasks in its wave, and must not when it shares one, when its files can't all be named, or when it is alone in its wave (issue #148). An implement run had nine tasks each editing a different file, none marked `[P]`, so all ran inline instead of fanning out. The template's sample tasks now name their files with story-distinct placeholders, and their `[P]` marks and DAG follow the rule.

## 1.3.0 (2026-12-12)

- Add `scripts/ts/mark-tasks.ts`: `/speckit-implement` ticks completed tasks by id (`T001,T002` or `T001..T011`) instead of hand-editing `tasks.md` with `sed`/`sd` (issue #137). Unknown ids exit 1 and write nothing.

## 1.1.0 (2026-05-29)

- Add `/speckit-implement` override that walks the Execution Wave DAG and dispatches each wave's `[P]`-marked tasks to subagents in a single tool-call batch, then runs the wave's non-`[P]` tasks inline before advancing.
- Fail loudly when `tasks.md` lacks a `## Execution Wave DAG` section instead of silently falling back to sequential execution — the preset's value depends on the DAG being present.

## 1.0.0 (2026-04-07)

- Initial release
- Add explicit `(depends on T###)` dependency suffix to task checklist format
- Add Execution Wave DAG section replacing Parallel Example
- Update `/speckit.tasks` command with dependency and Wave DAG generation instructions
- Cross-phase dependencies declared explicitly on all sample tasks
- Task IDs clarified as declaration order, not execution order
