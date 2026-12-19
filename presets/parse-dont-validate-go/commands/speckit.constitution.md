---
description: "Enforce a mandatory Parse, Don't Validate — Go constitution section"
strategy: "wrap"
---

## User Input

```text
$ARGUMENTS
```

You MUST consider the user input before proceeding.

## Wrapper Layer

This preset wraps `/speckit-constitution` (and any inner wrapper the core-flow
seam expands to). It adds exactly one thing: it enforces a canonical
**Parse, Don't Validate — Go** section in `.specify/memory/constitution.md`
after the core flow has written it. It does not otherwise change the workflow.

Other presets may stack the same way and inject their own governance sections.
Never assume this preset owns the whole document. In particular, the sibling
presets inject their own sections for the other languages: `parse-dont-validate`
(TypeScript/Python) titles its section `Parse, Don't Validate (MANDATORY)` and
`parse-dont-validate-ios` titles its section
`Parse, Don't Validate — Swift (MANDATORY)`. A polyglot project (a Go service
beside a TypeScript web app or a Swift app) installs two or all three. Those
sections are **not** this layer's: never match, rewrite, merge, or remove them.
The principles coexist.

### Core Flow

{CORE_TEMPLATE}

## Enforcement Rules (MANDATORY — after the core flow)

Once the entire core flow above has completed and the constitution has been
written, ensure the canonical section below exists **exactly once**.

- **Match on the exact section title, not on its number.** A section counts as
  already present if its heading ends with
  `Parse, Don't Validate — Go (MANDATORY)`, whatever roman numeral it currently
  carries. A heading ending in plain `Parse, Don't Validate (MANDATORY)` or in
  `Parse, Don't Validate — Swift (MANDATORY)` does **not** match — those are the
  sibling presets' sections (see above). Replace the matching section's entire
  body with the canonical text below, keeping its existing number.
- If no such section exists, insert it as a new numbered principle section,
  after the last existing numbered principle section, preserving all other
  constitution content.
- **Renumber all numbered principle sections sequentially** (`### I.`,
  `### II.`, `### III.`, …) in document order after inserting. Another preset
  stacked on this command injects its own section the same way, so the numeral
  in the canonical text below is a placeholder — the final numbering is
  whatever sequential position the section lands in. Never emit two sections
  with the same numeral.
- Do not weaken, paraphrase, or omit any of the constraints.
- Do not remove or reword a governance section injected by another preset.

### Re-run the core flow's bookkeeping if this layer changed anything

The core flow performs its semantic-version bump, Sync Impact Report, validation,
and final user summary **before** this layer runs, so a section inserted or
rewritten above is invisible to all of it. Left alone, the constitution's
governance metadata contradicts its own contents — the classic case being a
constitution that already carried a sibling preset's section, so the core flow
saw "no change" while this layer went on to add a whole new principle.

First decide what this layer actually did:

- **No change** — the section was already present and its body already matched
  the canonical text verbatim. Do nothing further; skip the rest of this section.
  A re-run must not bump the version.
- **Body-only change** — the section existed and its body was replaced, or the
  only difference is renumbering. This is a `PATCH`-level change.
- **New principle added** — no such section existed and one was inserted. This
  is at least a `MINOR` change.

Then repeat the core flow's finalization steps for that change, in the same file:

1. **Version.** Re-derive `CONSTITUTION_VERSION` under the core flow's own
   semver rules, treating an added principle as `MINOR` and a body-only edit as
   `PATCH`. **Bump at most once per run.** If this run's Sync Impact Report
   already records a bump of equal or greater significance — because the core
   flow bumped, or because another stacked preset's layer already did — do not
   bump again; record your change under that existing version. Two stacked
   presets each adding a principle is one `MINOR` bump, not two.
2. **Sync Impact Report.** Update the HTML comment at the top of the file so it
   describes the constitution as it now stands: list this section under added or
   modified principles, and correct the `old → new` version line if step 1
   changed it. Amend the existing report; do not prepend a second one.
3. **`LAST_AMENDED_DATE`.** Set it to today if it is not already today's date.
4. **Validation.** Re-run the core flow's validation checks over the final file —
   the version line matches the report, no unexplained bracket tokens, dates are
   ISO `YYYY-MM-DD`, and principle numbering is sequential with no duplicates.
5. **Summary.** The core flow already reported a version and rationale to the
   user. If step 1 changed either, correct it in your final summary and say
   which section caused the change, so the user is not told a version that is no
   longer in the file.

## Canonical Section (body MUST be present verbatim)

The roman numeral below is a placeholder; the body is what must appear verbatim.

### I. Parse, Don't Validate — Go (MANDATORY)

Untrusted data MUST be parsed into precise domain types at the boundary, never
merely validated and passed along as loose primitives. A validator answers
"is this ok?" and discards the answer the instant it returns; a parser returns a
more precise type that carries the proof forward. The type system MUST carry the
proof, not the programmer's memory. This principle applies to every Go package
in the module.

- **Untrusted data stays at the boundary**: Data entering the program from
  outside (HTTP request bodies, query strings and headers, files, environment
  variables, flags, message-queue payloads, database rows, RPC responses) MUST
  stay raw — `[]byte`, `string`, `io.Reader` — only until a parser has run, and
  only inside that parser. `any` / `interface{}` and `map[string]any` are
  prohibited in domain signatures, struct fields and declarations, and
  `json.Unmarshal` / `json.NewDecoder` (and their xml/yaml counterparts) are
  confined to parser modules — a package named `parse`, `parser`, `codec`, `dto`
  or `wire`, or a file named `*_parse.go` / `*_codec.go` — and to the bodies of
  `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML` methods, which are parsers wherever they live.
- **Domain types**: Values the program has earned the right to trust MUST be
  encoded as distinct defined types (e.g. `type UserID string`,
  `type Email struct{ raw string }`), not bare `string`/`int`. A type whose
  invariant matters MUST keep its fields unexported so the only way to obtain
  one outside its package is its parser.
- **Parsers, not validators**: A parser is a constructor
  `func ParseX(raw …) (X, error)` (or an `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML`
  method) that returns the domain type or an error. Boolean
  `IsValidX` / `ValidateX` / `CheckX` functions returning only `bool` from a
  raw input are prohibited.
- **No forged or panicking conversions**: A type assertion MUST use the
  comma-ok form or a type switch; a bare `x.(T)` panics on bad input. A parse
  failure MUST surface as an `error`, never a panic.
- **No shotgun parsing**: A given piece of data MUST be parsed once, at its
  boundary. Re-checking already-parsed values with scattered defensive `if`
  statements is prohibited.

## Output

The core flow writes `.specify/memory/constitution.md`. This layer edits that
file in place to enforce the section above, leaving every other section — including
governance sections injected by other stacked presets — untouched.
