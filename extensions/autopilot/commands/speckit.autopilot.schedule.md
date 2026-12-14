---
description: "Schedule /speckit-autopilot-run to run unattended on a recurring launchd timer (default every 2 hours, configurable) so the backlog drains itself. Also unschedule, check status, or fire one pass now. macOS only. Opt-in — nothing recurring is installed until you run this."
---

# Autopilot Scheduler

Put `/speckit-autopilot-run` on a **recurring launchd timer** so open issues get
worked without a human starting each pass. This is strictly **opt-in**: nothing is
scheduled until you run this command, and it only ever schedules *this* repo.

`$ARGUMENTS` may contain a subcommand and options:

- `install` *(default if you just say "schedule autopilot")* — schedule it.
  - `--interval-hours N` — cadence in hours (**default 2**, configurable to any
    positive integer).
- `uninstall` — stop the recurring runs and remove the agent.
- `status` — is it scheduled? show the interval, plist, the tail of the log, and a
  `WARNING` line if the Claude CLI login expires within 14 days.
- `run-now` — trigger a single pass immediately (only if already scheduled).

All of these are thin wrappers over the script — run it, don't reimplement launchd
by hand:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
BIN="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/autopilot-schedule.py"
```

Every block below re-derives `PROJECT_DIR` itself: each bash call is its own shell,
and `$CLAUDE_PROJECT_DIR` is empty in an ordinary interactive session — using it
bare yields a path starting at `/` and an `exit 127` (issue #59).

## What to do

1. **Parse `$ARGUMENTS`** into a subcommand (default `install`) and, for install, an
   `--interval-hours` value if the user named one ("every 3 hours" → `3`). If they
   gave no number, use the script's default of 2.

2. **Run the script** for this repo, passing the project explicitly so it works from
   a worktree too:

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   BIN="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/autopilot-schedule.py"

   # schedule every 2h (default)
   python3 "$BIN" install --project "$PROJECT_DIR"

   # schedule every N hours
   python3 "$BIN" install --interval-hours N --project "$PROJECT_DIR"

   # check / stop / run once
   python3 "$BIN" status    --project "$PROJECT_DIR"
   python3 "$BIN" uninstall --project "$PROJECT_DIR"
   python3 "$BIN" run-now   --project "$PROJECT_DIR"
   ```

3. **Report back** what the script printed — the label, cadence, plist path, and log
   path — and tell the user how to change or stop it (re-run `install
   --interval-hours N` to re-cadence; `uninstall` to stop). On `install`, remind
   them the first pass fires after the interval (RunAtLoad is off, so it won't
   surprise-run the moment it's scheduled); `run-now` triggers one immediately.

## How it runs (so you can explain it)

- A per-repo launchd agent (`~/Library/LaunchAgents/com.speckit.autopilot.<repo>.plist`)
  fires every `StartInterval` seconds and runs `python3 autopilot-run.py <repo>`, which
  invokes `claude -p "/speckit-autopilot-run" --dangerously-skip-permissions` inside
  the repo. The permission bypass is what makes an *unattended* pass possible — the
  session can use git/gh/file tools without a human clicking approve. Flag that to the
  user when they schedule, so it's a conscious choice.
- Runs are **single-flight**: if a pass outlasts the interval, the next tick is
  skipped rather than stacking two autopilots on the same repo.
- Output goes to `~/Library/Logs/speckit-autopilot/<repo>.log` (`status` tails it).
- Passes run on the Claude CLI's OAuth login, which **expires**; once it lapses
  every tick fails. `install`, `status` and each pass's log header print a
  `WARNING` when `claude auth status` (run with the job's own PATH/HOME, not your
  shell's) shows the login ending within 14 days or not logged in at all; under
  3 days the pass also comments once per expiry date on the issue it picked.
  Relay that warning.
- **Long-lived token for unattended jobs.** Run `claude setup-token`, then save
  the token it prints to `~/.config/speckit-squads/claude-oauth-token`
  (`$XDG_CONFIG_HOME/speckit-squads/claude-oauth-token` if that is set) and
  `chmod 600` it. When `CLAUDE_CODE_OAUTH_TOKEN` is unset, `autopilot-run.py`
  reads that file and hands the token to `claude` through its environment. The
  token is never written into the plist (`install` rewrites it), a log line or the
  repo; a group/world-readable file gets a `WARNING` (without the value).

## Stop conditions

- **Not macOS** — launchd is macOS-only; the script exits with a clear message. On
  Linux, a `systemd --user` timer or cron would be the equivalent (not built here).
- **Not a git repo** — the script needs a repo root to label the agent; it refuses
  outside one.
