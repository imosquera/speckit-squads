---
description: Execute tasks.md, dispatching each wave's tasks to subagents
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty). Treat empty arguments as "run every unchecked task."

## Pre-Execution Checks

Run the standard `before_implement` hook chain exactly as the canonical `/speckit-implement` does (worktree `cd`, auto-commit prompts, etc.). This preset changes *how* tasks are executed, not whether hooks fire.

## Outline

### 1. Load the feature

1. Resolve the feature directory as `specs/<branch>`, where `<branch>` is the current
   git branch with any leading path segment stripped (`feat/014-x` → `014-x`), unless
   `SPECIFY_FEATURE_DIRECTORY` or `SPECIFY_FEATURE` overrides it. Do not read the
   directory from `.specify/feature.json` — a feature's paths are always derived from
   git, never read out of that file (issue #33). Its `feature_directory` key is there
   for core Spec Kit's own resolver, not for you.
2. Read `<feature_dir>/tasks.md`. If the file is missing or has no `## Execution Wave DAG` section, ERROR with:

   ```
   tasks.md has no Execution Wave DAG. This preset (explicit-task-dependencies)
   requires the matching speckit.tasks override that emits the DAG. Re-run
   /speckit-tasks under this preset, or remove this preset to use the default
   sequential implementer.
   ```

   Do NOT fall back to sequential execution — fail loudly so the user can fix the setup.

3. Read `<feature_dir>/plan.md` and `<feature_dir>/spec.md` for context. Do not re-read them between waves.

### 2. Pick the implementer model

**Every task runs in a subagent on the harness's cheaper model.** You are the coordinator: you dispatch, check reports, run the gates and tick tasks; you do not write task code yourself. Use the row for the harness you are running in:

| Harness | Subagent tool | Pass on every call |
|---|---|---|
| Claude Code | `Agent` | `model: "sonnet"` |
| Codex | `spawn_agent` (then `wait_agent`) | `model: "gpt-6.1-terra"`, `reasoning_effort: "medium"`, `fork_turns: "none"` |

- If this session already runs on that model or a cheaper one (Haiku; a Luna model), omit `model` so the subagent inherits it. Never upgrade.
- If the user's input names an implementer model, pass that one instead.
- If the harness rejects the model or the effort, dispatch again without the rejected one and say so in the summary.
- In any other harness, use its subagent tool without a model. With no subagent tool at all, run the tasks inline and say so in the summary.

### 3. Walk the DAG, one wave at a time

For each `Wave N` block in `## Execution Wave DAG`, in order:

1. **Collect the wave's task IDs.** Skip any that are already `[x]` in the task list.

2. **Partition the wave**:
   - **Parallel set**: tasks whose line in the main task list carries the `[P]` marker.
   - **Sequential set**: tasks without `[P]`. These run one at a time, in declaration order, *after* the parallel set completes.

   The DAG guarantees inter-wave ordering. `[P]` controls intra-wave parallelism.

3. **Dispatch the parallel set.** In a **single assistant message**, emit one subagent call per parallel task, each with the model from step 2. Do not batch them across multiple messages — the point of this preset is wave-level concurrency, which only works when every call in the wave is sent together.

   Each subagent's prompt, parallel or sequential, MUST include:
   - The task ID and exact task line from tasks.md (verbatim).
   - The file path(s) named in the task description.
   - A pointer to `<feature_dir>/plan.md` and `<feature_dir>/spec.md` for context.
   - The dependency list (so the subagent knows what state to assume already exists).
   - An instruction to make ONLY the changes the task describes — no opportunistic refactors, no cross-task edits.
   - The absolute path of the worktree, and this rule verbatim: "Edit with Edit/Write and read with Read, never a `python3 -` heredoc or `sed -n`. Use absolute paths, not a `cd <worktree> &&` prefix." A scripted `str.replace` that matches nothing leaves the file unchanged and reports success (issue #110).
   - The code-writing rules set by the wrapper layers around this flow and by any prelude skill (e.g. TDD, Parse, Don't Validate, ponytail). A subagent sees none of them unless you pass them on.
   - An instruction to report back in under 100 words: what changed, file paths touched, anything blocking.

   In Claude Code the default `subagent_type` is `general-purpose`. Use a more specific type only when the task's nature obviously matches one (e.g. a UI task → a frontend-design agent if present in the project).

4. **Wait for the wave's parallel set to fully return** before dispatching the sequential set or moving to the next wave. The harness returns subagent results when they complete; do not advance until every parallel task in the wave has reported.

5. **Dispatch the sequential set one subagent at a time**, on the same model, waiting for each to report before sending the next. These tasks are order-sensitive within the wave (e.g. shared-file edits), so two must never run at once.

6. **Mark each completed task `[x]` in tasks.md** as soon as its subagent reports success. Do not batch the checkbox updates across waves. Tick them with the preset's script, never by hand with `sed`/`sd`: a pattern starting with `- ` is parsed as a flag, and one miss in a batch fails silently (issue #137).

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   python3 "$PROJECT_DIR/.specify/presets/explicit-task-dependencies/scripts/py/mark-tasks.py" <feature_dir>/tasks.md T005,T006,T007
   ```

   Ids are comma-separated, or a range (`T005..T008`). It prints `ticked N`; exit 1 names an id that is not a task in the file and writes nothing.

### 4. Failure handling

- If a subagent on the cheaper model could not complete a task, retry it **once** without `model` or `reasoning_effort`, so it runs on this session's model, and include the failed report in the prompt.
- If the task still fails: do NOT proceed to the next wave. Surface the failure, the agent's report, and the affected task IDs. Ask the user whether to retry, skip, or abort.
- If a subagent reports it touched files outside the ones named in its task description: flag this in your end-of-wave summary. It is usually a sign the task was under-specified, not a sign to suppress the warning.

### 5. End-of-run summary

After the last wave, print:
- Total tasks executed, broken down by parallel vs. sequential vs. skipped-already-done.
- The implementer model used, and any task retried on the session's model.
- Wall-clock-equivalent serialization estimate (sum of all task durations) vs. actual elapsed (sum of wave durations) — the speedup is the whole point of this preset.
- Any tasks left unchecked, with the reason.

## Why subagents

The default `/speckit-implement` executes tasks serially in the main agent. For features with wide DAGs (e.g. five independent model files, four independent endpoints) this leaves parallelism on the floor and inflates context usage in the main agent. Dispatching parallel-safe tasks to fresh subagents:

- Cuts wall-clock time roughly by `serial_sum / wave_max` per wave.
- Keeps the main agent's context lean — only task lines and per-agent summaries land in main context, not the full edited files.
- Puts the bulk of the tokens on a cheaper model, while planning, coordination and review stay on the session's model.
- Surfaces task-level failures in isolation, so one broken task doesn't poison the surrounding context.

The cost is more tool-use overhead per task; for trivial features (one or two tasks per wave) the default implementer is fine. This preset assumes you opted into the wave DAG because the feature was wide enough to be worth parallelizing.

## What this command does NOT change

- Does not modify `tasks.md` beyond marking checkboxes.
- Does not reorder, merge, or split tasks — the DAG is the contract.
- Does not run `after_implement` hooks differently — those fire from the standard hook chain after the last wave completes.
