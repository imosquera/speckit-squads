---
description: "Wraps /speckit-implement to update the agent-os dashboard card"
---

## Dashboard — enter `implement`

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" enter implement
```

For a long implement phase, you may refresh the card mid-way so the dashboard's
"ago" label stays fresh — re-run `enter implement --summary "<k/N tasks done>"` as
progress lands. It's cheap and idempotent.

{CORE_TEMPLATE}

## Dashboard — `implement` done

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" done implement --summary "<all tasks complete / what shipped>"
```

If implementation stalls on a blocker you can't clear:
`python3 "$REPORT" block implement --reason "<reason>"`.
