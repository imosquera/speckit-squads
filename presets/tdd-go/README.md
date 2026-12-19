# tdd-go

Wraps `/speckit-implement` in the Red-Green-Refactor cycle, for Go modules.
The Go member of the `tdd` / `tdd-ios` set: it installs under `--go` and
judges Go files only, so it coexists with the other two in a mixed project.

For every task that changes behaviour, the implementer first lists the
scenarios (the basic case plus each what-if), then for each one:

1. **Red**: write one test, run the whole suite, and watch the new test fail
   on its assertion (`--- FAIL: TestX`). A compile error is never Red, and
   that includes `undefined: X` for the symbol under test: in Go a build
   failure fails the whole package, so the symbol gets a stub first. A `go vet`
   failure, `[setup failed]` and a missing `go.sum` entry are not Red either.
   A test that passes straight away is flawed or the behaviour already exists.
   It never counts as Red.
2. **Green**: write the simplest code that passes it. Hard-coding is fine here.
3. **Refactor**: clean up test and production code, running the suite after
   each change.

The suite runs with the project's own test entry point when it has one that
actually runs `go test` (a `make test` target, a Taskfile task, a
`package.json` script, a command the constitution names). Otherwise it is
`go test ./...` from the directory holding the module's `go.mod`, in every
touched module of a `go.work` workspace. No flags are added that the project
does not use (no `-race`); `-count=1` keeps a cached pass from reading as a
fresh one. During Red and Green a single test runs with
`go test ./pkg -run '^TestX$'`, but every step still ends on a whole-suite
run. Tests use the standard `testing` package and whatever assertion helpers
the module already uses.

Commits are small and frequent, so a bad step is reverted rather than debugged.
Tests target the project's own code, not the libraries it calls.

## Composition

- **Priority 11**, the same as `tdd` (`preset_priority()` gives a `-go` preset
  its base's number): inside `parse-dont-validate` (9), outside the
  `explicit-task-dependencies` executor (20). See the ordering contract in the
  top-level `README.md`.
- With `explicit-task-dependencies`, a story's test tasks are the Red wave and
  its implementation tasks are Green + Refactor. The wrapper confirms the tests
  fail before the implementation wave starts. Every subagent prompt carries the
  cycle verbatim.

## Gates

- A full suite run after the core flow. It must be green.
- `scripts/py/check-tests-accompany.py`: exit 1 when Go production source
  changed since the merge-base with no Go test file changed, 2 when it cannot
  run, 4 on an empty change set. It only checks that tests came with the change.
  - **Tests**: `*_test.go`.
  - **Production**: every other `.go` file, except generated ones (a
    `// Code generated … DO NOT EDIT.` line before the package clause, per
    <https://go.dev/s/generatedcode>).
  - **Neither**: everything else — `go.mod`, `go.sum`, `go.work`, embedded
    assets, templates, docs, and every other language's files. A TypeScript or
    Swift test never excuses Go code; `tdd` and `tdd-ios` judge those files.
    Anything under `testdata/` or a directory starting with `_` or `.` is
    neither too, since the go tool ignores it.
  - **Ignored**: `.specify/` and any `vendor/` tree, which are vendored.
  Whether each test went red before green is recorded per scenario in the
  completion report and cannot be checked mechanically.

## Jev assist (optional)

`scripts/py/jev.py` (the shared helper, a byte-identical copy of the repo's
`scripts/jev.py`) answers the cycle's four bounded judgment calls with Jev,
TypeSafe's System One model, through the `typesafe-sdk` Python package
(issue #116):

| Command | Question | Decides when |
|---|---|---|
| `red-reason` | Did the new test fail for the expected reason? (Choice) | confidence ≥ 0.85, not `none_of_these`, and `SPECKIT_JEV_AUTOMATE=red-reason` (or `TDD_JEV_AUTOMATE_RED=1`) |
| `baseline` | Was this failing test passing at baseline? (Noul) | p ≥ 0.85 (regression) or ≤ 0.15 (not ours) |
| `covers` | Does this test exercise this scenario? (Noul) | always; < 0.85 flags the pair in the report |
| `exempt` | Is this file untestable? (Noul) | always; < 0.85 refuses the exemption |

Exit 0 means act on the decision; exit 3 means decide exactly as the preset
did before Jev. That covers `SPECKIT_JEV=off`, no `TYPESAFE_API_KEY`, no SDK,
any API error, a low-confidence answer, and `red-reason` in shadow mode. Every
call's answer and confidence go into the per-scenario record.

`red-reason` stays in shadow mode (logs, never decides) until
`SPECKIT_JEV_AUTOMATE=red-reason` (or the legacy `TDD_JEV_AUTOMATE_RED=1`).
Turn it on only after
`python3 jev.py measure --case red-reason --records past-reds.jsonl` reports a
good agreement rate and confident share over past Red records.

The key is read from `TYPESAFE_API_KEY` by the SDK and nowhere else. The helper
prefers a project's own copy of the SDK; otherwise it installs it with
`uv pip install --target` (fallback pip) into `~/.cache/speckit-squads/jev` on
first use, never into the project or `.specify/`, which consumers commit. There
is no post-install step.

## Runtime

Everything in this preset is Python 3.11+ run by `python3`, standard library
only (the Jev SDK aside). Consumers need `python3` and `go` on `PATH`.

`python3 scripts/py/selftest-tdd.py` is the check for the gate. The Jev helper
is checked by the repo's `scripts/selftest-jev.py`.
