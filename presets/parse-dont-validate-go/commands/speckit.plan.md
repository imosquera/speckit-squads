---
description: "Require the plan to name trust boundaries and parsers up front"
strategy: "wrap"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Behavior

Execute the canonical stock `/speckit-plan` flow with **one mandatory gate**: a
Parse boundary design section in the generated `plan.md`.

### Core Flow

Run the core plan flow first so that `plan.md` exists before the gate is applied.

{CORE_TEMPLATE}

### Mandatory "Parse Boundaries" section

After the core flow has produced `plan.md`, make sure it has a
**`## Parse Boundaries`** section, and put the Go half of it under a
**`### Go`** subsection. This section makes the *parse, don't validate*
discipline a design decision rather than a write-time afterthought.

The sibling presets (`parse-dont-validate` for TypeScript/Python,
`parse-dont-validate-ios` for Swift) write the same `## Parse Boundaries`
heading. If one of them already wrote it, add `### Go` inside the existing
section rather than a second `## Parse Boundaries`, and never rewrite or remove
their content.

Apply this gate when the feature is implemented in Go. If the feature has no Go
surface, write `### Go` with a single line "N/A — no Go in this feature" and
continue.

For a Go feature, the subsection MUST enumerate:

1. **Trust boundaries** — every point where untrusted data enters the feature
   (HTTP handlers: body, path and query parameters, headers; gRPC/RPC
   responses; files; environment variables and flags; queue and webhook
   payloads; database rows; third-party client callbacks). Each entry names the
   raw input (`[]byte`, `string`, `io.Reader`, `url.Values`, `*http.Request`)
   and states that it stays raw only until its parser runs — never passed on
   as `any` or `map[string]any`.
2. **Domain types** — the precise types the feature earns the right to trust
   (e.g. `Email`, `UserID`), each a defined type rather than a bare
   `string`/`int`: `type UserID string` for an identifier with no invariant
   beyond its kind, or a struct with **unexported fields**
   (`type Email struct{ raw string }`) when the invariant matters, so code
   outside the package cannot build one without its parser. Every domain
   primitive that could be confused with another (`UserID` vs `OrderID`) is
   called out as its own type.
3. **Parsers** — for each boundary, the constructor that maps the raw input to a
   domain type: `func ParseEmail(s string) (Email, error)`, or an
   `UnmarshalJSON`/`UnmarshalText` method when the type is decoded straight out
   of a payload. Each returns the domain type or an `error`; none returns a bare
   `bool`, panics, or leaves callers to re-check. Name the package or file that
   owns each parser: `json.Unmarshal`/`json.NewDecoder` (and xml/yaml), `any`
   and unchecked type assertions live only in a parser module — a package named
   `parse`, `parser`, `codec`, `dto` or `wire`, or a file named
   `*_parse.go` / `*_codec.go`.
4. **Decoding strategy** — decode into wire DTO structs inside the parser module
   and map them into domain types, or decode straight into domain types whose
   `UnmarshalJSON` parses — and why. Prefer what the project already uses over
   new hand-rolled `map[string]any` walking.

Do not write the blanket sentence "inputs are validated" — that is the exact
anti-pattern this section exists to replace. Name the parser, its input, and its
output type.

## Failure Policy

- A Go feature whose `plan.md` lacks a substantive `### Go` subsection under
  `## Parse Boundaries` (boundaries + domain types + parsers) is incomplete.
  Fill it in before finishing the command.
- Downstream `/speckit-implement` (under this preset) will scan the written code
  against this design; a plan that hand-waves the boundaries will surface as
  scan findings later.

## Completion Report

On success, include:
- Confirmation that `plan.md` has a `### Go` subsection under
  `## Parse Boundaries` (or that it is N/A for a feature with no Go).
- A one-line summary of the boundaries, domain types, and parsers identified.
- The normal stock `/speckit-plan` completion summary.
