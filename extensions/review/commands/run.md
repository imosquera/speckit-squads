---
description: Comprehensive code review (TypeScript/JavaScript, Python, Swift/iOS and Go projects) using specialized agents — code (incl. security & performance; for Swift/iOS also crash sites, retain cycles, main-thread UI, SwiftUI performance & accessibility; for Go also goroutine leaks, context propagation & ignored errors), arch, comments, tests, errors, types, and simplify (incl. ponytail review + audit) — then applies the behaviour-preserving ponytail cuts. One engine for every scope: the current feature branch, the working directory, or a GitHub pull request (`--pr N`). Use this whenever the user asks to review their changes, do a code review, review a PR, check a pull request, "look at this PR", "give me feedback on this PR", or "what do you think of this PR".
scripts:
  sh: python3 scripts/py/detect-changed-files.py
---

# Comprehensive Code Review

Run a comprehensive review using multiple specialized agents, each focusing on a different aspect of code quality. The engine is the same for every review; **scope is the only thing that varies** — a feature branch, the working directory, or a pull request.

**Arguments:** "$ARGUMENTS"

## Review Workflow:

1. **Load Configuration**
   - Read the project config file at `.specify/extensions/review/review-config.yml` (if it exists).
   - If the file does not exist, fall back to the `defaults.agents` section in the extension's `extension.yml`.
   - Extract the `agents` map — each key (`code`, `arch`, `comments`, `tests`, `errors`, `types`, `simplify`) is a boolean toggle. A key missing from an older project config counts as `true`.
   - Agents set to `false` **MUST** be excluded from this run. Do not launch them.

2. **Parse Arguments**
   - **Aspects:** any of the aspect names below. If specific aspects were requested, run exactly those — config toggles do **not** apply (explicit user request overrides config). Default (no aspects): run all applicable reviews that are enabled in config.
   - **`parallel`:** launch the reviewers simultaneously (step 6).
   - **`--pr <N>`:** review pull request N (Mode C). If the user asks to review "the PR" / "this PR" without a number, resolve it for the current branch with `gh pr view --json number --jq .number`; if that finds none, ask the user (`AskUserQuestion` in Claude Code) rather than guessing.
   - **`--comment`:** Mode C only — post the final report to the PR (step 10). Passed without `--pr`, say so in the report and post nothing.
   - **`--no-fix`:** report only — skip step 8 (Apply ponytail cuts) and 8a. Treat explicit report-only intent in the user's words ("just review", "don't change anything", "read-only") the same way.

3. **Available Review Aspects:**

   - **code** - General code review: project guidelines, bugs, data flow, security, performance (Swift/iOS: crash sites, retain cycles, main-thread UI, Keychain/ATS, SwiftUI performance, accessibility; Go: goroutine leaks, context cancellation, `defer` in loops, nil maps, races)
   - **arch** - Architecture & API design: public interfaces, contracts, backward compatibility, consistency (Swift/iOS: SwiftUI/MVVM/TCA boundaries, `@Observable` ownership, DI, package boundaries; Go: exported surface, interface placement, `internal/`, `go.mod`)
   - **comments** - Analyze code comment accuracy and maintainability (Swift/iOS: DocC `///`; Go: doc comments, `Example` functions)
   - **tests** - Review test coverage quality and completeness (Swift/iOS: XCTest/Swift Testing, async, UI and snapshot tests; Go: table-driven subtests, `t.Parallel`, `t.Helper`, `-race`)
   - **errors** - Check error handling for silent failures (Swift/iOS: `throws`/typed throws, swallowed `try?`; Go: ignored `error`, `%w`, `errors.Is`/`As`, library panics)
   - **types** - Analyze type design and invariants (if new types added) (Swift/iOS: value vs reference, `Sendable`, actor isolation; Go: `any`, exported mutable state, zero values)
   - **simplify** - Simplify code for clarity; ponytail review of the change and audit of the touched files
   - **all** - Run all applicable reviews (default)

4. **Identify Changed Files**

   - **Run the `{SCRIPT}` with `--json` in every case** — plus `--pr <N>` when step 2 resolved a PR. It is the only authoritative source of the scope metadata (`repo_root`, `branch`, `diff_base`, and in Mode C `head` and `checkout`) that step 6a requires, and a user-supplied file list carries none of it. Even when the script exits 2 (no changes detected) its JSON still carries those fields. An exit 1 is a failed review, not an empty one: report the script's `error` verbatim and stop.
   - If the user provided a file list or explicit instructions on how to retrieve files
     (e.g., only staged, only unstaged, a specific folder), those instructions decide
     **which files to review** — they override `changed_files` and nothing else. Keep
     every other field from the script.
   - Otherwise take the file list from the script too. **Do not** attempt to detect
     changes by running `git` commands directly, reading git state manually, or using
     any other method — always delegate to the script.
     - The script picks the detection mode:
       - **Mode A (feature branch):** diffs the current branch against the default branch (`main`/`master`) from the merge-base, plus any staged, unstaged and untracked changes.
       - **Mode B (working directory):** falls back to staged + unstaged + untracked changes when there is no feature branch (e.g., working directly on the default branch).
       - **Mode C (pull request, `--pr <N>`):** the PR's files from `gh pr diff`, based at the merge-base of `origin/<base>` and the PR head sha. `checkout` is `worktree` when a local worktree has the PR's head branch checked out (`repo_root` is that worktree), and `none` otherwise (`repo_root` is this checkout and the PR is read through git objects at `head`).
     - JSON output: `{"branch", "default_branch", "repo_root", "diff_base", "mode", "pr", "pr_url", "pr_title", "head", "checkout", "changed_files": [...], "ignored_files": [...]}` — the Mode C fields are empty in Modes A/B, and `ignored_files` is `[]` outside Xcode projects and Go modules that vendor.
     - **`ignored_files` is Xcode churn**, already removed from `changed_files`: `*.pbxproj`, anything under `*.xcassets/`, `xcuserdata/`, `*.xcworkspace/`, `__Snapshots__/` reference images, `.DS_Store`. Do not dispatch these to reviewers as code. Two exceptions, handled by you: (1) a changed `project.pbxproj` can carry build-setting changes — grep its diff for setting lines (`SWIFT_VERSION`, `SWIFT_STRICT_CONCURRENCY`, `IPHONEOS_DEPLOYMENT_TARGET`, `CODE_SIGN_ENTITLEMENTS`, `INFOPLIST_KEY_*`, `OTHER_SWIFT_FLAGS`, `ENABLE_*`) and hand any hits to `code` and `arch` as context; (2) changed `__Snapshots__/` images tell `tests` that reference images were re-recorded — list them in its prompt. `Package.swift`, `Package.resolved`, `Info.plist`, `*.entitlements`, `PrivacyInfo.xcprivacy`, `*.xcconfig`, `*.xcstrings`, storyboards/xibs and `*.xctestplan` stay in `changed_files` and are reviewed. When non-empty, list the ignored paths (count, or the paths if few) under the report's Overview.
     - **`ignored_files` also holds a regenerated Go vendor tree**: every file under a `vendor/` directory whose own `vendor/modules.txt` changed in the same change set (`go mod vendor` always rewrites it). Do not dispatch these; the dependency change is reviewed through `go.mod` and `go.sum`, which always stay in `changed_files` — hand `arch` and `code` the `vendor/modules.txt` diff as context when the bump adds or removes a module. A vendored file changed without `modules.txt` is a hand patch to third-party code and stays in `changed_files`; flag it.
     - Exit 2 with a non-empty `ignored_files` means the change is **only** Xcode or Go vendor churn: report that, with the list, rather than "no changes".
     - `repo_root` is an absolute path. `diff_base` is the merge-base in Modes A and C
       and empty in Mode B — a **base, not a range**, so in Mode A
       `git diff <diff_base>` reaches the working tree and covers committed, staged
       and unstaged work alike. Carry every field into every reviewer prompt verbatim
       (step 6a); do not re-derive any of them.
     - **`changed_files` is the authoritative scope, not the diff.** No `git diff` can
       show an untracked file, and the detector lists them in Modes A and B. A reviewer
       given only a diff command silently skips every newly created file.
   - **Note**: The folder containing the script may be excluded from version control or hidden by search indexing. You must still locate and execute it — do not skip it or substitute your own file-detection logic.
   - **Ignore** the `graphify-out/` directory in all review passes — exclude it from diffs, file reads, and issue reporting. If the changed-files list includes paths under `graphify-out/`, filter them out before dispatching to specialist agents. Generated knowledge-graph artifacts are out of scope for review.
   - In Mode C, also read the PR description (`gh pr view <pr> --json body --jq .body`) and hand it to reviewers as context for what the change claims to do.

5. **Determine Applicable Reviews**

   Based on changes **and** config toggles (skip any agent where `agents.<name>` is `false`):
   - **Always applicable** (if enabled): `/speckit.review.code` (general quality, security, performance)
   - **If public interfaces, exported types/functions, handlers/routes, CLI flags, schemas or persisted/wire formats changed** — for Swift also protocols, view models/reducers, navigation, dependency wiring, `Package.swift` targets, `Codable`/SwiftData/Core Data models, `UserDefaults`/Keychain keys, URL schemes, entitlements or build settings; for Go also exported identifiers, interfaces, struct tags, `go.mod` (if enabled): `/speckit.review.arch`
   - **If test files changed** — for Swift also `*Tests.swift`, `*Tests/`/`*UITests/` targets, `__Snapshots__/` in `ignored_files`, `*.xctestplan`, or production Swift changed with no accompanying test; for Go `*_test.go`, `testdata/`, or production Go changed with no accompanying `_test.go` (if enabled): `/speckit.review.tests`
   - **If comments/docs added** (incl. DocC `///`, `*.docc` catalogs and Go doc comments) (if enabled): `/speckit.review.comments`
   - **If error handling changed** (incl. Swift `throws`, `do`/`catch`, `try?`, `Result`, error enums, error UI states; Go `if err != nil`, `_ =` on an error, `panic`/`recover`, `errors.Is`/`As`, error types) (if enabled): `/speckit.review.errors`
   - **If types added/modified** (incl. Swift structs, classes, enums, protocols, actors, `Sendable`/isolation annotations; Go structs, named types, interfaces, generics) (if enabled): `/speckit.review.types`
   - **Always applicable** (if enabled): `/speckit.review.simplify` (polish, plus the ponytail review and audit whose cuts step 8 applies)
   - If an agent is disabled by config, note it in the final summary (e.g., "simplify: skipped (disabled in config)"). Degraded aspects (step 6c) are noted the same way.

6. **Launch Review Agents**

   **Sequential approach** (one at a time):
   - Easier to understand and act on
   - Each report is complete before next
   - Good for interactive review

   **Parallel approach** (user can request):
   - Launch all agents simultaneously
   - Faster for comprehensive review
   - Results come back together

   **6a. Scope contract — every reviewer prompt MUST carry the scope explicitly.**

   A subagent inherits the session's cwd, which is regularly the main checkout on
   the default branch rather than the feature worktree. A reviewer that inherits
   the wrong tree produces confident findings about unrelated files, and nothing in
   its output says so. So each prompt **MUST** open with, verbatim from the
   script's JSON (never re-derived):

   **Mode A (feature branch):**

   ```
   Review scope — do not infer it, do not use your inherited cwd:
     worktree: <repo_root>          # absolute path
     branch:   <branch>
     diff:     git -C <repo_root> diff <diff_base>
     files:    <one path per line, exactly the filtered changed_files list>
   The file list is authoritative — review every path on it. The diff is context for
   the tracked ones; an untracked file appears in no diff at all, so read those from
   disk under <repo_root>.
   Before reviewing, verify: `git -C <repo_root> rev-parse --abbrev-ref HEAD` equals
   <branch>, and every listed file exists under <repo_root>. If either check fails,
   abort immediately and reply with exactly `SCOPE ERROR: <what mismatched>` — do not
   review whatever is in your working directory instead.
   ```

   **Mode B (working directory)** — `diff_base` is empty: pass
   `git -C <repo_root> diff HEAD` as the diff command and drop the branch check. The
   `files:` list is unchanged and still authoritative: a Mode B change set of nothing
   but untracked files yields an empty diff and is still a valid review.

   **Mode C, `checkout: worktree`** — the Mode A block with `pr: #<pr> <pr_url>`
   added, and the branch check replaced by a **sha** check:
   `git -C <repo_root> rev-parse HEAD` equals `<head>`. The branch name is not
   enough: a local branch can sit behind the PR, and a review of the stale copy
   reads exactly like a review of the PR. Run that check yourself **before**
   dispatch; if it fails, stop and tell the user the worktree at `<repo_root>` is
   not at the PR head (pull it, or remove the worktree so the review runs
   read-only) — a reviewer would only return `SCOPE ERROR` for it.

   **Mode C, `checkout: none`** — nothing on disk is the PR, so nothing is read from disk:

   ```
   Review scope — do not infer it, do not use your inherited cwd:
     repo:  <repo_root>             # absolute path; used only as a git object store
     pr:    #<pr> <pr_url>
     head:  <head>
     diff:  git -C <repo_root> diff <diff_base> <head>
     files: <one path per line, exactly the filtered changed_files list>
   This is a READ-ONLY review of commit <head>. The working tree under <repo_root> is
   NOT the PR — never read changed files from disk. Read every file with
   `git -C <repo_root> show <head>:<path>`, and search the PR's tree with
   `git -C <repo_root> grep <pattern> <head>`. You cannot run tests, builds, or linters
   against this code; say so rather than guessing their outcome.
   Before reviewing, verify: `git -C <repo_root> cat-file -e <head>:<path>` succeeds for
   every listed file. If it fails, abort immediately and reply with exactly
   `SCOPE ERROR: <what mismatched>`.
   ```

   **Language subsections.** Each reviewer command has general checks plus a
   **Swift/iOS** and a **Go** subsection. After the scope block, add one line naming
   what the filtered `changed_files` contain: `Swift/iOS` when any are `.swift`,
   `.m`/`.h` or Xcode/SwiftPM manifests (`Package.swift`, `Info.plist`,
   `*.entitlements`, `*.xcconfig`); `Go` when any are `.go` or Go module files
   (`go.mod`, `go.sum`, `go.work`); plus the other languages present (e.g.
   `languages: TypeScript, Python`, `languages: Go`). Tell the reviewer to apply
   its `Swift/iOS` subsection only when Swift/iOS is listed and its `Go` subsection
   only when Go is listed. For Go, also give the `go` directive from the nearest
   `go.mod` (e.g. `languages: Go (go 1.23)`): loop-variable capture is a bug only
   below 1.22. Mixed changes (e.g. a Go backend and its iOS client) list each, and
   the reviewer applies each set to its own files.

   If the user supplied an explicit file list or scope (step 4), it replaces the
   `files:` list. Every other line still comes from the script and is still
   mandatory — an explicit file list says *what* to review, never *which checkout*.

   A reviewer that returns `SCOPE ERROR:` is a failed launch, not a finding:
   re-dispatch it with the corrected scope, and never fold its output into the
   summary.

   **6b. Wait contract — do not poll, do not narrate.**

   After the dispatch turn, you **MUST NOT** emit a turn that only reports on the
   reviewers' status. "Waiting on the four reviewers", "three passes still
   running", "I'll stop polling and wait" are all the same anti-pattern: they
   consume a turn and change nothing. Completion notifications arrive on their
   own; you do not need to check for them.

   Either do useful work that cannot conflict with a reviewer (verify a claim you
   already flagged, check CI, draft the PR body) or end the turn with **one**
   status line naming the reviewers dispatched (e.g. "7 reviewers running — code,
   architecture, comments, tests, errors, types, simplify; I'll apply fixes when
   they report"), then stop until a notification arrives. That line is allowed
   once, at dispatch. A notification turn while other reviewers are still running
   ends the same way: one line on what that reviewer returned (e.g. "code: 3
   findings; 6 reviewers still running"), then stop. Do not end on an empty turn
   (the harness flags it), and do not spawn a placeholder agent to fill the wait. Do not edit files the
   reviewers are reading — which is why step 8 waits for every reviewer to finish.

   **6c. Hang recovery.**

   If a reviewer has produced no output and its elapsed time has not advanced for
   **10 minutes**, `TaskStop` it and run that aspect inline yourself against the
   same scope from 6a. Record every aspect handled this way in the final summary
   as `<aspect>: degraded (agent hung, run inline)` — a degraded aspect is not the
   same as a clean pass and must not be reported as one.

7. **Aggregate Results**

   After agents complete, summarize using the four-bucket severity scheme. Always render the section headers with these emoji icons — do not substitute or drop them:
   - 🚨 **Critical** — must fix before merge (bugs, security vulnerabilities, broken contracts)
   - ⚠️ **Important** — strongly recommended (significant quality or correctness concerns)
   - 💡 **Suggestions** — worth addressing (code quality, missing tests, refactors)
   - ✨ **Optional Polish** — nice-to-have style/naming/cosmetic improvements
   - ✅ **Strengths** — what's well-done (be genuine, not perfunctory)
   - 🛠 **Recommended Action** — numbered next-steps list

   **7a. Triage with Jev assist (optional; coordinator only).**

   Jev (TypeSafe's System One model) answers two bounded calls while you merge
   and bucket the reviewers' findings: are two findings the same problem, and is
   a finding a defect, a style point, or wrong. **You** make these calls; reviewers
   never call Jev, and this block never goes into a reviewer prompt. Skip it
   entirely when the reviewers returned no findings. Ponytail cuts are not
   triaged here — step 8 has its own rules for them.

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   JEV="$PROJECT_DIR/.specify/extensions/review/scripts/py/jev.py"
   python3 "$JEV" same-finding --a <finding A file> --b <finding B file>
   python3 "$JEV" finding --finding <finding file> --code <code excerpt file>
   ```

   Write each finding's text (agent, severity, `file:line`, description) and the
   code it cites (about 20 lines around the line, read from `<repo_root>` — or with
   `git -C <repo_root> show <head>:<path>` in Mode C `checkout: none`) to files in a
   scratch directory, never the repo. Every call prints one JSON line; keep its
   `record` field, whatever the outcome.

   1. **Dedupe first.** You pick the candidate pairs — the same file and nearby
      lines, or near-identical titles from different agents; Jev only confirms.
      `same` → merge into one finding, keep the higher severity, credit both
      agents. `distinct` → keep both. At most **10** pairs; beyond that, dedupe as
      you would without Jev.
   2. **Then triage each finding left**, highest severity first, at most **25**:
      - `defect` → keeps its bucket.
      - `style` → capped at 💡 Suggestions: a 🚨 Critical or ⚠️ Important finding
        moves there; a Suggestion or Optional Polish stays put.
      - `false_positive` → dropped from the buckets and listed under
        `Dropped as false positive` (step 9) with its `record`. This verdict is
        **gated**: it decides (exit 0) only when `SPECKIT_JEV_AUTOMATE` includes
        `finding` (or `all`). In shadow it exits 3 and the finding stays where it
        was, annotated `(jev: likely false positive)`.
   - **Exit 3: triage exactly as you would without Jev** — that covers
     `SPECKIT_JEV=off`, no `TYPESAFE_API_KEY`, no SDK, an API error, a
     low-confidence answer, and shadow mode.
   - **Exit 2**: your call was malformed. Fix it; never read it as a decision.

   Never pass the API key on the command line or put it in a prompt, a file or a
   record; the helper reads `TYPESAFE_API_KEY` from the environment only.

8. **Apply Ponytail Cuts**

   The simplify reviewer's `ponytail-review` (the change) and `ponytail-audit` (the
   touched files, whole) findings are applied here, by you, after every reviewer
   has returned.

   **Skip the cuts** (8a has its own skip list) — and say which reason applied in the report — when:
   - `--no-fix` was passed, or the user asked for a report-only review;
   - Mode C with `checkout: none` — there is no checkout of the PR to edit; report the cuts only;
   - the simplify aspect did not run, or reported no cuts.

   Otherwise, working **only** inside `<repo_root>` and **only** on files in the
   filtered `changed_files` list:

   1. **Baseline the gates.** Discover the project's gates — the test, lint and
      typecheck commands its `CLAUDE.md`/constitution, `package.json` scripts,
      `Makefile`, `pyproject.toml` or CI workflow name — and run them once. For an
      iOS/Swift project also look at `fastlane/Fastfile`: gates are typically
      `xcodebuild build`/`test` with a `-scheme` and a simulator `-destination`,
      `swift build`/`swift test` for a package, `swiftlint`, `swiftformat --lint`.
      For a Go module (a `go.mod` at or above the changed files), the gates are
      `go build ./...`, `go vet ./...` and `go test ./...` from the module root
      (each module of a `go.work` workspace), plus `golangci-lint run` or
      `staticcheck ./...` when the project configures one and `gofmt -l` on the
      touched files; a cut that `gofmt` would rewrite is reformatted, not reverted.
      A project entry point that drives `xcodebuild` (`bun run test`, `make test`,
      a lane) must leave it exactly one `-destination`: run one that pins its own
      as is (two leave `xcodebuild` with "No tests executed"), pass the simulator
      to one that takes it (forwarded argv, a make variable), else use the raw line.
      Note which pass. If none are discoverable, say so in the report; if there is
      no macOS toolchain or simulator to run them, say that too — an unbuildable
      baseline cannot judge a cut.
   2. **Snapshot before editing.** Copy every file you are about to cut to the
      snapshot directory first, exactly as 8a's snapshot rules say.
      Never revert with `git checkout`/`git restore`: in Modes A/B the
      working tree holds uncommitted work, and restoring from git would erase it.
   3. **Apply** every finding marked `behaviour-preserving: yes` whose target is in
      scope. **Never** cut, whatever a finding says: trust-boundary parsing or
      validation, error handling that prevents data loss, security checks,
      accessibility, or a project's only smoke test/self-check. Every finding you
      decline gets one line: `keep — because <reason>`.
   4. **Re-run the gates.** If a gate that passed at baseline now fails, restore the
      snapshot of the cut files one at a time until it passes again, and move each
      restored cut to the declined list (`keep — because it broke <gate>`). A gate that
      already failed at baseline cannot judge a cut; say so.
   5. **Measure.** `net: -N lines` is the line count of the snapshots minus the line
      count of the same files now (`wc -l`), summed across cut files.

   Cuts are left **uncommitted** in `<repo_root>`; committing is the caller's step.

   **8a. Review the Fix Delta** — a step of its own: step 8's skip list does **not**
   cover it, and it runs even when step 8 was skipped.

   The reviewers read the change as it stood *before* any fix, so a fix is code no
   reviewer has read. One disabled a sheet's Close button while a write was in
   flight; offline the write never returned and the user could not leave the sheet
   (issue #127). So what the fixes changed gets **one** review.

   **A fix is any edit made on this review's findings**: step 8's cuts, and any
   finding fixed afterwards in the same session — by you, or by the caller driving
   this review (an unattended pipeline that applies the correctness fixes itself).

   **The snapshot — every fix, whoever makes it:**
   - Whoever applies the **first** fix creates the snapshot directory:
     `SNAP="$(mktemp -d)"`. Outside `<repo_root>`, once per review, never one left
     by an earlier run. If step 8 made it, later fixes use that same directory.
   - Before a file's **first** edit, copy it with plain `cp` to
     `$SNAP/<its path relative to repo_root>`. Never overwrite a copy that exists:
     the snapshot is the file as the reviewers read it.
   - When a fix **creates** a file, append its repo-relative path to
     `$SNAP/.new-files` at that moment.

   **When it runs — one rule:** once, after the last fix you know of. If the
   caller has said it will apply fixes from this report itself, the report's
   section reads `Pending` (step 9) and the pass runs after the caller's last fix.
   A fix applied after the pass has run is **not** delta-reviewed; the pass is not
   run again, and the report names each such fix as unreviewed.

   **Skip the pass — and say which reason applied in the report — when:**
   - `--no-fix` or a report-only review;
   - Mode C with `checkout: none` — nothing is ever fixed there;
   - no fix was applied. (A fix applied with no snapshot is **not** this case:
     run the block and report its exit 2.)

   Otherwise derive the scope — the snapshot against the files as they stand,
   never a commit range (fixes are uncommitted in every mode):

   ```bash
   SNAP="<snapshot>"; ROOT="<repo_root>"   # both absolute
   [ -d "$SNAP" ] && [ -d "$ROOT" ] || { echo "SNAPSHOT MISSING: $SNAP" >&2; exit 2; }
   [ -n "$(find "$SNAP" -type f | head -n 1)" ] || { echo "SNAPSHOT EMPTY: $SNAP" >&2; exit 2; }
   (cd "$SNAP" && find . -type f ! -path ./.new-files) | sed 's|^\./||' | while IFS= read -r f; do
     if [ ! -e "$ROOT/$f" ]; then printf '%s (deleted)\n' "$f"
     elif ! cmp -s "$SNAP/$f" "$ROOT/$f"; then printf '%s\n' "$f"; fi
   done
   if [ -f "$SNAP/.new-files" ]; then
     sort -u "$SNAP/.new-files" | while IFS= read -r f; do
       if [ -e "$ROOT/$f" ]; then printf '%s (new)\n' "$f"; fi
     done
   fi
   ```

   **Exit 2 is an error, never a skip**: fixes were applied and their snapshot is
   missing or empty, so the delta cannot be derived. Report
   `Fix Delta Review: FAILED — <the message>` and that the fixes are unreviewed.
   Exit 0 prints the delta scope, one path per line; a file restored in step 8.4
   is identical again and is not printed. Drop `graphify-out/` as in step 4.
   Exit 0 with nothing printed, or only prose files (Markdown/docs), is the last
   skip: `no fix changed code`.
   (`cmp` compares content only; a fix that changes nothing but a file's mode is
   not listed, and that is accepted.)

   Split the list into **file-disjoint areas** — files that call or import each
   other, or share a directory, go in one area; no file is in two — and launch
   one reviewer per area, in parallel. A handful of files is one area. This is
   not an aspect: no config toggle, no reviewer command. The block below
   **replaces** step 6a's scope block; each prompt **MUST** open with it:

   ```
   Delta review scope — do not infer it, do not use your inherited cwd:
     worktree: <repo_root>          # absolute path; the files AFTER the fixes
     snapshot: <snapshot>           # absolute path; the same files BEFORE the fixes
     files:    <one path per line, this area's share of the delta list>
     before/after, per file: diff -u <snapshot>/<path> <repo_root>/<path>
   A file marked (new) has no snapshot — read it whole. One marked (deleted) exists
   only in the snapshot — check what still refers to it.
   Review ONLY what those diffs changed, and what the change can break in the code
   around it. The original change was already reviewed; do not re-review it.
   You MUST NOT edit, create or delete any file.
   Before reviewing, verify for every listed file: the snapshot copy and the
   worktree copy both exist (except as marked) and `cmp -s` says they differ. If
   any check fails, abort immediately and reply with exactly
   `SCOPE ERROR: <what mismatched>` — do not review whatever is in your working
   directory instead.
   ```

   After it, add: step 6a's `languages:` line for the delta files; one line per
   fix saying which finding it answered; and the question — **does the code still
   do everything it did before the fix, on every path (failure, offline, cancel,
   concurrent, empty), and does the fix do only what its finding asked?** Findings
   come back with `file:line` and the fix each traces to.

   From step 6a only two things carry over: that `languages:` line, and the
   handling of `SCOPE ERROR:` (a failed launch — re-dispatch, never fold it into
   the summary). Steps 6b and 6c apply as written; an area recovered under 6c is
   recorded as `delta: degraded (agent hung, run inline)`.

   **Delta findings are reported, never applied — there is no third pass.** Do not
   fix one, and do not restore the snapshot for one: both leave code no reviewer
   has read, and un-fixing one file of a fix that spans several can be as wrong as
   the fix. (Step 8.4 still restores a cut that breaks a *gate*; that rule is
   mechanical, this one is a judgment.) List each under `## 🔁 Fix Delta Review`
   (step 9) with its file and the fix it traces to — never the snapshot path,
   which is a temp directory on one machine and the report may be posted. A 🚨
   Critical delta finding rules out `Approve`. A caller that goes on to commit or
   open a PR hands the open delta findings on; it never reports the review as clean.

9. **Provide Action Plan**

   Title the report `# PR #<pr>: <pr_title>` in Mode C, `# Review Summary` otherwise. Organize findings:
   ```markdown
   # Review Summary

   ## Overview
   [2–3 sentences: what this change does and why it matters]
   [Mode C, checkout: none — add: "Read-only review of <head>: no tests, builds or linters were run against this code."]

   ## 🚨 Critical Issues (must fix before merge)
   - [agent-name]: Issue description [file:line]

   ## ⚠️ Important Issues
   - [agent-name]: Issue description [file:line]

   ## 💡 Suggestions
   - [agent-name]: Suggestion [file:line]

   ## ✨ Optional Polish
   - [agent-name]: Polish item [file:line]

   Dropped as false positive:
   - [agent-name]: Issue description [file:line] — <jev record>

   ## ✂️ Ponytail Cuts
   Applied:
   - [ponytail-review|ponytail-audit] <tag> file:line — what was cut
   Kept:
   - file:line — keep — because <reason>
   Gates: [which ran, baseline vs. after]
   **net: -N lines**
   [Or: "Not applied — <--no-fix | read-only PR review | no cuts reported>", with the proposed cuts listed.]

   ## 🔁 Fix Delta Review
   Scope: [N files changed by fixes, M reviewer(s)]
   - [delta] Issue description [file:line] — from <the cut or fix>
   Not applied and not re-reviewed — these remain open.
   Fixes applied after this pass, not delta-reviewed: [file — fix; omit the line when none]
   [Or one of: "No findings." | "Skipped — <--no-fix | read-only PR review | no fix applied | no fix changed code>" | "Pending — held until the caller's last fix" | "FAILED — <SNAPSHOT MISSING|EMPTY message>; the fixes are unreviewed"]

   ## ✅ Strengths
   - [What's well-done — be genuine, not perfunctory]

   ## 🛠 Recommended Action
   1. [Numbered next-steps list]

   ## Recommendation
   **[Approve | Approve with conditions | Request changes]**
   [One paragraph explaining the reasoning]
   ```

   Omit any severity bucket that has nothing to report, and the `Dropped as false positive` line when nothing was dropped. List skipped, disabled and degraded aspects under the Overview. `## 🔁 Fix Delta Review` is never omitted. A `Pending` section is replaced by its final text once the held pass (8a) has run. When step 7a ran, end the report with a `Jev:` list of every call's `record` line.

10. **Post to the PR** (`--comment`, Mode C only)

    Write the final report to a scratch file and post it — once, after step 9, never a
    partial report:

    ```bash
    gh pr comment "<pr>" --body-file "<report-file>"
    ```

    Report the comment URL `gh` prints. If posting fails, say so and still show the
    report; a failed post is not a failed review.

## Usage Examples:

**Full review of the current branch or working directory (default):**
```
/speckit-review-run
```

**Specific aspects:**
```
/speckit-review-run tests errors
# Reviews only test coverage and error handling

/speckit-review-run arch
# Reviews only public interfaces and contract changes

/speckit-review-run simplify
# Ponytail review + audit, then applies the behaviour-preserving cuts
```

**Report only — change nothing:**
```
/speckit-review-run --no-fix
```

**Review a pull request:**
```
/speckit-review-run --pr 123
# Every applicable agent against PR #123; read-only unless its branch is checked out in a local worktree

/speckit-review-run --pr 123 --comment
# ...and post the final report to the PR
```

**Parallel review:**
```
/speckit-review-run all parallel
# Launches all agents in parallel
```

## Agent Descriptions:

**code**:
- Checks project-specific guidelines (`.specify/memory/constitution.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, or equivalent) compliance
- Detects bugs and traces data flow end to end
- Security: injection, auth gaps, sensitive data exposure, input validation
- Performance: N+1 queries, unbounded loops, resource cleanup
- Swift/iOS: crash sites (`!`, `try!`, `as!`), retain cycles, main-thread UI, Keychain vs `UserDefaults`, ATS, SwiftUI `body` cost, accessibility (labels, Dynamic Type)
- Go: goroutine leaks, context propagation and cancellation, `defer` in loops, unbounded channels/goroutines, nil map writes, data races, loop-variable capture before Go 1.22

**arch**:
- Reviews public interfaces, exported types, handler signatures
- Flags breaking and subtle contract changes, backward compatibility
- Checks consistency with existing patterns and dependency direction
- Swift/iOS: SwiftUI/MVVM/TCA boundaries, `@Observable` state ownership, DI vs singletons, package boundaries, Codable/schema migrations
- Go: exported surface, interface-breaking method additions, consumer-side interfaces, `context.Context` placement, `internal/` and `go.mod` changes
- Proposes simpler designs

**comments**:
- Verifies comment accuracy vs code
- Identifies comment rot
- Checks documentation completeness (Swift: DocC `- Parameter`/`- Returns`/`- Throws`, symbol links; Go: doc comments naming the identifier, `Deprecated:`, `Example` output)

**tests**:
- Reviews behavioral test coverage (Swift: XCTest / Swift Testing, async tests without sleeps, UI test robustness, snapshot hygiene; Go: table-driven subtests, `t.Parallel`/`t.Helper`, `-race`, fuzz targets)
- Identifies critical gaps
- Evaluates test quality

**errors**:
- Finds silent failures
- Reviews catch blocks
- Checks error logging
- Swift: swallowed `try?`, dropped `Task` errors, `throws`/`Result`/typed throws, user-facing error states
- Go: ignored errors (`_ = f()`), wrapping without `%w`, `==` instead of `errors.Is`, panics in library code, `log.Fatal` outside `main`

**types**:
- Analyzes type encapsulation
- Reviews invariant expression
- Rates type design quality
- Swift: value vs reference semantics, enums with associated values, `Sendable`, actor isolation
- Go: `any`/`interface{}` creep, exported mutable state, constructors vs useful zero values, named domain types

**simplify**:
- Simplifies complex code and improves clarity
- Runs `ponytail:ponytail-review` on the change and `ponytail:ponytail-audit` on the whole touched files (when those skills are available; the same passes manually otherwise)
- Reports cuts; the coordinator applies the behaviour-preserving ones (step 8)

## Tips:

- **Run early**: Before creating PR, not after
- **Focus on changes**: Agents analyze the scoped change set
- **Address critical first**: Fix high-priority issues before lower priority
- **Fixes are re-read once**: step 8a reviews what the applied fixes changed and lists what remains; a fix made after that pass is not delta-reviewed
- **Use specific reviews**: Target specific aspects when you know the concern

## Notes:

- Agents run autonomously and return detailed reports
- Each agent focuses on its specialty for deep analysis
- Results are actionable with specific file:line references
- Agents use appropriate models for their complexity
