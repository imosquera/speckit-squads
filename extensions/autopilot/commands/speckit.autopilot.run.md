---
description: "Take the highest-priority eligible open GitHub issue (or a given issue number) from backlog to a reviewed draft PR by driving the full speckit pipeline unattended: pick → worktree → specify → clarify (auto-answered) → plan → tasks → implement → review → draft PR, gating on the project's own checks (typecheck/tests/lint for web, Node or Python; xcodebuild against an iOS Simulator or swift build/test for an iOS/Swift repo; go vet/go test for a Go module), and posting progress to the issue at every stage."
---

# Issue Backlog Autopilot

Take one GitHub issue from the backlog all the way to a reviewed **draft PR**, running
the full speckit pipeline unattended and narrating progress back to the issue so a
human can audit every decision after the fact.

The speckit commands already exist and each does its job well; the value here is the
**orchestration** — picking the right issue, wiring the worktree to the *existing*
issue (not a duplicate), auto-answering clarify instead of blocking on it, driving
every stage in order, recovering from gate failures, and leaving a clean draft PR.
You are the coordinator, not the implementer: prefer invoking the sibling
`/speckit-*` commands over re-deriving their work by hand.

## User Input

```text
$ARGUMENTS
```

Optional. If the input contains an issue number (e.g. `#42` or `42`), extract it as
`N` and work **that** issue instead of auto-picking by rank — but still apply the
eligibility checks in Step 1 (via `preflight-issues.py`) and refuse (explaining why)
if it's already in progress, parked, or already claimed by another autopilot run.
With no input, auto-pick per Step 1 and set `N` to whichever issue the script picks.
This is also how the wrapper (`autopilot-run.py`) hands off: it runs its own
preflight to decide whether to launch at all, then passes the picked issue number as
`$ARGUMENTS` so this run binds to the exact same issue instead of re-picking
independently.

## Operating contract

- **One issue per run.** Pick a single issue, take it to a draft PR, stop. Don't
  batch the backlog in one invocation — each issue is its own worktree, branch, and
  PR, and a human should be able to review them independently.
- **Full autonomy, full audit trail.** Answer clarify questions yourself and fix
  gate/test failures without asking — but write down *what* you decided and *why* as
  issue comments, so nothing is a black box. The right to act autonomously is paid
  for with a legible record.
- **Ceremony is proportional to the change.** A small, unambiguous fix skips
  spec/clarify/plan/tasks and goes straight to implementation — see
  [Step 2.5](#step-25--is-this-small-enough-to-skip-the-ceremony). Review, commit,
  and the draft PR are never skipped; they are the gates the fast path leans on.
- **Stop only on a hard blocker** (see [Stop conditions](#stop-conditions)). A
  wrong-but-recoverable guess is acceptable; a wrong *irreversible* action is not.
- **Unattended, never ask in chat.** Under `SPECKIT_AUTOPILOT_UNATTENDED=1`
  (exported by `autopilot-run.py`; check with
  `echo "${SPECKIT_AUTOPILOT_UNATTENDED:-}"`, where empty, `0`, `false`, `no` and
  `off` mean attended, as in `preflight-issues.py`) nobody reads the chat. Never call
  `AskUserQuestion` and never end the run on a question. Every place that would ask
  routes here, and is handled in one of two ways:
  - **You answer it.** This covers clarify questions (Step 4), the Step 2.5 call,
    hook `prompt:`s (yes), and any question a sibling command puts to the user, such as
    the `claude-ask-questions` preset's clarify picker. Answer it the way the step
    says and record the answer in the issue thread.
  - **The owner has to decide.** Some questions only the owner can answer, such as
    whether user data may go to a third party without consent, spend, or a
    destructive guess ([Stop conditions](#stop-conditions)). Those are parked:
    the options and your recommendation go on the issue through `park-issue.py`, the
    claim comes off, and the run exits cleanly. See
    [Owner decision, unattended](#owner-decision-unattended--park-it-dont-ask).
  An unattended run once asked such a question in chat and stopped. Nobody saw it, and
  the issue stayed claimed until a human read the session log (issue #144).
  Attended runs still ask. The variable is the only signal, so any launcher other
  than `autopilot-run.py` (another scheduler, a CI job, a bare `claude -p`) must
  export `SPECKIT_AUTOPILOT_UNATTENDED=1` itself for this rule to apply.
- **Optional lifecycle hooks run by default — `optional` is not `skip`.** Every
  registered `before_*` / `after_*` hook is part of the pipeline a human-driven run
  would get; `optional: true` in a manifest means "may be declined", not "skip when
  unattended". After each phase's mandatory work, **run the enabled hooks for that
  phase's slot** (auto-commit, issue sync, knowledge-graph and agent-context
  refreshes). Answer any confirmation `prompt:` with **yes**. Skip only when the
  hook's tool is genuinely missing/unauthed or it plainly doesn't apply to this
  project — and when you skip, **say which hook and why**, in the phase's issue
  comment, the same audit-trail discipline as an auto-answered clarify. Invoke a
  hook the way an interactive run would — **its registered command as a slash
  command** (`speckit.foo.bar` → `/speckit-foo-bar`), never reimplementing its work
  by hand and never through a `specify` CLI verb, because there is no hook-dispatch
  verb to reach for. Nothing runs these for you: the core command body *suggests*
  optional hooks and only *directs* mandatory ones, so an optional hook you don't
  invoke simply never happened (issue #45).
  **When the auto-commit hook prints `auto-commit disabled for <event>`** (with or
  without `(no git-config.yml)`), the project keeps auto-commit off and the phase's
  artifacts are still uncommitted. Commit them yourself, once: `git add` the phase's
  own files **by path** and `git commit`. Never `git add -A` or `git add .`, which
  sweeps in the `commit_exclude` paths (`graphify-out/`) and untracked Xcode output
  that the hook would have held out. Don't re-run the hook and don't diagnose
  `git-config.yml`: the message already gives the reason (issue #122).
- **Edit with Edit/Write and read with Read, never a `python3 -` heredoc or
  `sed -n`. Use absolute paths, not a `cd <worktree> &&` prefix.** This holds in
  every step that touches a file — the fast path's direct implementation, Step 7,
  and the gate fixes after it — and goes verbatim into the prompt of any subagent
  you dispatch. A `python3 - <<'PY' … s.replace(old, new) … PY` edit re-sends the
  whole old and new text, and a `str.replace` that matches nothing fails silently:
  the file is unchanged and the step "succeeds", where Edit refuses. Runs were
  making 8–36 such edits and 20–40 `sed -n`/`grep -n` reads per session (issue
  #110). The shell is for *running* things (gates, `git`, `gh`, the scripts this
  file names), not for reading or rewriting source.
- **Tracking pipeline stages with the harness task tools?** `TaskCreate` /
  `TaskUpdate` / `TaskList` are **deferred** — their schemas aren't loaded, so
  calling one cold fails with `InputValidationError` (typed params get sent as
  strings). Before the first call, load them once:
  `ToolSearch` with query `select:TaskCreate,TaskUpdate,TaskList,TaskGet`. And
  `TaskCreate` creates **exactly one** task per call — pass `subject` and
  `description` as top-level strings; there is no `tasks`/`todos` array parameter,
  so loop and call once per stage rather than batching. Prefer prose progress /
  issue comments over a task list if in doubt — the pipeline order here is already
  fixed (Steps 1–9), so a todo list is optional scaffolding, not required.

## Preflight (fail fast, before touching anything)

Confirm the environment can complete the whole run — a pipeline that dies at the PR
step after writing code is worse than one that never starts.

1. **Speckit repo?** `.specify/` exists at the repo root. If not, this isn't a
   speckit project — stop and say so.
2. **`gh` authed?** `gh auth status` succeeds. The pick, the issue comments, and the
   PR all need it.
3. **Clean base.** You're on the repo's default branch (or a clean tree) so the new
   worktree forks from a sane point. Note (don't auto-discard) uncommitted junk.
   The worktree starts from the **fetched** `origin/<base>`, never from a local base
   that has fallen behind it: `create-new-feature.py` fetches and branches from
   `origin/<base>` itself (issue #125). Being behind is fine. Being **diverged** is
   not: if the local base has commits origin lacks *and* origin has commits it lacks,
   stop now, before anything is picked or claimed, and name both counts:
   ```bash
   BASE="$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)"
   [ "$(git symbolic-ref --quiet --short HEAD)" = "$BASE" ] || echo "BASE: HEAD is not on $BASE"
   git fetch --quiet origin "$BASE" && git rev-list --left-right --count "$BASE...origin/$BASE" || echo "BASE: fetch failed"
   # => "<local-only> <origin-only>"; both non-zero = diverged
   ```
   `HEAD is not on <base>` is a stop too: the worktree would fork from that branch,
   and Steps 8–9 rebase onto `origin/<base>`, which would replay its commits into
   the PR. `fetch failed` is not a stop. The script falls back to the local base
   and warns; record that in the Step 2 comment.
   Local-only commits with nothing new on origin are unpushed work. The branch keeps
   them and the script prints a warning. Say so in the Step 2 comment.
4. **Resolve the repo** with `gh repo view --json nameWithOwner` — every `gh` call
   below is scoped to it explicitly, never relying on ambient state.
5. **Scheduled? Suggest it up front** (advisory, non-blocking). Check whether a
   recurring autopilot timer is installed for this repo, and if not, surface the tip
   **right now — before doing any work** — so the user can opt in for future passes.
   On macOS:
   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   SCHED="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/autopilot-schedule.py"
   [ -f "$SCHED" ] && python3 "$SCHED" status --project "$PROJECT_DIR" | head -1
   ```
   If the first line is `NOT SCHEDULED`, say once, then continue with this run:

   > Tip: this repo isn't on an autopilot schedule. Run `/speckit-autopilot-schedule`
   > to have me work the backlog automatically every 2h (configurable, e.g.
   > `/speckit-autopilot-schedule install --interval-hours 4`). Opt-in and easy to
   > stop with `/speckit-autopilot-schedule uninstall`. I'll proceed with this run now.

   If it's already `SCHEDULED`, say nothing. Never schedule it yourself — scheduling
   is always a deliberate user action. (If the script is absent or this isn't macOS,
   skip silently.) The suggestion is a one-time nudge at the start; don't repeat it
   later in the run.
6. **Project type — Go modules, and, for iOS, the toolchain and a simulator.** Every gate in
   Steps 7–8 builds and tests the project, and an unattended run has nobody to open
   Xcode, so decide now, once, which gates this run uses, and reuse that for the
   whole run:
   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   GUARD="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/check-target-repo.py"
   python3 "$GUARD" --repo-root "$PROJECT_DIR" --kind
   # => "KIND: workspace App.xcworkspace" | "KIND: project App.xcodeproj"
   #    | "KIND: package Package.swift"   | "KIND: go backend/go.mod" (one per module)
   #    | "KIND: none" (exit 1)
   ```
   A mixed repo prints one line per stack — the iOS line (at most one), then a
   `KIND: go` line per Go module — and **every stack's gates run, each on its own
   part**. The web / Node / Python gates still run on whatever part of the repo
   carries its own `package.json`/`pyproject.toml` (a TypeScript web app beside a Go
   backend), whatever the `KIND` lines say.
   - **No iOS line** (`KIND: none`, or only `KIND: go` lines) — first check for an
     iOS project generator (`project.yml` → `xcodegen generate`, `Project.swift` →
     `tuist generate`) and re-run `--kind` after generating; a Go module beside an
     XcodeGen app must not hide the app's gates. If there is still no iOS target, this is a **web / Node /
     Python** project: nothing more to resolve here — Steps 7–8 use its
     typecheck/tests/lint gates, and none of the iOS-only rules below apply. (The
     non-zero exit is just the "no iOS target or Go module" answer, not a failure.)
   - `KIND: go <dir>/go.mod` is a **Go module**: its gate is
     `go vet ./... && go test ./...` run in `<dir>` (plain, no `-race`), once per
     module line. A line ending in `GOWORK=off` is a module under a `go.work` that
     does not `use` it: prefix both commands with `GOWORK=off`, or `./...` fails in
     workspace mode before any code is checked. Check `go version` now; no `go` on `PATH` is a **Missing
     capability** stop. The project's own test entry point — a `test` target in
     the `Makefile`, a `package.json` script, a command the constitution or
     `CLAUDE.md` names — replaces the `go test ./...` half only if it runs
     `go test` (read it and the wrapper it calls); `go vet ./...` stays. Record
     each module and its test command in the Step 3 comment.
   - The iOS `KIND`s (`workspace` / `project` / `package`) are an **iOS/Swift**
     project. Resolve the Simulator destination:
     ```bash
     SIM="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/sim-destination.py"
     xcodebuild -version && DEST="$(python3 "$SIM")" && echo "$DEST"
     # => "platform=iOS Simulator,id=<udid>"   (device + runtime on stderr)
     ```
     - **The project's own test entry point, with exactly one destination.** An
       entry point — a `test` script in `package.json` (`bun run test` /
       `npm test`), a `Makefile` target, a fastlane lane, or a command the
       constitution or `CLAUDE.md` names — is the iOS test gate only if it drives
       `xcodebuild test` or `swift test` (read it and the wrapper it calls): a
       `jest`/`vitest` script in a React Native or Capacitor repo is a JS gate on
       top, not the iOS one. It replaces only the raw `xcodebuild test` line, never
       the build gate, and `xcodebuild` must end up with **exactly one**
       `-destination`:
       - it pins one (visible in it, or `sim-destination.py` warns on stderr) → run
         it **as is**. Appending `$DEST` makes two, and `xcodebuild` reports "No
         tests executed" — not a broken toolchain (issue #139).
         `SPECKIT_AUTOPILOT_SIM_DESTINATION` does not change its device then.
       - it pins none but takes one (forwards argv, as in `xcodebuild test "$@"`;
         a make variable, `make test DESTINATION="$DEST"`; an env var it reads) →
         pass `$DEST` that way.
       - it takes none → don't use it as the test gate; use the raw line.
       A `swift test` entry point needs no destination. Record the entry point and
       how it gets its destination (or "none — raw xcodebuild") in the Step 3
       comment.
     - `workspace` / `project` → needs `xcodebuild` (full Xcode, not just the Command
       Line Tools) **and** a destination. For the scheme, take the one the project
       documents (constitution, `CLAUDE.md`, a `Makefile`/fastlane lane); otherwise
       run `xcodebuild -list -json -workspace …` (or `-project …`) and pick the app
       scheme named after the project, never a test-only or Pods scheme. Record the
       scheme, `KIND` and destination in the Step 3 comment so every later gate is
       reproducible.
     - `package` (a pure Swift package) → `swift build` / `swift test` need no
       simulator, unless the package only builds for iOS (`platforms: [.iOS…]` and
       UIKit imports), in which case treat it like a project: `xcodebuild -scheme
       <package> -destination "$DEST"` works on a package directory too.
     - `sim-destination.py` exits 1 when no iOS runtime is installed (or `simctl` is
       missing because only the Command Line Tools are selected) — a **Missing
       capability** stop: installing a runtime is interactive. Nothing is picked or
       claimed yet, so there is nothing to park; stop and name what is missing. Set
       `SPECKIT_AUTOPILOT_SIM_DESTINATION` (any `-destination` string) to pin a
       device instead of the auto-pick (booted iPhone, else an iPhone on the newest
       iOS runtime).
7. **PyYAML for `/speckit-plan`.** Core's `setup-plan` composes the preset plan
   templates with Python + PyYAML. Without it, the plan dies with `PyYAML is required
   to resolve preset template composition`, and copying the template by hand drops
   every plan-phase preset without a word (issue #129). This check picks the
   interpreter the way core does: the override only if it is Python 3 with PyYAML,
   otherwise the first Python 3 of `python3`/`python`:
   ```bash
   V3='import sys; raise SystemExit(sys.version_info.major != 3)'
   v3() { [ -n "$1" ] && command -v "$1" >/dev/null && "$1" -c "$V3" 2>/dev/null; }
   PY="${SPECKIT_PYTHON_EXECUTABLE:-${SPECKIT_PYTHON:-}}"
   v3 "$PY" && "$PY" -c 'import yaml' 2>/dev/null || { PY=; for p in python3 python; do v3 "$p" && PY=$p && break; done; }
   [ -n "$PY" ] && "$PY" -c 'import yaml' 2>/dev/null && echo "PyYAML: ok ($PY)" || echo "PyYAML: MISSING"
   ```
   `PyYAML: MISSING` is a **Missing capability** stop, made before anything is picked or
   claimed. Name the fix: `python3 -m pip install pyyaml`, or point
   `SPECKIT_PYTHON_EXECUTABLE` at a Python that has it. Never work around it
   mid-plan.
8. **Is the installed copy behind its source?** (advisory, non-blocking — issue #146).
   Every extension and preset here is a copy, stamped by the source's `install.py`
   with the commit it came from. A copy that is behind keeps hitting bugs already
   fixed upstream:
   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   STAMP_CHECK="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/install-stamp.py"
   [ -f "$STAMP_CHECK" ] && python3 "$STAMP_CHECK" "$PROJECT_DIR"
   ```
   The comparison is against the source's default branch (as last fetched), not
   whatever branch its checkout is on. On `INSTALL: behind`, say it **once**, now, in
   this session's output: quote the `update:` command and the `changes since install`
   list as printed. In the Step 2 issue comment put **only** the `summary:` line. It
   has no paths: the `update:` line carries local paths, with the username in them,
   and never goes to GitHub. Then go on with this run. Never run the update yourself:
   it rewrites `.specify/` under the run. `INSTALL: current` or `INSTALL: unknown`
   (no stamp, source not on this machine, commit not found): say nothing. The
   script always exits 0, so this step can never stop the run.

## Step 1 — Pick the highest-ranked eligible issue (or validate the given one)

"Eligible" = open, not already in progress, not parked, not already claimed by
another autopilot run. Among the eligible, the pick is the **highest-ranked**, not
the oldest: `preflight-issues.py` orders candidates by **priority label** (`p0` <
`p1` < `p2` < `p3`, with an unlabelled issue treated as `p2`), then **bugs before
features** within a tier, then oldest `createdAt` as the final tiebreak. A backlog
with no triage labels therefore behaves exactly as it used to — oldest-first —
while a labelled one drains in the order a human actually asked for. `/speckit-git-issue`
is what applies those labels; the picker only reads them.

Compute it deterministically via the script, then show your pick before proceeding.
The `PICK:` line carries the winning rank in brackets (e.g. `[p0, bug]`) — quote it
when you report the pick, so the log says why this issue beat the others.

**Fetch to a file, via the shared script — never pipe `gh` into a stdin-heredoc
script.** The tempting one-liner
`gh issue list --json … | python3 - <<'PY' … json.load(sys.stdin) … PY` **always
fails** with `JSONDecodeError: Expecting value: line 1 column 1 (char 0)`.
`python3 -` reads its *program* from stdin, and the heredoc `<<'PY'` binds stdin to
the heredoc text — that redirect wins over the pipe, so `gh`'s JSON never reaches
Python and `json.load(sys.stdin)` reads an empty stream. You cannot route both the
script *and* the data through one stdin. `fetch-open-issues.py` sidesteps this by
landing the data in a file first (sorted oldest-first — the ranking above reorders
it, and this sort is what makes age the stable final tiebreak — with `labels` and
`body` included for the ranking and the empty-body check), so every reader — this skill or `preflight-issues.py`
directly — takes a **file path**, never stdin:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
FETCH_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/fetch-open-issues.py"
python3 "$FETCH_SCRIPT" /tmp/autopilot_issues.json
```

**Run the shared eligibility script for BOTH paths — never restate the rules
inline.** `preflight-issues.py` is the single source of truth for what counts as
eligible (block labels — including `autopilot:claimed` — empty body, and an
existing branch/worktree/PR). An inline reimplementation of this list has drifted
from the script before (the explicit-issue path once omitted `autopilot:claimed`,
which is exactly how two runs collided on the same issue — see issue #19). Always
`exec` the script instead:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PREFLIGHT_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/preflight-issues.py"

# With an explicit issue number in $ARGUMENTS, validate THAT issue only:
python3 "$PREFLIGHT_SCRIPT" /tmp/autopilot_issues.json "$N" --cross-repo
# => "PICK: #42 \"Fix the thing\" (explicit)"  or  "SKIP: #42 <reason>"

# With no input, auto-pick the highest-ranked eligible issue:
python3 "$PREFLIGHT_SCRIPT" /tmp/autopilot_issues.json --cross-repo
# => "PICK: #42 \"Fix the thing\" [p0, bug] (7 open — 2 parked, 1 in-progress)"  or  "SKIP: ..."
# Either PICK may be followed by "PRIOR: 42 <url> closed-unmerged head=<branch>: <note>" lines.
```

**Always pass `--cross-repo`.** The rest of the eligibility check only sees *this*
repo, so an issue whose fix already shipped as a PR **somewhere else** looks
perfectly fresh. That is not hypothetical: on 2026-08-20 one issue was picked and
claimed by three separate runs after the first had already delivered it in another
repo — one of them starting 35 seconds after the delivering run finished (issue
#34). `--cross-repo` scans the issue's own thread for PR links, resolves them with
`gh pr view --repo`, and turns that into `SKIP: #N delivered — <url> (<state>)`.

A `SKIP:` result on the explicit-issue path means **stop immediately** — do not
create a spec, branch, worktree, or commit. Report the exact SKIP reason to the
user (e.g. "already claimed by another autopilot run" or "already in progress on
branch 082-…") before ending the session. `SKIP: #N blocked — <reason>` is the
durable case: a previous run hit a hard blocker and parked the issue (see
[Stop conditions](#stop-conditions)). The script reads that reason back out of the
issue thread, so **relay it verbatim** — a human who deliberately typed
`/speckit-autopilot-run N` is asking "why not?", and the answer is right there.
Do not clear `autopilot:blocked` to force a retry; clearing it is a human's call
once the underlying blocker is actually fixed. A `SKIP:` result on the auto-pick path
means the whole backlog is unworkable right now — say so and stop; that's success,
not failure, unless the script reported a hard failure (couldn't parse issues),
which is a Stop condition.

`STALE: #N <branch> — <evidence>` is the one verdict that is **not** a refusal. It
appears only on the explicit-issue path in an attended session, and it means: a
branch or worktree for `#N` exists, but the evidence says nothing is working on it
(clean tree, last commit older than the live window, no open PR). The two lines
after it are the choice, verbatim from the script:

```
STALE: #237 237-contacts — commit abc1234, clean, last commit 3d ago, 4/12 tasks done, no open PR
RESUME: 237 237-contacts /path/to/worktree
CLEAN: 237 git worktree remove /path/to/worktree && git branch -D 237-contacts
```

Relay all three to the operator and **ask which** — resuming someone's abandoned
half-finished worktree and deleting it are both irreversible-ish, and the operator
is the one who knows whether that spec was theirs. Never pick for them. Before
issue #60 this same situation printed `SKIP: #237 in-progress:237-contacts` and
nothing else, so an operator who had *just* created that worktree in the previous
session was refused with nothing to act on, seven times in fifty days. Under
`autopilot-run.py` the verdict never appears — the wrapper exports
`SPECKIT_AUTOPILOT_UNATTENDED=1` and the hard `SKIP:` stands, because there is
nobody to answer and a live sibling run must never be reaped.

`SKIP: #N delivered — <url> (<state>)` needs one extra write before you stop.
Preflight only *reads*; without a durable mark the next tick re-derives the same
answer and the issue keeps cycling — the exact re-pick loop `autopilot:blocked`
was introduced to end (issue #32). Park it with the delivering PR as the reason,
then stop:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PARK_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/park-issue.py"
python3 "$PARK_SCRIPT" "$N" \
  "delivered by <PR-URL> (<state>) — close this issue, or clear the autopilot:blocked label if that PR does not resolve it" \
  --title "✅ **Already delivered**"
```

Do **not** close the issue yourself: a linked PR is strong evidence, not proof, and
whether it truly resolves the issue is a human's call. Parking stops the waste;
closing is theirs.

`autopilot-run.py` parks deliveries it finds in its own launch preflight, using the
same script — it exits before this skill ever starts, so it cannot delegate the
write here (and a delivered issue does not stop preflight's scan, so it can also
surface one while still picking a different issue). Parking is idempotent: an issue
that already carries `autopilot:blocked` is left alone rather than re-commented.

**`PRIOR:` lines after a `PICK:` are earlier attempts — read them before you design
anything.** A closed, unmerged PR linked to the issue — by URL in its thread, or by
`Closes #N` in the PR body — never blocks the pick, but `--cross-repo` lists each one
after the verdict with its closing note: the comment it was closed with (bot
comments and `<!-- … -->` markup skipped), at most 400 characters:

```
PICK: #42 "Speed up search" (explicit)
PRIOR: 42 https://github.com/o/r/pull/9 closed-unmerged head=042-cache-results: Measured: p95 unchanged, closing.
```

The issue body may still prescribe the very approach a prior PR tried: in issue #140
a run re-implemented a fix that had been measured and closed as not helping, and
re-pushed its old branch name. **When a note ends in `…` or reads `no closing
comment`, read the PR itself** (`gh pr view <url> --comments`) before deciding
anything. `PRIOR: <n> unknown — …` means the closing-PR lookup failed or was capped:
the list may be incomplete, so check `gh pr list --state closed --search "<n>"` by
hand. Carry every `PRIOR:` line into Step 2's first comment, Step 3's specify input,
and the plan (Step 5) or the fast-path comment (Step 2.5), and say there **why this
attempt differs**. A PR closed for process reasons — no stated reason, stale,
conflicts, superseded — is no verdict on its approach: proceed, and record "prior
PR closed without a stated reason". Only when the PR's own note or thread shows the
approach was **tried and rejected, or measured failing**, and this attempt would
repeat it, does the issue need a human rather than another run — a *Durable* stop
(see [Stop conditions](#stop-conditions)). No `PRIOR:` lines → nothing to do.

`gh issue list` already excludes PRs, so you won't accidentally grab one.

**Report the pick** to the user in one line (number, title, why it was chosen over
older ones that were skipped, and any `PRIOR:` PRs) before you start building.

## Step 1.5 — Confirm the fix belongs in THIS repo

**An autopilot run is bound to exactly one repository and one checkout.**
`autopilot-schedule.py` writes the repo root into the launchd plist (one plist per
checkout, labelled `com.speckit.autopilot.<repo-slug>`), and `fetch-open-issues.py`
reads issues only from that repo's own `gh issue list`. The work must land there
too — this run may not open a PR against a different repository.

Nothing used to check that. lead-drop#182 asked for a change to a file that resolved
into a *different* repo; autopilot did the work and opened the PR over there, while
the issue it "finished" stayed open. That is what then let three later runs pick the
same issue up again (issue #34). The pre-existing "fix target outside any git repo"
stop condition did not catch it, because that target was inside a perfectly good
repo — just not ours.

**This runs before the claim, not after it.** It used to sit after Step 1's claim
block, so a run that discovered the target was undeliverable had already written
`autopilot:claimed` onto an issue in a shared backlog and had to unwind it — the
recovery was correct but the claim should never have existed (issue #48). The guard
is read-only and takes a second; the claim is a write other runs can see, so the
cheap deterministic check goes first.

Putting a read-only step ahead of the claim does widen the unclaimed window, and
`gh issue edit --add-label` is not a compare-and-swap, so two runs that pass Step 1
together could both reach the claim (PR #98 review). The window is closed where it
can actually be closed — **after** the write, not by ordering: the claim block below
compares the issue's `labeled` timeline event before and against after its own edit,
and a run whose edit produced no new event is looking at somebody else's claim and
yields. That check works at any ordering, which is why the ordering can stay the one
that never claims an undeliverable issue. Underneath it, `autopilot-run.py`'s
single-flight lock still serializes this machine's ticks and Step 2.0's liveness
re-check still catches a sibling that got as far as a branch or worktree.

So, before the claim — and before any spec, branch, or worktree: read the issue and
list every file path it asks you to change or create, then hand them all to the
guard in one call:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
GUARD="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/check-target-repo.py"
python3 "$GUARD" path/to/one.py ~/some/other/file.ts
# => "INSIDE: … → <repo>"   per target, then (iOS/Go repos only) "KIND: …", then
#    "OK: 2 target(s) inside <repo>"          (exit 0 — proceed)
#    "BLOCKED: 1 of 2 target(s) not in <repo>" (exit 1 — stop, see below)
```

It resolves `~` and symlinks, and for a file that does not exist yet it uses the
deepest existing ancestor — the directory the file would be created in. Repo
identity is the git **common dir**, not the worktree toplevel, so a path inside this
feature's worktree correctly reads as INSIDE rather than foreign.

Pass paths you are reasonably confident about. If the issue names no file at all,
skip the guard rather than inventing targets — the check is a scope guard, not a
substitute for reading the issue.

**On a non-zero exit, stop.** This is a *Durable* stop: park the issue, exactly as
[Stop conditions](#stop-conditions) prescribes. There is no claim to release yet —
that is the point of running the guard here.

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PARK_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/park-issue.py"
python3 "$PARK_SCRIPT" "$N" \
  "fix target <path> lives in <other-repo>; this autopilot run is bound to <this-repo> — move the issue to that repo, or clear autopilot:blocked if it can be fixed here" \
  --title "📍 **Wrong repository**"
```

Say plainly in the final report which repo the fix belongs in, so a human can move
the issue rather than guess why it was parked.

### Claim it — right after the locality guard, before anything else

The moment the guard above says the fix belongs here, claim the issue — **before**
doing anything else (before Step 2's worktree work, before writing any file). The
locality guard is the only thing that precedes the claim, and it precedes it because
it is read-only, deterministic, and can rule the issue out entirely (issue #48);
everything else waits, and the read-after-write check below is what keeps that
ordering safe rather than merely cheap. This is the one and
only place that applies the `autopilot:claimed` label — the wrapper script
(`autopilot-run.py`) no longer claims on your behalf; it only decides whether to
launch you and which issue to hand you. That split matters: if the wrapper claimed
*and* the skill claimed, a session could see its own wrapper-applied claim during
its eligibility check and mistake it for a competing run (the "self-starve" bug).
Because claiming now happens exactly once, per run, inside the skill, that
confusion can't happen — you always know the claim on your picked issue is yours.

**Claim with the script — never hand-roll the label write.** `claim-issue.py` is
the one writer of `autopilot:claimed`, and it verifies the claim is yours: adding a
label that is already there is a silent no-op, so a successful `gh issue edit`
proves nothing on its own. GitHub records a `labeled` timeline event only when the
label was actually *added*, so the script reads the newest one before and after its
edit: if it did not change, your add was the no-op and the standing claim belongs
to another run:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
CLAIM_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/claim-issue.py"
python3 "$CLAIM_SCRIPT" "$N"
# => "CLAIMED: #42"  (exit 0 — the claim is yours)
#    "YIELD: #42 was already claimed by another run at <time> by <login> — yielding"  (exit 1)
#    "FAILED: claim failed on #42 — stopping rather than risk a collision"  (exit 1)
#    usage error (bad or missing issue number)  (exit 2)
```

Only `CLAIMED:` means proceed; on `YIELD:`, `FAILED:` or exit 2 stop and report
the line.
Two rules make that check safe to act on. **When you yield, do not remove the
label** — it is the other run's claim, and the cleanup snippets below apply only to
a claim you won. Leave it after `FAILED:` too: a request that timed out may still
have applied the label, but whether it did, and for whom, is unknown, and a stale
claim costs a human one label removal where stripping another run's claim causes
a double run. And when the timeline is
unreadable (the call failed, no network, a token without the scope), the script
**proceeds** and says so (`CLAIMED: #42 — timeline unreadable, race check
skipped`): the verification is an added layer, and losing it leaves you exactly
where every run stood before it existed, not somewhere worse.

Labeling still isn't a distributed lock, so treat the whole thing as
defense-in-depth: the local single-flight lock in `autopilot-run.py` serializes
same-machine ticks, the label plus this read-after-write serializes
cross-machine/manual runs, and Step 2's fresh liveness re-check catches whatever
gets past both. Remember to
**remove this label on every exit path** — success (end of Step 9) or any Stop
condition (see [Stop conditions](#stop-conditions)):

```bash
gh issue edit "$N" --remove-label "autopilot:claimed" 2>/dev/null || true
```

## Step 2 — Bind a worktree to the EXISTING issue (avoid the duplicate-issue trap)

This is the sharpest edge. `/speckit-git-feature` is built to **create a new** stub
issue and number the branch to it. Here the issue already exists, so you must bypass
that and bind to issue `#N` instead — otherwise you get a duplicate issue and
mismatched numbering.

0. **Re-check for a competing branch/worktree/PR right before creating anything.**
   Step 1's check happened moments ago; re-run it once more to shrink the race
   window as close to zero as the claim label allows. Use `--worktree-check`, NOT
   a full re-run of Step 1's eligibility script against the issue list — by now
   you've already added `autopilot:claimed` to `#N` yourself, so re-running the
   label-aware check would see your own claim and incorrectly report a collision
   with yourself on every single run. `--worktree-check` only looks at
   branches/worktrees/PRs, never labels, so it can't trip on your own claim:
   ```bash
   python3 "$PREFLIGHT_SCRIPT" --worktree-check "$N"
   ```
   **Only `CLEAR` means proceed.** Anything else — `LIVE:` or `STALE:` — is a
   collision: a branch, worktree, or PR for `#N` now exists that did not exist a
   moment ago, so a sibling run created it in the interim. Stop and report it, same
   as a Step 1 SKIP, and remove your own claim first (see the cleanup snippet
   above). There is no automatic resume path in this skill; an existing branch or
   worktree for `#N` is never something to pick back up here (that ambiguity — an
   empty just-created worktree mistaken for an abandoned one — is exactly how two
   runs collided on issue #150; see issue #19).

   The verdict now carries its evidence (`STALE: 237-contacts — commit abc1234,
   clean, last commit 3d ago, no open PR`), and issue #60 is why: quote it in the
   report so the human deciding whether to clean the leftover up has the facts
   without re-deriving them. `STALE` here still does **not** license you to reap it
   — a thing that appeared in the seconds since Step 1 is far more likely to be a
   sibling that has not committed yet than genuine abandonment, and the classifier
   resolves every unknown toward `LIVE` precisely because reaping is the
   unrecoverable direction.
1. Derive a slug from the issue title (kebab-case, trimmed) and the branch name
   `NNN-slug`, zero-padded to the repo's convention (e.g. `082-signup-thankyou`).
   **The name must be unused.** Reusing a closed PR's branch re-pushes onto the dead
   attempt (issue #140), and `create-pr.py`'s `gh pr view <branch>` then resolves
   the old CLOSED PR, prints `[OK] PR already exists`, and opens nothing. A name is
   taken when it equals any `PRIOR:` line's `head=`, or either of these finds it:
   ```bash
   [ "$(gh pr list --head "$NAME" --state all --json number --jq length)" != 0 ]  # any PR, any state
   git ls-remote --exit-code --heads origin "$NAME" >/dev/null                  # remote branch exists
   ```
   If taken, append `-2`, then `-3`, … and use the first suffix none of the three
   checks takes. `GIT_BRANCH_NAME` is used verbatim, so this is the only place the
   suffix can go.
2. Create the branch + worktree **without** creating an issue, and bind it to `#N`
   in the same call. `GIT_BRANCH_NAME` makes `/speckit-git-feature` skip issue
   creation (per its own contract); `--source-issue` tells it which existing issue
   to link, so it writes `.specify/feature.json` itself:
   ```bash
   GIT_BRANCH_NAME="NNN-slug" <run /speckit-git-feature --source-issue "$N">
   ```
   (Or use `/speckit-git-worktree` if a suitable branch already exists.)

   Confirm the linkage landed before moving on — one read, no repair:
   ```bash
   cat "<absolute path to the new worktree>/.specify/feature.json"   # source_issue must be N
   ```
3. **If that file is missing or names a different issue** — the installed `git`
   extension predates `--source-issue` (issue #44), or the worktree came from
   `/speckit-git-worktree` — bind it explicitly:
   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   BIND_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/bind-feature-issue.py"
   python3 "$BIND_SCRIPT" "$N" "<absolute path to the new worktree>"
   ```
   Do **not** write the file by hand. Both that script and `--source-issue` go
   through the git extension's shared writer, `spec_kit_write_feature_json()`,
   which does two things a raw `printf > .specify/feature.json` does not: it
   gitignores the file, and it `git rm --cached`s it in a project whose older
   layout still tracks it. Writing it raw leaves a *tracked* `feature.json`, which
   the next worktree cut from this branch then inherits — reviving the
   stale-inheritance bug of issue #33 on the one path that runs unattended
   (issue #21).

   `source_issue` is the only key you ever write or read here. The file also
   carries a `feature_directory` written once by `create-new-feature.py` purely
   for core Spec Kit's own `get_feature_paths()` — leave it alone, and never
   resolve a path from it. Never add `branch_name`, `feature_num`, or
   `worktree_path`: every part of a feature's identity is derived from git at
   read time precisely so it cannot go stale, and recording paths in this file is
   what used to point `/speckit-git-clean` and `/speckit-git-pr` at the previous
   feature (issue #33).
4. **`cd` into the worktree** and run everything below from there. Speckit resolves
   paths from the worktree root; running from the main checkout drifts the cwd and
   breaks the `.specify/` scripts.
5. **Label the session.** Set a best-effort terminal-tab title for the running
   session so it's identifiable at a glance:
   ```bash
   printf '\033]0;autopilot #%s: %s\007' "$N" "<short issue title>"
   ```
   This sets the *terminal tab* only — Claude's own session title can't be renamed
   mid-run. Durable naming comes from the `session-title.py` SessionStart hook
   (see the extension README): any session you open or **resume inside this
   worktree** is auto-titled `#N: <issue title>`.
6. **Post the first progress comment** on the issue: "🤖 Autopilot picked this up —
   worktree `NNN-slug` created. Starting spec." With `PRIOR:` lines, add a
   **Prior attempts** list: each PR URL and its one-line closing note.

## Step 2.5 — Is this small enough to skip the ceremony?

**First, read any owner decision an earlier run parked.** If the thread has an
`AUTOPILOT-BLOCKED: owner decision:` comment, print the newest one and everything
after it:

```bash
gh issue view "$N" --json comments --jq '.comments
  | (map(.body | test("AUTOPILOT-BLOCKED: owner decision:")) | rindex(true)) as $i
  | if $i == null then empty else .[$i:][] | "--- \(.createdAt)\n\(.body)" end'
```

Empty output means there is no earlier decision; go on. Otherwise a human reply
after the park comment (not one of autopilot's own `🤖` or park comments) is a
**binding answer**. Apply it in every step it touches. Add it, with the park
comment, to the Jev `--issue` file below. Cite it in Step 4's Clarifications comment
(or in the fast-path decision comment) as `Q → A — owner, <comment date>`. If there
is no reply, don't re-derive the question: park again with the same reason, as in
[Owner decision, unattended](#owner-decision-unattended--park-it-dont-ask), and stop.

**A one-line fix does not need a spec, a plan, and a task list.** Producing four
documents for a three-line change is the ceremony costing more than the work, and
it buries the actual diff in a review. Decide once, here, before Step 3.

**Take the fast path only when every one of these holds** — read the code first;
this is a judgement about the change, not about the issue's word count:

- one behaviour changes, in roughly **1–3 files** and on the order of **50 lines**
- **nothing structural**: no new dependency, no schema/API/interface change, no
  migration, no new user-facing surface, no rename with a blast radius. On an iOS
  project that also means: no new SPM package or framework, no SwiftData/Core Data
  model migration, no new entitlement, capability, `Info.plist` usage string or
  privacy-manifest entry, no new screen, and no rename that moves files (a Swift
  rename also touches the `.pbxproj`)
- **no real ambiguity** — after reading the code you know exactly what to change;
  there is nothing a `/speckit-clarify` round would have asked
- the issue is not labelled `epic`

Any doubt on any bullet → **full pipeline**, Steps 3–7 as written. The fast path is
for changes that are obviously small, not for changes you hope are small.

**Ask Jev for the call, after the hard rules.** An `epic` label is full pipeline
without asking. Otherwise, once you have read the code, write the issue body and
your planned change (files, rough line count, what changes) to files and run:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
gh issue view "$N" --json title,body --jq '"# " + .title + "\n\n" + .body' > /tmp/autopilot_issue_$N.md
# /tmp/autopilot_change_$N.md: your planned change, written before this call
python3 "$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/jev.py" fast-path \
  --issue /tmp/autopilot_issue_$N.md --change /tmp/autopilot_change_$N.md; echo "exit=$?"
```

Exit 0 → act on `decision`: `fast_path` or `full_pipeline`. Exit 3 → decide by the
bullets above exactly as without Jev. Either way keep the JSON's `record` for the
decision comment. Jev never overrides a hard rule: `epic` stays full pipeline, and
step 4's bail-out below still applies to a Jev-chosen fast path.

**On the fast path:**

1. **Skip Steps 3–6 entirely** — no `spec.md`, `plan.md`, `tasks.md`, no clarify.
   `create-pr.py` falls back to the branch name when there is no spec, so nothing
   downstream breaks.
2. **Post the decision** as the issue comment for this phase: "🤖 Fast path — small
   change (<what changes, which files>); skipping spec/plan/tasks. Jev: `<record>`."
   With `PRIOR:` lines, add "Prior attempts: <PR> — <why this change differs>".
   That comment is the record a reviewer checks the call against. A full-pipeline
   call puts the same `Jev: <record>` line in Step 3's first progress comment.
3. **Implement directly** in the worktree, then rejoin at **Step 8 — Review**. If the
   change builds on another open issue's work, run
   [the dependency check](#builds-on-another-open-issue-its-work-must-be-merged-first)
   first.
   Review, commit, and the draft PR are **not** optional on this path: they are the
   only gates left.
4. **Bail out to the full pipeline the moment the change stops being small.** If the
   edit spreads past the bullets above, say so in a comment, run `/speckit-specify`
   from where you are, and continue with Steps 3–7. Discovering the change was
   bigger than it looked is the expected failure mode, not a stop condition.

## Step 3 — Specify

Run `/speckit-specify` with the **issue body as the input** so the spec is grounded in
what was actually asked, followed by Step 1's `PRIOR:` lines (if any) under a
"Prior attempts (closed, unmerged)" heading, so the spec does not prescribe a fix
already shown not to work. Let it write `spec.md` and sync the issue. If the body is
thin, enrich the spec from the title + any linked context, but don't invent scope the
issue didn't imply.

Then run the `after_specify` hooks — all of them, per the Operating contract's
lifecycle-hook policy, not just the non-optional ones:

- **`speckit.git.issue`** (non-optional) — syncs the rendered spec back into the
  linked GitHub issue. It never layer-splits an `autopilot:claimed` issue, since this
  run delivers the whole issue in one PR. A `full_stack` verdict goes in this phase's
  comment, not into children or an `epic` label (issue #126).
- **`speckit.git.commit`** (optional, prompts) — answer **yes**; the spec belongs on
  the branch before clarify starts editing it.
- **Knowledge-graph refresh** — only if this project keeps a graph (a
  `graphify-out/` directory in the worktree), refresh it with the Claude
  `/graphify` skill. `graphify` on `PATH` alone is not a reason. It is not a
  `specify` subcommand.
- **Agent-context refresh** (optional) — the core `agent-context` extension's
  `speckit.agent-context.update`, invoked as the slash command
  **`/speckit-agent-context-update`**, so Steps 5–8 plan against the new spec instead
  of stale context. If the project doesn't have that extension, look for an
  `update-agent-context` script under `.specify/scripts/bash/` instead.

**Nothing fires these on its own — `auto_execute_hooks` is not a runtime.** There is
no hook executor anywhere in the `specify` CLI; the dispatcher is the core
`/speckit-specify` command body, and it dispatches *by prose addressed to you*. For a
**mandatory** hook it emits an `EXECUTE_COMMAND:` block you are told to act on; for an
**optional** hook it emits only ``To execute: `/{command}` `` — a suggestion with no
directive behind it. `settings.auto_execute_hooks: true` does not change that. So the
two hooks that need you most — the graphify and agent-context refreshes, both
`optional: true` — are precisely the two that never run unless you run them (issue
#45: silent no-ops across five features in `imosquera/enroute`).

**Invoke them as slash commands, never as a CLI verb.** `specify` has no
hook-dispatch surface at all: no `hook`, no `hooks`, and `specify event run` is the
native-harness event bridge, not this. A line like `specify hook run
speckit.agent-context.update` is an invention, and its usage error (`No such command
'hook'`) is easy to pipe away and read as success. `ls .specify/extensions/*/commands/`
lists the real command ids; a hook whose command is `speckit.foo.bar` is run as
`/speckit-foo-bar`.

Then **verify each one landed**, and treat a non-zero exit as a failure rather than
noise: `git log -1` for the commit, the issue body for the sync, `graphify-out/`'s
mtime for the graph, the agent-context file's diff for the refresh. If one is missing,
run it; if it genuinely can't run, name which and why in the Step 3 progress comment.
A hook that reported nothing is a hook that did nothing.

## Step 4 — Clarify (you answer the questions)

Run `/speckit-clarify`. It will surface `[NEEDS CLARIFICATION]` questions. **You answer
them** — that's the whole point of autopilot — using, in order of preference:

1. **The issue + repo context** — the answer is often already implied by the issue,
   the existing code, the constitution, or prior decisions. Read before guessing.
2. **Best-practice research** — for genuinely open questions (auth model, retry
   semantics, rate limits, accessibility, legal like CAN-SPAM/GDPR — and on an iOS
   project the App Store Review Guidelines, App Tracking Transparency,
   privacy-manifest requirements, the Human Interface Guidelines), do a quick web
   search — for iOS, Apple's developer documentation first — and pick the
   well-supported default. Cite the basis briefly.
3. **The conservative, reversible default** — when still unsure, choose the option
   that's easiest to change later and hardest to get catastrophically wrong.

**Record every answer as an issue comment** before applying it — a compact
"Clarifications (auto-answered)" list of `Q → A — because …`. This is the audit trail
that makes unattended clarify trustworthy. Then apply the answers to the spec exactly
as `/speckit-clarify` would (Clarifications session block + the affected FRs / edge
cases).

If a question is **irreducibly ambiguous AND a wrong guess is irreversible** (e.g.
"delete which production dataset?"), or **only the owner may answer it**, that's a
hard blocker — see Stop conditions. Unattended, it is parked with its options, never
asked in chat. An owner answer Step 2.5 found in the thread is not a question any
more: apply it and cite it.

## Step 4.5 — `tooling` / `p3` skip plan and tasks

```bash
gh issue view "$N" --json labels --jq '[.labels[].name] | any(. == "tooling" or . == "p3")'
```

`true` → **skip Steps 5–7**: do not run `/speckit-plan`, `/speckit-tasks` or
`/speckit-implement` (implement's prerequisite check hard-requires `plan.md` and
`tasks.md`). If `spec.md` builds on another open issue's work, run
[the dependency check](#builds-on-another-open-issue-its-work-must-be-merged-first)
first. Implement directly against `spec.md` in the worktree, then apply Step 7's
bullets (gates green, progress comment, `after_implement` hooks) and rejoin at Step 8.
Say "`tooling`/`p3`: skipping plan and tasks" in the progress comment.

`false` → Step 5 as written.

## Step 5 — Plan

Run `/speckit-plan`. It gates on the Constitution Check. To avoid the known
validate-loop, author the Constitution Check right the first time:

- **One quote per physical line** — the validator's quote regex can't match across a
  line-wrap, so a wrapped quote silently fails.
- **Never write a principle's key token in prose before its heading** — the section
  extractor grabs the first occurrence of the token, so "Principle IX" above the
  `### IX` heading hijacks the section → "NO VERDICT".
- **Bare verdict tokens** — `PASS` / `VIOLATES` / `N/A` with no trailing punctuation
  (`**VIOLATES.**` fails; `**VIOLATES**` passes).

**With `PRIOR:` lines from Step 1, `plan.md` gets a short `## Prior attempts`
section**: one bullet per closed PR (URL, what it tried, its closing note) and what
this plan does differently. It is outside the Constitution Check, so it cannot
trip the validator.

Also honor whatever presets are enabled: check `.specify/presets/.registry`; if
`parse-dont-validate` is enabled, add the `## Parse Boundaries` section and run its
scanner rather than skipping it.

Run the `after_plan` hooks (the optional auto-commit — answer **yes**) per the
lifecycle-hook policy.

### Builds on another open issue? Its work must be merged first

Before Step 6, read `spec.md` and `plan.md` for work this issue builds on, extends,
reuses or waits for from another **open** issue `#D`. The fast path (your planned
change) and the `tooling`/`p3` path (`spec.md`) make the same check before
implementing. A closed `#D` needs none: its work is on the base or was dropped, so
plan against the base. A `Blocked by: #D` line never gets this far, since preflight
skips the issue while `#D` is open.

**The rule: go on only when `#D`'s work is on the base branch**, meaning a PR linked
to `#D` is merged into it. Pushed but unmerged is not enough. Building on `#D`'s
branch or open PR would carry `#D`'s unreviewed commits into this PR: Steps 8–9
rebase onto `origin/<base>` and keep them, Step 10 could merge them, and `#D`'s own
squash or force-push would leave the same duplicates behind.

For each such `#D`, set `D` to its number (each bash call is a fresh shell, so set it
in every block):

```bash
D=<dependency issue number>
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
DEP_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/dep-on-remote.py"
python3 "$DEP_SCRIPT" "$D"; echo "exit=$?"
# exit 0  "MERGED: #D PR #P merged into <base>"
# exit 1  "PENDING: #D waiting on #D's PR #P to merge"
#         "PENDING: #D #D's branch <b> pushed, no PR"
#         "NOT_ON_REMOTE: #D blocked on #D: not on the remote (…)"
# exit 2  "UNKNOWN: #D <why>"
```

A PR counts as `#D`'s only when GitHub links it to `#D` (a closing keyword or a
manual link). A PR that merely mentions `#D` does not.

- **`MERGED`** → go on, from a fresh base. The worktree may predate the merge, so
  run Step 8's sync block now (fetch; on `BASE: moved`, commit by path, then
  `git rebase "origin/$BASE"`). Name the merged PR in this phase's issue comment.
- **`PENDING`** or **`NOT_ON_REMOTE`** → a *Durable* stop. Park, release the claim,
  and end the run:
  1. Commit this run's own changes on the feature branch, by path, as in Step 8.
     Never `git add -A`, and never discard anything. Don't push. A remote branch
     reads as in progress too.
  2. Read the worktree path, branch and tip with `git rev-parse --show-toplevel`,
     `git branch --show-current` and `git rev-parse --short HEAD`. Write them into
     the reason as literal text. A leftover branch or worktree makes preflight skip
     this issue as in progress even after `autopilot:blocked` is cleared. So the
     reason carries the cleanup command, and the tip keeps the work recoverable after
     `-D`. Never run that command yourself.
  3. Open the reason with the verdict's text after `PENDING: #D ` or
     `NOT_ON_REMOTE: #D `. Pass it through a quoted heredoc so backticks and `$`
     stay literal:

```bash
D=<dependency issue number>
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PARK_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/park-issue.py"
REASON="$(cat <<'EOF'
waiting on #<D>'s PR #<P> to merge. Plan and WIP are committed at <tip> on <branch>. To retry once #<D>'s work is merged: clear autopilot:blocked and run `git worktree remove <worktree-path> && git branch -D <branch>`
EOF
)"
python3 "$PARK_SCRIPT" "$N" "$REASON" --title "🔗 **Waiting on #$D**"
gh issue edit "$N" --remove-label "autopilot:claimed" 2>/dev/null || true
```

- **`UNKNOWN`** → a lookup failed (or `#D` is not an issue), which is **never**
  `MERGED`. Park it as above, with that line as the reason. Not a transient stop:
  by now this run's worktree exists, and a leftover worktree makes unattended
  preflight skip the issue silently on every later tick. A park is visible; a
  human clears it once `#D` resolves.

**Never build on, merge, rebase onto or cherry-pick another issue's unmerged
branch. Never copy files out of another worktree or checkout**, committed or not.
**Never poll, sleep or wait** for `#D` to be pushed or merged. Another session owns
that work. One run waited about an hour and then copied a sibling's
work-in-progress into its own branch. After both merged, the sibling needed a rebase
to drop the duplicates (issue #143).

## Step 6 — Tasks

Run `/speckit-tasks` to generate the dependency-ordered `tasks.md`. No special
handling — just confirm it produced tasks covering the plan's MVP. Then run the
`after_tasks` hooks (auto-commit — answer **yes**).

## Step 7 — Implement

Run `/speckit-implement`. Then, because you're unattended:

- **Drive gates to green.** The gates depend on the project type Preflight step 6
  resolved. When one fails, fix the code and re-run — that's expected autopilot work,
  not a blocker.
  - **Web / Node / Python (`KIND: none`, or the web part of a mixed repo).**
    Typecheck, tests, lint, the constitution audit, and any preset scanner must pass. For a new sub-package, remember it needs
    its own `vitest.config.ts` / `eslint.config.js` and a local `npm install` before
    its tools resolve.
  - **Go (each `KIND: go <dir>/go.mod`).** In every module directory,
    `go vet ./... && go test ./...` must pass (with `GOWORK=off` for a line that
    ends in it), plus the constitution audit and any
    preset scanner. If Preflight recorded the project's own `go test` entry point,
    it replaces only the `go test ./...` half:
    ```bash
    (cd "$PROJECT_DIR/<dir>" && go vet ./... && go test ./...)
    ```
    Lint is whatever the repo configures (`golangci-lint run` when there is a
    `.golangci.yml`/`.golangci.yaml`); no config, no lint gate. A new package goes
    in an existing module; a new module needs its own `go.mod` and, in a `go.work`
    repo, a `use` line, before `go test` sees it.
  - **iOS / Swift (`KIND: workspace`/`project`/`package`).** Build, tests, lint,
    the constitution audit, and any preset scanner must pass. Use the `KIND`, scheme and `$DEST` resolved in
    Preflight step 6 (re-run `sim-destination.py` in this shell; each bash call is
    its own shell). If Preflight recorded the project's own iOS test entry point,
    it replaces only the `xcodebuild test` line below, run with exactly one
    destination as recorded (its own pin as is, or `$DEST` passed the way it takes
    one). The build gate stays: the project's own build command, else the raw
    `xcodebuild build` line, also with exactly one destination:
    ```bash
    # workspace (use -project App.xcodeproj for KIND: project)
    xcodebuild build -workspace App.xcworkspace -scheme App -destination "$DEST" -quiet
    xcodebuild test  -workspace App.xcworkspace -scheme App -destination "$DEST" -quiet
    # package
    swift build && swift test
    ```
    - A project command the repo documents (a `Makefile` target, a fastlane lane, a
      test plan via `-testPlan`) beats the generic line above — use what a human would.
      Whatever runs, `xcodebuild` gets exactly one `-destination`: never append
      `$DEST` to a command that pins its own. To narrow a wrapper's run, pass what
      it forwards (e.g. `-only-testing:`).
    - Lint is whatever the repo configures: `swiftlint` when there is a
      `.swiftlint.yml`, `swift format lint` / `swiftformat --lint` when those configs
      exist. No config, no lint gate — don't invent one.
    - Add `-skipPackagePluginValidation -skipMacroValidation` only if the build fails
      asking you to trust a plugin/macro; never pass `-allowProvisioningUpdates` or
      touch signing — Simulator builds don't need a team, and a signing error means
      the scheme targets a device, not that you should add credentials.
    - Simulator flakiness (`Unable to boot device`,
      `FBSOpenApplicationServiceErrorDomain`, a test runner that hangs past launch) is
      environmental: `xcrun simctl shutdown all`, re-run once. The second failure is
      a gate failure like any other.
    - For a new local Swift package or a new target, it must be added to the Xcode
      project (or the workspace / parent `Package.swift`) before `xcodebuild` sees
      it — a file that compiles in isolation but isn't in any target is not done.
- **Post a progress comment** summarizing what shipped: files added/changed, test
  counts, and any task deliberately deferred (with why).
- **Run the `after_implement` hooks** — the auto-commit (answer **yes**), plus any
  preset-supplied refresh.
  `speckit.review.run` is also registered here; Step 8 is that hook, so running it
  there satisfies the slot — don't run the reviewers twice.

## Step 8 — Review

**Sync with the base first.** The base keeps moving while a run works. Catch up once
here, before the reviewers read the diff, and once more before Step 9. Several
conflict resolutions after the PR was open is what this replaces (issue #125).
Run in the worktree:
```bash
BASE="$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)"
git fetch --quiet origin "$BASE"
git merge-base --is-ancestor "origin/$BASE" HEAD && echo "BASE: current" || echo "BASE: moved"
```
On `BASE: moved`, **commit first, then rebase**. Commit outstanding work by path, never
`git add -A`. If only `commit_exclude` paths are still dirty (a graph rebuild), drop them
with `python3 "$PROJECT_DIR/.specify/extensions/git/scripts/py/scrub-commit-exclude.py" --repo .`.
`git status --porcelain --untracked-files=all` must then print nothing. Only then run
`git rebase "origin/$BASE"`, resolve any conflicts, and **re-run the gates** before
going on. Never use `--autostash`: a conflict while it re-applies the stash leaves
conflict markers in the tree, and the rebase still reports success, so
`git rebase --abort` has nothing to undo. Put the sync in the stage's issue
comment: how many base commits were taken, and which files conflicted. If a conflict
cannot be resolved with confidence, `git rebase --abort`. Carry on from the unsynced
branch, and say in the PR and in the issue comment that it needs a rebase. A draft
that needs a rebase is still a handoff; a wrong resolution is not.

Run `/speckit-review-run` on the working diff (it fans out the specialized
reviewers — code, arch, tests, errors, comments, types, simplify — in parallel, and
applies ponytail's behaviour-preserving cuts itself). Triage the
findings: **apply** the clear correctness and test-coverage fixes; **record a
decision** ("keep — because …") for anything you deliberately leave, the same way a
human reviewer would. Re-run the gates after applying fixes.

Those fixes are new code no reviewer has read, so they fall under the review's
**step 8a**: follow its snapshot rules for every file you fix (create the snapshot
directory yourself if the review made none), and run its single delta review
**after your last fix**, not before. A delta finding is not fixed and not
re-reviewed. After Step 9, post the open delta findings — file and fix, no
snapshot path — with `gh pr comment <pr-url> --body-file <file>`, and repeat them
in the final issue comment. Never edit the PR body for this.

## Step 9 — Open the draft PR

**Sync with the base again** with Step 8's block. The review fixes are still uncommitted,
so commit them first. Then fetch, and on `BASE: moved` rebase, resolve, and re-run the
gates. The review is not repeated. Name any file
the rebase conflicted on in the final issue comment, since no reviewer read its
resolution.

Run `/speckit-git-pr --draft` to push the branch and open the PR. `--draft` is the
whole handoff contract in one flag, so do **not** hand-roll it (issue #28):

- it passes `--draft` to `gh pr create` directly, so the PR is never briefly
  mergeable and never needs a post-hoc `gh pr ready <url> --undo`;
- it skips the `/speckit-archive-feature` pre-step, so the tracking issue stays
  **open** and the spec stays in the active tree until a human merges. Archiving
  there would close the issue and file the spec away before anyone reviewed the work.

Because `source_issue` is set, the body includes `Closes #N`, so merging later
auto-closes the issue.

**Final issue comment**: link the draft PR and give a 3–5 line summary — what was
built, the assumptions you made (link the earlier clarify comment), gate status
(tests/lint/audit green), and anything left for the human (a task deferred, a creds
step, a judgment call worth a second look).

**Remove the claim** now that a draft PR exists to show for it — the open PR itself
is a stronger in-progress signal than the label from here on:
```bash
gh issue edit "$N" --remove-label "autopilot:claimed" 2>/dev/null || true
```

Then report the same summary to the user, leading with the PR URL.

Waiting on CI? Use `gh pr checks <n> --watch --fail-fast` so the first failure
returns immediately instead of after every check finishes.

## Step 10 — Merge on green (opt-in, off by default)

By default the run **ends at Step 9**. A project can opt labelled chores into
merging themselves: `merge_on_green_labels` in
`.specify/extensions/autopilot/autopilot-config.yml` (empty on install). With it
empty, skip this step entirely. Otherwise each chore costs one invocation from
backlog to closed, not a draft plus a human turn plus a hand-typed close-out
(issue #128).

**Your half first.** Do not go on unless every gate in Steps 7–9 is green, every review
finding was fixed or carries a recorded decision, and nothing is left for the human:
- no open Step 8a delta finding,
- no rebase the Step 8/9 sync could not finish,
- no deferred task or creds step.

Any of those keeps the draft, and the final comment already says why. Then set `PR` to
the number of the PR Step 9 opened. **Mark it ready first, then let CI run on the
ready PR.** Workflows that skip drafts report `SKIPPED` while it is a draft. And
`--watch` only waits for checks that exist, so give the ones `ready` triggers a
moment to register:
```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
GATE="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/merge-gate.py"
READY_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
gh pr ready "$PR"
sleep 30
gh pr checks "$PR" --watch --fail-fast
python3 "$GATE" "$N" "$PR" --ready-at "$READY_AT"
# => MERGE: ok | DRAFT: <reason> | UNKNOWN: <reason>
```
The gate checks the mechanical half:
- the issue carries a listed label, and is not `epic` or `on-hold`;
- no changed file matches `merge_on_green_never_paths`;
- every CI check is green, and at least one succeeded. Skipped-only or no checks
  never qualifies.
- no check is a `SKIPPED` left over from before `ready`. On that `DRAFT`, the
  ready-time run has not registered yet. Wait a minute and run the watch and the
  gate once more before giving up.

A PR whose file list `gh` truncated, or a config it cannot read, is `UNKNOWN`. On
anything but `MERGE: ok`, put the PR back with `gh pr ready "$PR" --undo` and quote
the reason in the issue. On `MERGE: ok`:
```bash
gh pr merge "$PR" --squash
gh issue view "$N" --json state -q .state          # must print CLOSED
```
Then run `/speckit-git-clean` for the worktree from the primary checkout. Its
landed-check gates the deletion again. If `gh pr merge` refuses (branch protection
wants an approving review, or a conflict appeared), put the PR back to draft with
`gh pr ready "$PR" --undo` and say why in the issue. Never force it with `--admin`.
If the issue is still open after the merge, close it with a comment naming the PR.
The spec stays unarchived, exactly as when a human merges the draft.

## Stop conditions (hard blockers only)

Stop, leave the worktree intact, post what you found to the issue, and hand back to
the user only when continuing would be reckless or is impossible:

- **Missing capability** — `gh` / `gcloud` / build creds absent or unauthenticated and
  the step needs them (login is interactive; you can't do it). On a Go project,
  also: no `go` toolchain on `PATH`. On an iOS project,
  also: full Xcode not selected (`xcode-select -p` points at the Command Line Tools),
  no installed iOS Simulator runtime, or an Xcode license not yet accepted. *Durable.*
- **Fix target outside any git repo** — the file the issue asks you to change
  resolves (often through a symlink) somewhere `git rev-parse` fails, so no PR
  against any repo could contain the fix. Resolve the real path with
  `readlink -f` / `realpath` before concluding this. *Durable.*
- **Fix target in a DIFFERENT git repo** — the target resolves inside a real
  repository that is not the one this run is bound to. Opening a PR there would put
  the work outside the repo whose backlog, schedule, and checkout this run owns, and
  would leave the issue open behind it (issue #34). `check-target-repo.py` decides
  this; see [Step 1.5](#step-15--confirm-the-fix-belongs-in-this-repo). Park it and
  name the correct repo so a human can move the issue. *Durable.*
- **Not a speckit repo** — no `.specify/`. (Happens before any claim; nothing to
  clean up.)
- **Irreversible ambiguity or an owner-gated decision** — a clarify or design
  decision that is genuinely undetermined and either destructive if guessed wrong
  (data deletion, spend, sending real messages, production migration) or the owner's
  alone to make (sending user-typed text to a third-party API without a consent step,
  a licence, a privacy or pricing policy). It can surface at any step. Don't guess.
  Attended, ask. Unattended, park it with the options; see
  [Owner decision, unattended](#owner-decision-unattended--park-it-dont-ask).
  *Durable.*
- **Repeating a rejected prior attempt** — a `PRIOR:` PR's closing note or thread
  shows its approach was tried and rejected, or measured failing, and the issue still
  prescribes that approach, so this run would only repeat it (issue #140). Park
  naming the prior PR and what it found. Not for a PR closed without a stated reason,
  as stale, for conflicts, or as superseded — record that and proceed. *Durable.*
- **Repeated gate failure with no progress** — you've tried a fix two or three times
  and the same gate still fails for a reason you don't understand. Surface the exact
  error rather than thrash or paper over it. *Transient* — a flaky or environmental
  gate can pass on the next tick. But if the issue thread already carries a comment
  from an **earlier run** reporting the *same* gate failing the same way, that's not
  flakiness, it's a standing blocker: treat it as durable.
- **Dependency not merged**: the spec or plan builds on another open issue's work,
  and `dep-on-remote.py` says `PENDING` (a linked PR is open, or a branch is pushed
  with no PR) or `NOT_ON_REMOTE`. Only `MERGED` goes on. See
  [the dependency check](#builds-on-another-open-issue-its-work-must-be-merged-first).
  *Durable*, and so is its `UNKNOWN` answer.

### Clean up on every stop — transient claim off, durable block on

Two distinct pieces of state, and getting only the first one right is what made
issue #32 re-pick a single issue in **10 consecutive sessions**.

**Always** remove a claim you won — a stuck claim on a dead run would block the
issue forever. The one exception is a Step 1 claim that printed `YIELD:` or
`FAILED:`: that label is not yours (or not known to be), so leave it in place.
Under `autopilot-run.py` the same rule holds for its exit-handler safety net,
which unclaims only an issue `claim-issue.py` recorded as this run's `CLAIMED:`.
```bash
gh issue edit "$N" --remove-label "autopilot:claimed" 2>/dev/null || true
```

**Additionally, for a stop marked *Durable* above**, record the blocker where the
next run's preflight will actually see it. Removing the claim alone writes *no*
durable state, so `preflight-issues.py` sees a clean, unlabeled, eligible issue on
the very next tick and picks it again — forever. `autopilot:blocked` is in that
script's `BLOCK` set, so this is the one write that ends the loop:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PARK_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/park-issue.py"
REASON="$(cat <<'EOF'
<ONE-LINE reason, self-contained, no leading formatting>
EOF
)"
python3 "$PARK_SCRIPT" "$N" "$REASON"
```

The quoted heredoc keeps the reason literal. Inline in double quotes, a backticked
path in it would run as a command and a `$` would expand.

`park-issue.py` is the single writer of the label and the `AUTOPILOT-BLOCKED:`
sentinel — the unattended wrapper writes the same park through it — so the strings
the reader (`preflight-issues.py`) greps for can never drift between two
hand-rolled copies. It creates the label if missing, posts the comment, applies the
label, and no-ops when the issue is already parked.

The `AUTOPILOT-BLOCKED:` marker is not decoration — `preflight-issues.py`'s
`blocked_reason()` greps the issue's comments for that exact string (newest
match wins) and replays the text after it when a human explicitly re-runs
`/speckit-autopilot-run N`. So write **one** line there that stands alone out of
context ("fix target `~/.claude/skills/hindsight/hindsight.py` resolves outside
any git repo"), and put the narrative in the paragraph below it, not on the
marker line. Comment first, then label: if the label write lands and the comment
doesn't, the next run reports a blocker with no recorded reason.
An owner decision parked unattended is the one exception to the "post what you
found" and narrative rules: its park comment is the whole post (see
[Owner decision, unattended](#owner-decision-unattended--park-it-dont-ask)).

Order matters on the way out too — add `autopilot:blocked` and remove
`autopilot:claimed`. Leaving the claim on would also block the issue, but it
would block it as a *stale lock* that a human is supposed to clear, which is the
opposite of the deliberate, documented park you just wrote.

**Never** apply `autopilot:blocked` for a transient stop — a collision with a
sibling run (Step 2's `LIVE:`), a flaky gate, a network blip. Those resolve on
their own; parking them permanently is worse than re-picking them.

A skipped or deferred *task* is not a blocker — note it and keep going. The bar for
stopping is "a human would be angry I proceeded," not "this got hard."

### Owner decision, unattended — park it, don't ask

A run under `SPECKIT_AUTOPILOT_UNATTENDED=1` can reach a decision only the owner can
make, at any step. Park the issue instead of asking. The park comment holds the whole
decision, so it is the only comment for this stop. It replaces the "post what you
found" comment and the narrative paragraph the general rules above ask for.

**First, keep the work and leave a way out.** A leftover `NNN-slug` branch or
worktree makes `preflight-issues.py` skip the issue as in progress on every tick,
even after the owner clears `autopilot:blocked`, and Step 2.0 never resumes one. So:

1. If Step 2 already created the worktree, commit the run's own changes on the
   feature branch, by path, as in Step 8 (never `git add -A`, never discard
   anything). Do not push it: a remote branch counts as in progress too.
2. Write the exact cleanup command into the reason, with the real path and branch,
   plus the tip commit so the work can still be recovered after `-D`. Never run that
   command yourself.

With no worktree yet (the decision came up before Step 2), leave out the WIP and
cleanup parts.

Pass the reason through a quoted heredoc, never inline in double quotes. Backticks
there run as command substitution and `$` expands, so `$20/mo` turns into `0/mo`:

```bash
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
PARK_SCRIPT="$PROJECT_DIR/.specify/extensions/autopilot/scripts/py/park-issue.py"
REASON="$(cat <<'EOF'
owner decision: <the question>? Recommend (b) <option>, because <why>. Options: (a) <option>; (b) <option>; (c) <option>. WIP is committed at <sha> on <branch>. To answer: reply with (a), (b) or (c), clear autopilot:blocked, and run `git worktree remove <worktree-path> && git branch -D <branch>`
EOF
)"
python3 "$PARK_SCRIPT" "$N" "$REASON" --title "❓ **Owner decision needed**"
gh issue edit "$N" --remove-label "autopilot:claimed" 2>/dev/null || true
```

- **Put the question and the recommendation first.** The reason is one line, since
  `park-issue.py` folds newlines, and `preflight-issues.py` replays only its first
  160 characters when someone re-runs `/speckit-autopilot-run N`. The options go
  after them, and the owner's instructions (reply, clear the label, run the cleanup)
  go last.
- **Give two to four concrete options** the owner can answer with a letter, and say
  which one you would pick and why.
- **Then exit cleanly.** End with a report that names the parked question, not
  with a question. The next run reads the owner's reply as a binding answer (see
  [Step 2.5](#step-25--is-this-small-enough-to-skip-the-ceremony)).

## Why it's built this way

- **Draft PR, not merge** — the human keeps the final gate; autopilot does the toil,
  not the irreversible call. The one exception is opt-in per project and per label
  (Step 10): a chore the project has listed, with CI green, no review finding open,
  and no infrastructure path touched.
- **Issue comments at every stage** — unattended autonomy is only safe if it's
  auditable; the issue thread becomes the flight recorder.
- **Bind to the existing issue** — the single most common way this goes wrong is a
  duplicate issue + mismatched branch number from `/speckit-git-feature`'s
  create-path; forcing `GIT_BRANCH_NAME` and writing `source_issue` prevents it.
- **Answer clarify, don't skip it** — clarify catches the ambiguities that sink an
  implementation; auto-answering (with a logged rationale) keeps that value while
  removing the human wait.
- **Claiming lives in exactly one place** — the skill body, not the wrapper. Two
  autopilot runs collided on issue #150 partly because `autopilot-run.py` claimed
  the label before launching `claude -p`, so that session's own preflight could see
  its own wrapper-applied claim and misread it as a competing run. Now the wrapper
  only picks and hands off an issue number; the skill claims once, per run, so a run
  always recognizes its own claim as its own.
- **One eligibility script, not two copies** — the explicit-issue path used to
  restate the block-label list inline and had already drifted from
  `preflight-issues.py` (missing `autopilot:claimed`) by the time #150 collided.
  Both paths now `exec` the same script so they can't drift again.
- **A hard stop writes durable state, not just an unlock** — the cleanup path used
  to remove `autopilot:claimed` and nothing else. `autopilot:claimed` is a
  *transient* lock, so removing it restores the issue to the eligible pool in full;
  the next scheduled tick then re-picks the same issue, rediscovers the identical
  blocker, posts a near-duplicate comment, and unclaims — 10 times over two days on
  issue #181 before anyone noticed (issue #32). The audit-trail comments were the
  only record and nothing read them. `autopilot:blocked` is the counterpart write:
  durable, in the preflight script's own `BLOCK` set, and carrying its reason in a
  machine-readable comment marker so a deliberate re-run gets *told why* instead of
  silently repeating the cycle.
- **Never auto-resume a branch/worktree** — an empty, seconds-old worktree from a
  sibling run and a crashed leftover from days ago look identical at first glance.
  Proving "dead" (no open PR, no fresh pickup comment, no recent activity, no live
  `claude` process) is cheap; treating a live sibling as abandoned is not — it's
  exactly what happened on issue #150. When any signal is ambiguous, skip.
