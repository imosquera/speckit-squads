---
description: "Wraps /speckit-tasks to update the agent-os dashboard card"
---

## Dashboard — enter `tasks`

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" enter tasks
```

{CORE_TEMPLATE}

## Dashboard — `tasks` done

Mark the phase done and attach the generated task list as items (id `T001`… + title;
all `pending` since none have run yet). This same list is what `implement` will flip
to `done` task-by-task, so it's the backbone of the card's detail view:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" done tasks \
  --summary "<N tasks generated across M workstreams>" \
  --items-json '[{"id":"T001","title":"<task text>","status":"pending"}]'
```

Build `--items-json` from the tasks you wrote to `tasks.md` (one object per task).
During implementation, re-send the same list with statuses flipped to `done`/`active`
via `python3 "$REPORT" set implement --items-json '[…]'` so the card tracks progress
without changing phase statuses.

If task generation is blocked: `python3 "$REPORT" block tasks --reason "<reason>"`.
