# autopilot extension

Registers two commands:

- **`/speckit-autopilot-run`** — take the highest-ranked eligible open GitHub issue
  (or a given issue number) from backlog to a reviewed **draft PR**, driving the whole
  speckit pipeline unattended — pick → worktree → specify → clarify (auto-answered)
  → plan → tasks → implement → review → draft PR — and posting progress to the issue
  at every stage. It serves both kinds of project: a **web / Node / Python** repo is
  gated on its typecheck, tests and lint; an **iOS/Swift** repo on `xcodebuild
  build/test` against an iOS Simulator (or `swift build` / `swift test` for a pure
  package); a **Go** module on `go vet ./... && go test ./...`. A mixed repo runs
  each stack's gates on its own part. Preflight tells them apart (see [Build and test gates](#build-and-test-gates-web-vs-ios---kind-sim-destinationts)).
- **`/speckit-autopilot-schedule`** — put `/speckit-autopilot-run` on a recurring
  **launchd** timer so the backlog drains itself (default **every 2h**, configurable
  via `--interval-hours N`). Opt-in and macOS-only; also `uninstall`, `status`, and
  `run-now`. `.run` detects whether a schedule exists and *suggests* setting one up
  when it doesn't — it never schedules itself.

## Which issue gets picked

Every scheduled pass re-runs the pick, so the ordering policy is what decides where
the next two hours of unattended work go. Eligible candidates (open, unparked,
unclaimed, no branch/worktree/PR, non-empty body) are sorted by:

1. **Priority label** — `p0` < `p1` < `p2` < `p3`. Spellings `p1`, `P1`,
   `priority: p1`, `priority/p1` all read the same, as do the severity words
   `critical`/`urgent` (p0), `high` (p1), `medium`/`normal` (p2), `low` (p3). The
   lowest rank on an issue wins, so a contradictory `p2, critical` pair is treated
   as p0 rather than averaged.
2. **Bugs before features**, within one priority tier — a `bug`/`defect`/
   `regression`/`incident` label, or a `fix:`/`bug:` title prefix. Across tiers
   priority still wins: an explicit `p0` feature outranks a `p2` bug, because that
   is what the human said.
3. **Age** — oldest `createdAt` last, so an unlabelled backlog drains in exactly the
   filing order it used to.

An issue with **no** priority label ranks as `p2`, deliberately mid-pack rather than
last: ranking it last would let an explicitly deprioritized `p3` chore outrank every
untriaged bug in the backlog, inverting the point of the label.

The vocabulary lives in `preflight-issues.py` (`PRIORITY_RE`, `PRIORITY_WORDS`,
`BUG_LABELS`) and is written by the git extension's `label-issue.py`, which
`/speckit-git-issue` calls after every spec sync — that command is what asks the
human for a priority, or infers one when nobody is there to ask. An explicit
`/speckit-autopilot-run <N>` skips ranking entirely: a typed issue number is
already a choice.

## The two labels: `autopilot:claimed` and `autopilot:blocked`

Autopilot keeps its state on the issue itself, in two labels that mean opposite
things and are cleaned up by different actors.

| Label | Lifetime | Written by | Cleared by |
|---|---|---|---|
| `autopilot:claimed` | **transient** — one run | the skill body, once, at Step 1, via `claim-issue.py` | the skill on every exit path; `autopilot-run.py`'s exit handler as a safety net if the session dies ungracefully — only for an issue `claim-issue.py` recorded as this run's claim, never one the run yielded on |
| `autopilot:blocked` | **durable** — until the blocker is fixed | the skill body, on a hard non-recoverable stop | **a human**, deliberately |

Both are in `preflight-issues.py`'s `BLOCK` set, so a labelled issue is skipped by
the auto-pick and explicit-issue paths alike.

`autopilot:blocked` exists because removing the claim on a hard stop restores the
issue to the eligible pool in full: the next scheduled tick re-picks it,
rediscovers the identical blocker, posts a near-duplicate comment, and unclaims.
One issue went through that loop **10 times over two days** before anyone noticed
(issue #32). The blocking run now also posts a comment carrying a machine-readable
marker line:

```
AUTOPILOT-BLOCKED: fix target `~/.claude/skills/hindsight/hindsight.py` resolves outside any git repo
```

`preflight-issues.py`'s `blocked_reason()` reads that line back (newest matching
comment wins) so an explicit `/speckit-autopilot-run N` on a parked issue prints
`SKIP: #N blocked — <reason>` instead of silently repeating the cycle. Nothing
automatic ever removes `autopilot:blocked` — clearing it is the human signal that
the blocker is actually resolved.

A decision only the owner can make is parked the same way when the run is
unattended (`SPECKIT_AUTOPILOT_UNATTENDED=1`). An example is whether user-typed
text may go to a third-party API without a consent step. The run never asks in
chat. If it already has a worktree, it commits its work on the feature branch first
and leaves the branch alone: a leftover branch or worktree keeps the issue skipped as
in progress even with the label gone. It then writes one reason line through
`park-issue.py`: the question, a recommendation, the options, and what to do. The
owner replies with an option, clears `autopilot:blocked`, and runs the
`git worktree remove … && git branch -D …` command from that line. The run removes
`autopilot:claimed` and exits. The next run reads the reply as a binding answer, or
parks again if there is none (issue #144). Any launcher other than `autopilot-run.py`
must export `SPECKIT_AUTOPILOT_UNATTENDED=1` for this to apply.

## One run, one repository

An autopilot run is bound to exactly one repo and one checkout, in both directions:

- **Input** — `fetch-open-issues.py` runs `gh issue list` with no `--repo`, so the
  backlog comes from the checkout's own remote. Autopilot has never sourced work
  from another repository.
- **Schedule** — `autopilot-schedule.py` resolves the repo root via
  `git rev-parse --show-toplevel`, labels the launchd job
  `com.speckit.autopilot.<repo-slug>`, and bakes that root into the plist as the
  runner's argument. One plist per checkout; `--project DIR` lets several repos
  each hold their own timer without colliding.
- **Output** — enforced by `check-target-repo.py` (below). This is the half that
  used to be missing.

### The output guard (`check-target-repo.py`)

Nothing checked where the *fix* had to land. lead-drop#182 asked for a change to a
file that resolved into a different repository; autopilot did the work and opened
the PR over there, while the issue it "finished" stayed open behind it. A run bound
to one repo delivered to another — and that open issue is what three later runs then
picked up again (issue #34).

The pre-existing "fix target outside any git repo" stop condition did not catch it:
that target was inside a perfectly good repo, just not ours.

Step 1.5 now hands every path the issue names to the guard, and it runs **before**
the claim. It used to run after, so a run that discovered the target was
undeliverable had already written `autopilot:claimed` onto an issue in a shared
backlog and then had to unwind it (issue #48). The guard is read-only and
deterministic; the claim is a write other runs can see, so the cheap check goes
first. The unclaimed window that widens is closed after the write instead of by
ordering: `gh issue edit --add-label` is not a compare-and-swap, but adding a label
that is already there emits no `labeled` timeline event, so `claim-issue.py` — the
one writer of the claim, called by the skill instead of inline bash (issue #147) —
compares the newest such event before and after its own edit and yields — leaving the label
in place, since it is the other run's — when they match. Beneath that, the
single-flight lock still serializes this machine's ticks and Step 2.0's liveness
re-check still closes the residual window.

```
$ python3 check-target-repo.py hindsight.py README.md
FOREIGN: hindsight.py → /Users/iam/Code/dotskills
INSIDE: README.md → /Users/iam/Code/lead-drop
BLOCKED: 1 of 2 target(s) not in /Users/iam/Code/lead-drop
```

- Resolves `~` and symlinks — the #34 target presented through a symlink.
- A path that does not exist yet (an issue asking for a **new** file) resolves to
  its deepest existing ancestor: the directory the file would be created in.
- Repo identity is the git **common dir**, never the worktree toplevel. Autopilot
  always runs inside a worktree, where `--show-toplevel` is the worktree path while
  `--git-common-dir` is the main repo's `.git`; comparing toplevels would report
  every in-repo file as foreign.
- `OUTSIDE` (no git repo at all) stays distinguishable from `FOREIGN` (a different
  repo), because they are different stop conditions with different advice.

A non-zero exit is a *Durable* stop: park with `park-issue.py`, naming the repo the
fix belongs in. There is no claim to release — that is the point of running it here.
A human moves the issue; autopilot does not guess.

In an iOS or Go repo the output also carries `KIND: …` lines (see below) just before
the verdict; a web repo's output is unchanged. The verdict is always the last line and
alone decides the exit code.

## Build and test gates: web vs. iOS (`--kind`, `sim-destination.py`)

Autopilot's gates build and test the project, unattended, so the skill resolves
*how* once in its Preflight and reuses it for the whole run:

- **`check-target-repo.py --kind`** names the repo's iOS target and Go modules:
  `KIND: workspace App.xcworkspace` › `KIND: project App.xcodeproj` ›
  `KIND: package Package.swift` (that preference order; shallowest first; bundles
  are not descended into, so the `project.xcworkspace` inside every `.xcodeproj`
  never counts; `.build`, `DerivedData`, `Pods`, `Carthage`, `node_modules` are
  skipped). It also prints `KIND: go <dir>/go.mod` for every Go module git knows
  about, at any depth (shallowest first; `testdata/` and `vendor/` skipped), after the
  iOS line in a mixed repo; a module under a `go.work` that does not `use` it ends in
  ` GOWORK=off`, and its gate runs with that set.
  With no iOS line (`KIND: none`, exit 1, or Go lines only) the skill checks for an XcodeGen
  `project.yml` or Tuist `Project.swift` to generate from, and if there is none it
  treats the repo as **web / Node / Python** and keeps the typecheck / tests / lint
  gates. Those gates also run on the web part of a mixed repo (a TypeScript app
  beside a Go backend), whatever the `KIND` lines say.
- **Go gates** are `go vet ./... && go test ./...` (plain, no `-race`) in each
  module's directory. A project's own test entry point (a Makefile `test` target, a
  `package.json` script, one the constitution names) replaces the `go test` half
  only if it runs `go test`; `go vet` stays. No `go` on `PATH` is a *Missing
  capability* stop. `selftest-check-target-repo.py` is the check.

Everything below applies only to an iOS `KIND`.

- **`sim-destination.py`** prints an `xcodebuild -destination` —
  `platform=iOS Simulator,id=<udid>` — from `xcrun simctl list devices available -j`:
  a booted iPhone if there is one, else an iPhone on the newest installed iOS runtime.
  `SPECKIT_AUTOPILOT_SIM_DESTINATION` overrides it verbatim. Exit 1 when no iOS
  runtime is installed or `simctl` is missing (only the Command Line Tools
  selected): a *Missing capability* stop, because installing a runtime or selecting
  Xcode is interactive. `--selftest` runs its fixtures.

iOS gates are then `xcodebuild build|test -workspace|-project … -scheme … -destination "$DEST"`
for an app, or `swift build` / `swift test` for a pure package; a project's own
documented command (Makefile, fastlane lane, test plan) wins over the generic form.
A project's own test entry point (a `package.json` `test` script, a Makefile target,
a lane, or one the constitution names) counts only if it drives `xcodebuild test` or
`swift test`, and it replaces only the test line, not the build gate. `xcodebuild`
then gets **exactly one** `-destination`: an entry point that pins its own runs as
is (two leave `xcodebuild` with "No tests executed", issue #139), one that takes a
destination (forwarded argv, a make variable, an env var) gets `$DEST` that way, and
one that takes none falls back to the raw line. `sim-destination.py` warns on stderr
when the cwd's `package.json` `test` script, a script it names, or the Makefile
`test` recipe pins one; stdout stays the bare destination.
**A scheduled run on an iOS repo needs full Xcode selected and at least one iOS
Simulator runtime installed on the machine** — launchd gives the job no UI, but
`xcodebuild test` boots the simulator headlessly, so no logged-in Simulator.app is
required. Signing is never touched: Simulator builds need no team. The fast-path
"nothing structural" rule and the *Missing capability* stop gain iOS-specific
entries (SPM/framework deps, model migrations, entitlements and privacy-manifest
entries; Xcode not selected, no Simulator runtime, license not accepted) that apply
only to iOS repos.

## Stale worktree vs. live run (`liveness()`)

An existing branch or worktree for `#N` stops the run, and always has. What it did
not do was say *why the leftover is there*: `SKIP: #237 in-progress:237-contacts`
was the whole output, so an operator who pasted an issue URL — and had created that
worktree himself minutes earlier, in the previous session — was refused with nothing
to act on and had to judge staleness by hand. Seven sessions over fifty days
(issue #60).

`liveness()` now reads the evidence and `classify()` turns it into a verdict:

```
$ preflight-issues.py --worktree-check 237
STALE: 237-contacts — commit abc1234, clean, last commit 3d ago, 4/12 tasks done, no open PR
```

- **LIVE** — the tree is dirty, the work moved inside the live window
  (`SPECKIT_AUTOPILOT_LIVE_WINDOW_MIN`, default 120), or a PR is open.
- **STALE** — clean, untouched for longer than the window, no open PR.
- **Every unknown votes LIVE.** A tree git could not read, a tip with no readable
  date, a checkout with no readable creation stamp, a `gh pr list` that errored:
  ambiguity is live. Reaping a running sibling's worktree is unrecoverable;
  refusing a dead one costs a human one command, which the STALE output prints.

**"Older than the window" means the work, not the commit it branched from.** A
worktree created seconds ago off a base commit from months back inherits that old
date, is clean, and has no PR yet — three quarters of a STALE verdict for a checkout
a sibling is still setting up, and on the attended path that printed a `CLEAN:`
command for live work. `worktree_touched()` adds the missing signal from the
checkout's own git dir (`HEAD`, `index`, `logs/HEAD`, written at creation and on
every checkout and commit) and the branch ref's newest reflog entry, which is the
branch's creation when nothing has happened since. `classify()` takes the **most
recent** of commit age and touch age, so a worktree is stale only when it is old by
both. No stamp at all is an unknown, and unknowns are LIVE.

The same rule made `has_open_pr()` tri-state: `None` when `gh` could not answer at
all. Collapsing that failure to `False` handed `classify()` "definitely no PR" as
evidence, which is how a worktree *with* an open PR could be offered for deletion.

STALE changes the verdict on exactly one path — an **attended** explicit-issue run,
where the operator typed the number and gets `RESUME:` and `CLEAN:` lines to choose
between instead of a refusal. Auto-pick keeps the hard SKIP, and so does the
explicit path under `SPECKIT_AUTOPILOT_UNATTENDED=1`, which `autopilot-run.py`
exports before launching the session: both arrive as the same
`preflight-issues.py <file> <N>` call, so the environment is the only seam between a
human and a scheduled tick. Autopilot still never resumes or deletes anything by
itself.

## Cross-repo delivery detection (`--cross-repo`)

The guard above stops autopilot from *creating* a cross-repo delivery. This check is
the cleanup net for ones that already exist — work delivered elsewhere before the
guard existed, or a PR a human links by hand.

Every other eligibility check looks only at *this* repo: `has_open_pr()` searches
the current repo, and the branch/worktree scan is local by definition. So an issue
whose fix already shipped as a PR in a **different** repository reads as perfectly
fresh, and gets picked again. That is what cost three sessions on lead-drop#182.

Note this never *sources* work from another repo — it reads issues from this repo
only, and a finding can only ever cause a **skip**.

`preflight-issues.py <issues.json> [N] --cross-repo` closes that gap. It reads the
issue's own thread (body + comments — the same fetch `blocked_reason()` already
pays for), pulls out every `github.com/<owner>/<repo>/pull/<n>` URL, and resolves
each with `gh pr view --repo`:

```
SKIP: #182 delivered — https://github.com/imosquera/dotskills/pull/3 (merged)
```

- **Merged beats open**, so the message names the PR that actually shipped rather
  than whichever was linked first.
- **Closed-unmerged never counts** as delivery — abandoned work must not park an
  issue forever. It is surfaced instead: the picked issue's closed, unmerged PRs —
  linked by URL in the thread or by `Closes #N` (one GraphQL call for the pick) —
  follow the verdict as `PRIOR: <n> <url> closed-unmerged head=<branch>: <closing
  note>`. The note is the comment the PR was closed with (bot comments and `<!-- …
  -->` markup skipped, ≤400 chars); a failed lookup prints `PRIOR: <n> unknown — …`.
  The run must say why its attempt differs and never reuse a taken branch name
  (issue #140).
- **Draft is reported, not decisive**: an open draft still means someone is on it,
  matching the "existence alone means skip" rule the local checks already follow.
- **Unresolvable links are ignored** (private repo, deleted PR), so a token that
  can't read the other repo degrades to today's behaviour instead of parking the
  issue on no evidence.

It is opt-in for cost — one `gh issue view` plus one `gh pr view` per linked PR —
and on the auto-pick path it runs only against the issue about to be picked, the
one position where the answer changes the outcome. Both callers (the skill's Step 1
and `autopilot-run.py`'s launch preflight) pass it.

The script itself never writes; it emits the finding as a machine-readable
`DELIVERED: <n> <url> (<state>)` line after the verdict, and the caller parks the
issue through the shared `park-issue.py`. Parking is what makes the finding
durable — the label is in preflight's `BLOCK` set, so the next tick skips the issue
outright instead of re-running the same GitHub lookups forever.

**Both** callers park, and neither can delegate to the other:

- `autopilot-run.py` exits on a `SKIP:` verdict *before* launching the skill, so a
  delivered issue that leaves nothing else eligible would otherwise be rediscovered
  on every scheduled tick, with no durable state ever written.
- A delivered issue does not stop preflight's scan, so a run can report `PICK:` for
  a later issue while still having found a delivered earlier one — which needs
  parking on the success path too.

`park-issue.py` is the single writer of the label and the `AUTOPILOT-BLOCKED:`
sentinel (the hard-blocker stop path uses it as well), so the strings preflight
greps for cannot drift between two hand-rolled copies. It no-ops on an issue that
is already parked, so a re-park adds no duplicate comment.

Parking is not closing: a linked PR is strong evidence, not proof that it resolves
the issue, and that call is a human's.

## Building on another issue's work (`dep-on-remote.py`)

A `Blocked by: #N` line keeps an issue out of the pick until `#N` closes. A plan can
still say to build on an open sibling's work, and that work may exist only in
another session's worktree. One run in that spot polled for about an hour, then
copied the sibling's work-in-progress files into its own branch. After both merged,
the sibling needed a rebase to drop the duplicates (issue #143).

Pushed is not enough either. Building on a sibling's open PR or pushed branch
carries its unreviewed commits into this PR, and the sibling's own squash or
force-push leaves the same duplicates behind. **A run goes on only once the
dependency's work is merged into the base branch.**

So at plan time (before implementing, on the fast and `tooling`/`p3` paths) the
skill asks `dep-on-remote.py <D>` where `#D`'s work is:

```
MERGED: #125 PR #153 merged into main               exit 0  go on, after syncing with a fresh origin/<base>
PENDING: #147 waiting on #147's PR #161 to merge    exit 1  park
PENDING: #D #D's branch <b> pushed, no PR           exit 1  park
NOT_ON_REMOTE: #D blocked on #D: not on the remote  exit 1  park
UNKNOWN: #D <why>                                   exit 2  park (a leftover worktree would block silently)
```

A PR is `#D`'s only when GitHub links it to the issue (`closedByPullRequestsReferences`:
a closing keyword or a manual link). A PR that merely mentions `#D` is not, so this
does no text search at all. A merged PR counts only when it merged into the default
branch. A pushed branch whose name has a `/`-segment starting `D-` or `DDD-` makes
`#D` `PENDING`, unless it is the head of a closed, unmerged linked PR. A fork PR's
head name is ignored.

A park commits the run's WIP on its own branch without pushing it. The reason, passed
through a quoted heredoc, names the tip commit and the exact
`git worktree remove … && git branch -D …` cleanup. A leftover branch would
otherwise keep preflight skipping the issue even after `autopilot:blocked` is
cleared. The skill never builds on, merges, rebases onto or cherry-picks another
issue's unmerged branch. It never copies files out of another worktree, and never
waits for a sibling.

## Binding a worktree to an existing issue

Autopilot creates its worktree with `GIT_BRANCH_NAME` set, which makes
`/speckit-git-feature` skip issue creation — so on its own nothing writes the issue
linkage, and the fresh worktree may still carry an *inherited* `.specify/feature.json`
from the base branch. Passing `--source-issue N` alongside `GIT_BRANCH_NAME` closes
that gap in one call: the git extension writes the linkage itself, no second step
(issue #44). `scripts/py/bind-feature-issue.py <issue> [worktree]` remains the
explicit fallback — for a worktree made some other way, or an installed `git`
extension too old to know `--source-issue`. It performs the same binding through the
git extension's shared writer,
`spec_kit_write_feature_json()`, so the file is gitignored (and `git rm --cached`ed
in a project whose older layout still tracks it) on this path too. Writing the file
with a raw `printf` skips that half and leaves a tracked `feature.json` that the
next worktree inherits — the stale-state bug of issue #33, on the one code path that
runs unattended (issue #21). The git extension is required.

See `commands/speckit.autopilot.run.md` for the full workflow and the decisions behind
it (one issue per run, full autonomy with an issue-comment audit trail, stop only
on hard blockers), and `commands/speckit.autopilot.schedule.md` for the scheduler.

## Scheduling (recurring unattended runs)

```bash
/speckit-autopilot-schedule                       # schedule every 2h (default)
/speckit-autopilot-schedule install --interval-hours 4
/speckit-autopilot-schedule status                # is it on? interval + log tail
/speckit-autopilot-schedule run-now               # fire one pass immediately
/speckit-autopilot-schedule uninstall             # stop it
```

Each repo gets its own launchd agent
(`~/Library/LaunchAgents/com.speckit.autopilot.<repo>.plist`) that runs
`python3 scripts/py/autopilot-run.py <repo>` on the interval (python3 3.11+ pinned by absolute
path, since launchd starts with a minimal `PATH`), which invokes
`claude -p "/speckit-autopilot-run" --dangerously-skip-permissions` inside the repo.
The permission bypass is what makes an *unattended* pass possible; runs are
single-flight (a long pass won't stack a second one), and output lands in
`~/Library/Logs/speckit-autopilot/<repo>.log`. Nothing recurring is installed until
you run `install` — it's strictly opt-in.

## Install

```bash
specify extension add --dev /path/to/speckit-squads/extensions/autopilot
# or, for the whole repo:  /path/to/speckit-squads/install.py <project>
```

Installs are copies. `install.py` stamps the project with the source commit
(`.specify/speckit-squads-install.json`), and preflight step 8 runs
`scripts/py/install-stamp.py` to say once when that copy is behind, with the
`install.py --force` command to refresh it and the `#N:` changes it is missing (issue #146).
It compares against the source's default branch, not its checkout, and only the pathless
`summary:` line goes into issue comments.
Run it by hand any time: `python3 .specify/extensions/autopilot/scripts/py/install-stamp.py`.

## Optional: name each session after its issue (SessionStart hook)

`hooks/session-title.py` titles a Claude Code session after the speckit feature /
GitHub issue it belongs to, so parallel backlog runs are easy to tell apart. It's
a **Claude Code** hook (settings.json), not a speckit pipeline hook, so `specify`
does not wire it up — add it to the consumer project's `.claude/settings.json`
yourself:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$CLAUDE_PROJECT_DIR/.specify/extensions/autopilot/hooks/session-title.py\""
          }
        ]
      }
    ]
  }
}
```

(Adjust the path if your install location differs. `--dev` copies the extension,
so the hook runs the installed copy; refresh it with `./install.py --force`. A hook
registered before the Python port names `hooks/session-title.ts` — change it to the
line above.)

### What it does

- Fires on session **startup** and **resume** (Claude ignores a hook-set title
  after `/clear` and during compaction, so it stays silent then).
- Reads `source_issue` from `.specify/feature.json` → `#N: <issue title>` (via `gh`),
  else the live git branch. On the main checkout with no feature, it emits
  nothing and Claude keeps its auto-generated title.
- Never blocks a session from starting — every failure degrades quietly.

### Known limitation

The session that *runs* `/speckit-autopilot-run` starts before the issue is picked, so
it can't rename itself — there's no supported way to rename a **running** Claude
session (only `startup`/`resume` via this hook, or a manual `/rename`). The command
sets a best-effort terminal-tab title for the running session; the durable
Claude-session title applies whenever you open or resume a session **inside the
issue's worktree**.
