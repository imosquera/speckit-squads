---
description: "Wraps /speckit-plan to update the agent-os dashboard card"
---

## Dashboard — enter `plan`

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" enter plan
```

{CORE_TEMPLATE}

## Dashboard — `plan` done

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
REPORT="$PROJECT_DIR/.specify/presets/progress-report/scripts/py/progress_report.py"
command -v python3 >/dev/null || { echo "progress-report: python3 not found on PATH — install Python 3.11+; the dashboard writer is a Python script" >&2; exit 1; }
python3 "$REPORT" done plan --summary "<architecture / data model / key decisions in one line>"
```

If the plan is blocked (e.g. a gate you can't clear or an open design decision):
`python3 "$REPORT" block plan --reason "<reason>"`.
