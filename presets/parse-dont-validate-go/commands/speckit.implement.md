---
description: "Run /speckit-implement under Parse, Don't Validate discipline (Go)"
strategy: "wrap"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Wrapper Layer

This preset wraps `/speckit-implement` (and any inner wrapper the core-flow seam
expands to). It honors one design discipline while code is written, then runs
**one mandatory scan gate** after the core flow, before reporting completion. It
does not change how tasks are executed.

### Design discipline (applies while code is written)

Parse, don't validate. A validator says "this is fine, continue" and throws the
proof away the instant it returns; a parser takes raw input and returns either a
**more precise type** or an error. Encode what you checked in the type so
future code never re-checks.

Whenever this run touches Go that ingests untrusted data (HTTP request bodies,
query strings and headers, RPC responses, files, environment variables, flags,
queue payloads, database rows), prefer parsing over validating:

1. **Untrusted data stays at the boundary.** Raw input is `[]byte` / `string` /
   `io.Reader` and goes straight into a parser. `any`, `interface{}` and
   `map[string]any` never appear in domain signatures, struct fields or
   declarations; `json.Unmarshal` / `json.NewDecoder` (and xml/yaml) are used
   only inside a parser module or an Unmarshal… method body. A handler that
   decodes a request body calls the parser; it never calls `json.Unmarshal` /
   `json.NewDecoder(r.Body).Decode` itself, even into a domain type.
2. **Parse into defined domain types.** Turn `string` into `Email`, `int64` into
   `UserID`: `type UserID string`, or a struct with unexported fields
   (`type Email struct{ raw string }`) when the invariant matters, so code
   outside the package cannot build one without the parser. Illegal states
   become unrepresentable; downstream code trusts the type instead of
   re-checking.
3. **Parsers are constructors that return an error.**
   `func ParseEmail(s string) (Email, error)`, or an
   `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML` method, returns the domain type or an `error`. Do not add
   `func IsValidX(s string) bool` / `ValidateX(...) bool` helpers that callers
   must remember to run.
4. **Assertions are checked.** Use `v, ok := x.(T)` or a type switch and return
   an error on mismatch; a bare `x.(T)` panics on bad input. A parse failure is
   an `error`, never a panic.
5. **Parser modules hold the raw handling.** A package named `parse`, `parser`,
   `codec`, `dto` or `wire`, or a file named `*_parse.go` / `*_codec.go`, is
   where wire DTOs, `json.Unmarshal` and `any` belong. Generics constraints
   (`[T any]`) are fine anywhere.

Respect any project constitution and existing conventions. If the feature has no
Go surface, this discipline is a no-op and you proceed with the stock flow.

### Core Flow

Apply the discipline above to any Go written by the flow below.

{CORE_TEMPLATE}

### Mandatory anti-pattern scan (runs AFTER all task execution)

After the entire core flow above finishes, gate completion on a deterministic
scan of the Go (`.go`) changed during this run.

1. **Review the discipline items** the scan enforces:

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   python3 "$PROJECT_DIR/.specify/presets/parse-dont-validate-go/scripts/py/parse_dont_validate.py" checklist
   ```

   | Rule | Flags | Where |
   |---|---|---|
   | `PDV001` | `any` / `interface{}` in a func signature, struct field, var or type declaration (not `[T any]` constraints) | outside parser modules |
   | `PDV002` | `Unmarshal` / `NewDecoder` from `encoding/json`, `encoding/xml`, `gopkg.in/yaml.v2`/`v3`, `sigs.k8s.io/yaml` | outside parser modules and Unmarshal… method bodies |
   | `PDV003` | `func Is…` / `Has…` / `Validate…` / `Check…` / `Valid…` returning only `bool` from a `string`, `[]byte`, map or `any` input | everywhere |
   | `PDV004` | an unchecked type assertion `x.(T)` (comma-ok and type switches are fine) | outside parser modules |

   A **parser module** is a package named `parse`, `parser`, `codec`, `dto` or
   `wire`, or a file named `*_parse.go` / `*_codec.go`. An
   `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML` method is a parser wherever it lives: the decoding
   calls in its body and `any` in its (interface-fixed) signature are not
   reported. `_test.go` files,
   `vendor/`, `testdata/` and `.specify/` are never scanned, and a generated
   file (`// Code generated … DO NOT EDIT.`) yields no findings.

2. **Scan the changed files.** This is the whole invocation — one command, from
   anywhere in the checkout:

   ```bash
   PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
   python3 "$PROJECT_DIR/.specify/presets/parse-dont-validate-go/scripts/py/parse_dont_validate.py" scan --new-only
   ```

   With no paths the script inspects the git change set — working-tree changes
   **plus** work already committed on the current branch, so the gate still
   fires even if a post-implement hook has committed the implementation. It
   anchors at the git worktree root itself, so it cannot silently scan one file
   because you started in a subdirectory. `--new-only` re-scans the base ref's
   copy of the same files and subtracts every finding that reproduces there, so
   what you get back is what *this run* introduced — do not hand-verify findings
   against `main` yourself. Pass explicit paths/dirs to narrow, or
   `--base <ref>` to pin the branch base (needed only when the base cannot be
   auto-detected; `--new-only` exits `3` and says so).

   Drop `--new-only` to see the pre-existing findings too — informative, but
   never a reason to hold up this feature.

   **A scan that examined nothing never exits zero.** Exit `2` is a bad
   invocation (an unknown option, `--base` with no ref); exit `3` is a scan that
   could not run (a Go file it cannot lex — an unterminated string, raw string,
   rune or comment, unbalanced brackets — paths that resolved to no Go file, a
   cwd outside any git worktree); exit `4` is an empty *input* — the change set
   holds no Go. Read the message and fix the call.

   The scanner is a Python 3.11+ script run by `python3`; it needs no Go
   toolchain. If the shell reports `python3: command not found` (exit `127`) the
   gate never ran — install Python 3.11+ and re-run, never report it as a pass.
   It is a lexer, not go/ast: it blanks comments and literal contents before
   matching, so a pattern inside a comment or string is never a finding. Inside
   a function body it flags `any` only on a `var`/`type` line or in a func
   literal's signature, and it recognises comma-ok only on one line. If it exits
   `3` on a file that `go build` accepts, report that instead of editing the
   code to please it.

3. **Resolve every finding.** For each reported `PDVxxx`, either:
   - **Fix it** — replace the validator / `any` / stray `Unmarshal` / bare
     assertion with a parser that returns a precise type or an error (this is
     the default and preferred outcome), or
   - **Waive it at the boundary** — if the finding is legitimate raw handling
     *inside a parser* the scanner did not recognise as one (a `ParseX`
     constructor outside a parser module that must decode raw JSON, say), add a
     `// parse-dont-validate: allow PDVxxx (<reason>)` comment on that line or
     the line above. Waive only at the trusted parser boundary; a waiver
     anywhere else is the bug this preset exists to catch.

   Re-run `scan --new-only` until it **exits zero, or exits `4` on a run you have
   confirmed wrote no Go** (the "verified empty input" case below). Those two
   are the only outcomes you may report completion on.

**The verified empty-input case.** If the run produced no Go, `scan` exits `4`
saying nothing was scanned. That is the one non-zero exit you may proceed past,
and only after checking the change set yourself and confirming it really holds
no `.go` file outside `_test.go`, `vendor/` and `testdata/`. Wherever the rest
of this section says "exits zero", read it as "exits zero, or exits `4`
verified this way". If the run *did* write Go, exit `4` means the invocation is
wrong, not that the gate passed — fix the call and re-run.

## Failure Policy

- A non-zero exit from `parse_dont_validate.py scan --new-only` is a hard stop on
  reporting completion, with the single verified exit-`4` exception above. Exit
  `1` means findings: fix the flagged code or add a boundary waiver, then
  re-scan. Exits `2`/`3` mean the gate never ran — fix the invocation or the
  environment and run it; they are not a pass. Exit `4` means nothing was
  scanned, which is a pass only for a run you have confirmed wrote no Go;
  report it as such rather than reporting a zero exit.
- Do not silence a finding by deleting the offending line's functionality, by
  hiding the pattern from the scanner (renaming a file to `*_parse.go` or a
  package to `parser` when it is not one, moving code into `_test.go` or
  `testdata/`, adding a `Code generated` header to hand-written code), or by
  waiving outside a parser. The point is a real parser at the boundary, not a
  green scan.
- If the feature has no Go, do not fabricate parsing work — the gate is a
  no-op.

## Completion Report

On success, include:
- The normal `/speckit-implement` completion summary from the core flow.
- Whether the parse-don't-validate scan ran and that it exited zero — or, for a
  run with no Go, that it exited `4` and that you confirmed the change set
  holds no such file. State which of the two it was; never claim a zero exit
  for the exit-`4` case.
- Any findings that were fixed (what became a parser) and any that were waived
  at a parser boundary (with the reason).
