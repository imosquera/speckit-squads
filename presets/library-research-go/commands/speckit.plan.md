---
description: "After the plan is written, research the Go standard library, golang.org/x and Go modules for its Go technical unknowns"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Behavior

Execute the canonical stock `/speckit-plan` flow, then add one mandatory
research pass: identify Go build-it-yourself surface area in the finished
plan and check, via live web search, whether the Go standard library, a
`golang.org/x/*` module or a well-maintained third-party module already
solves it well enough that hand-rolling it would be wasted effort. Findings
go in this layer's own section of the shared `research.md`.

### Core Flow

Run the core plan flow first so that `plan.md` exists before research begins.

{CORE_TEMPLATE}

### Platform scope and the shared `research.md`

This layer is the **Go** member of a set. Its siblings, `library-research`
(TypeScript/web) and `library-research-ios` (Swift/iOS), wrap the same
command in a mixed project (e.g. a Go service behind a TypeScript web app)
and write to the same files, so the layers split them by platform and
section:

- **Platform.** Consider only surface area the plan builds in Go: services,
  CLIs, workers and packages under the project's `go.mod` module(s).
  TypeScript/JavaScript and Swift/iOS work is never a research target here,
  even when it appears in the same `plan.md`.
- **Your section.** In `$SPECIFY_FEATURE_DIRECTORY/research.md` you own exactly
  one section, from the line `## Library research — Go` up to (not including)
  the next level-2 `## ` heading or end of file. Create or rewrite only that
  section. Never edit, move, or delete anything outside it — in particular
  `## Library research — TypeScript/web` and `## Library research — iOS`,
  which belong to the sibling layers.
- **Creating vs. updating.** If `research.md` is absent, create it with just
  your section. If it exists but has no `## Library research — Go` heading
  (including an older `research.md` written before these headings existed, or
  one another tool wrote), leave all existing content intact and append your
  section at the end. If the heading exists, replace that section in place.
  Never overwrite the whole file.

Inside your section, each researched unknown is a level-3 (`### `) heading, so
the section boundary above stays unambiguous.

### Research Pass (MANDATORY — runs after the core flow)

0. **Go gate.** This layer applies only when the plan touches Go code: the
   repository has a `go.mod` (at the root or in a subdirectory), or
   `plan.md` plans new `.go` files or a new Go module. Check it:

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   git -C "$PROJECT_DIR" ls-files -- 'go.mod' '*/go.mod' '*.go' | head -5
   ```

   If that prints nothing **and** `plan.md` plans no Go code, this layer is a
   no-op: do not create or touch `research.md` or `plan.md`, and say
   `library-research-go: no Go code in this plan — skipped` in the Completion
   Report. Otherwise continue.

1. **Applicability gate.** Ask Jev whether the plan hand-rolls anything a
   library could provide:

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   python3 "$PROJECT_DIR/.specify/presets/library-research-go/scripts/py/jev.py" applies-library --plan "$SPECIFY_FEATURE_DIRECTORY/plan.md"
   ```

   The question is platform-agnostic, so read its answer as an upper bound:
   exit 0 with `decision: "skip"` → take the no-surface-area path in step 2
   (the `N/A` line in **your section only**, `plan.md` untouched) without
   scanning. Exit 0 with `"applies"`, exit 3, or any other exit → continue
   with step 2 as usual; `"applies"` may still be about the TypeScript/web or
   iOS side, in which case step 2's scan finds nothing Go-side and takes the
   same `N/A` path. Quote the printed `record` line in the Completion Report.

2. **Scan `plan.md` for Go technical unknowns.** Look for components the plan
   builds in Go from scratch that commonly have mature off-the-shelf
   solutions — HTTP routing/middleware, HTTP client retries/backoff, rate
   limiting, structured logging, configuration/env parsing, CLI flag and
   subcommand parsing, worker pools/errgroups/singleflight, caching,
   database access/migrations, JSON/YAML/TOML parsing, validation, UUIDs,
   crypto/JWT/OAuth, metrics/tracing, testing helpers, and similar. Ignore
   plain internal business logic (domain rules specific to this feature) and
   anything on the TypeScript/web or iOS side — neither is a research target
   here.

   If the plan has no such Go surface area, write your section as:

   ```markdown
   ## Library research — Go

   N/A — no Go build-it-yourself surface area identified in this plan.
   ```

   following the create/append/replace rules above (never overwrite the
   file), skip straight to Completion Report, and do not modify `plan.md`.

3. **Research each unknown using real web search** (`WebSearch` / `WebFetch`
   tools) — do not rely on memorized/training-data knowledge of the Go
   ecosystem, since versions, maintenance status, and best-fit choice change
   over time (the standard library itself grows: `log/slog`, `slices`,
   `maps`, `net/http` method+wildcard routing and `iter` all landed
   recently). Walk this ladder for each unknown and stop at the first rung
   that genuinely covers it:

   1. **Go standard library** — check pkg.go.dev/std and the Go release
      notes (go.dev/doc/devel/release) for the Go version in the project's
      `go.mod` `go` directive. A standard-library package available at that
      version beats any dependency.
   2. **`golang.org/x/*` modules** — the Go team's extended libraries (e.g.
      `golang.org/x/sync` for errgroup/singleflight/semaphore,
      `golang.org/x/time/rate`, `golang.org/x/crypto`, `golang.org/x/oauth2`,
      `golang.org/x/text`).
   3. **Third-party modules** — search pkg.go.dev for 1-3 candidates.

   **Prefer the standard library even when a module is slightly nicer.** Go
   culture favours a few lines over a dependency: recommend a third-party
   module only when it removes substantial, error-prone code the lower rungs
   do not cover, never for ergonomics alone.

   For each `golang.org/x` or third-party candidate, check (on its pkg.go.dev
   page and repository):
   - **importers** — the "Imported by" count on pkg.go.dev; a widely
     imported module is battle-tested, a handful of importers is a risk
   - **recent tagged release** — a semver tag (not only pseudo-versions)
     published recently, and a stable `v1+` major version where possible;
     note an unstable `v0` API
   - **maintained** — recent commits, not archived or deprecated (pkg.go.dev
     flags retracted and deprecated modules), issues and PRs get responses
   - **license** — pkg.go.dev shows it; compatible with the project (avoid
     GPL/AGPL for permissively licensed or distributed binaries unless the
     plan already accepts that)
   - **Go version** — the module's own `go` directive is at or below the
     project's, so adding it does not force a toolchain bump
   - **dependency weight** — note modules that pull in a large transitive
     tree (`go.sum` growth, `cgo` requirements)
   - **fits the project** — check `plan.md` and the project's `go.mod` /
     `go.sum` before recommending, so you don't add a second module for
     something already covered
   - **genuinely reduces scope** versus hand-rolling or using the standard
     library — a module that only covers a sliver of the unknown, or adds
     more integration complexity than it removes, is not a win

4. **Write your section of `research.md`** with one subsection per unknown
   researched:

   ```markdown
   ## Library research — Go

   ### <Unknown, e.g. "Rate limiting">

   **Candidates considered:** <package or module> (<one-line why>), <module> (<one-line why>)
   **Recommendation:** use `<package or module>` | build custom
   **Why:** <2-3 sentences — stdlib vs. x vs. third-party, importers / release / license / maintenance, scope saved or why nothing fit>
   ```

   `research.md` is a valid artifact under this repo's presets — it is
   explicitly allowed by `spec-minimal` (v1.1.0+) when that preset is also
   installed. A shared file rather than a second one keeps it that way.

5. **Revise `plan.md` in place** for every unknown where the recommendation
   is "use `<package or module>`": replace the custom-build description with
   a note that the feature will use it instead, naming it (and, for a module,
   the `go get <module>@<version>` to add) and linking to `research.md` for
   the rationale (e.g. `See research.md (Go) — using <package> instead of a
   custom implementation.`). Touch only the Go parts of the plan; never edit
   TypeScript/web or iOS sections or notes the sibling layers wrote. Do not
   touch sections for unknowns where the recommendation was "build custom"
   or where no unknown was found.

### Failure Policy

- Do not fabricate package names, module paths, versions, importer counts, or
  maintenance status. Every claim in `research.md` must come from an actual
  search/fetch result performed during this run, not from memory.
- If web search tools are unavailable in this session, write that fact as the
  body of **your section** instead of guessing (never overwrite the file), and
  leave `plan.md` untouched.

## Completion Report

On success, include:
- Whether the Go gate passed, whether research ran, and if so, how many
  unknowns were identified and researched.
- The Jev `record` line from the applicability gate (absent when the Go gate
  skipped the layer).
- Any unknown where the recommendation was "use `<package or module>`",
  naming it and the plan section it now replaces.
- The normal stock `/speckit-plan` completion summary.
