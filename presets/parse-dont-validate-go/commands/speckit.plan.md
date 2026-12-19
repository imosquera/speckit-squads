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

### Mandatory "Parse Boundaries — Go" section

After the core flow has produced `plan.md`, add a
**`## Parse Boundaries — Go`** section to it. This section makes the *parse,
don't validate* discipline a design decision rather than a write-time
afterthought.

The heading is titled per language, like the constitution principles: the
sibling presets write their own sections (`parse-dont-validate` for
TypeScript/Python writes `## Parse Boundaries`, `parse-dont-validate-ios` writes
its own), and a polyglot plan carries one per language. This layer owns
`## Parse Boundaries — Go` only. Match it by that exact title and, on a re-run,
replace its body in place; never write inside, rewrite, merge, or remove any
other section, including another language's `## Parse Boundaries…`.

Apply this gate when the feature is implemented in Go. If the feature has no Go
surface, write `## Parse Boundaries — Go` with a single line
"N/A — no Go in this feature" — inside that section only — and continue.

For a Go feature, the section MUST enumerate:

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
   `UnmarshalJSON`/`UnmarshalText`/`UnmarshalYAML`/`UnmarshalXML` method when the type is decoded straight out of a payload.
   Each returns the domain type or an `error`; none returns a bare `bool`,
   panics, or leaves callers to re-check. Name the package or file that owns
   each parser: `json.Unmarshal`/`json.NewDecoder` (and xml/yaml), `any` and
   unchecked type assertions live only in a parser module — a package named
   `parse`, `parser`, `codec`, `dto` or `wire`, or a file named
   `*_parse.go` / `*_codec.go` — or, for the decoding calls, in the body of an
   Unmarshal… method, which is a parser wherever it lives.
4. **Decoding strategy** — decode into wire DTO structs inside a parser
   package and map them into domain types (preferred), or give domain types
   Unmarshal… methods that parse — and why. Either way the code that *receives*
   the payload (an HTTP handler, a queue consumer) calls the parser
   (`wire.DecodeUser(body)`, `ParseEmail`) and never `json.Unmarshal` /
   `json.NewDecoder(r.Body).Decode` itself: outside a parser module that call is
   flagged by the `/speckit-implement` gate (`PDV002`) even when it decodes into
   a domain type. Prefer what the project already uses over new hand-rolled
   `map[string]any` walking.

Do not write the blanket sentence "inputs are validated" — that is the exact
anti-pattern this section exists to replace. Name the parser, its input, and its
output type.

## Failure Policy

- A Go feature whose `plan.md` lacks a substantive `## Parse Boundaries — Go`
  section (boundaries + domain types + parsers) is incomplete.
  Fill it in before finishing the command.
- Downstream `/speckit-implement` (under this preset) will scan the written code
  against this design; a plan that hand-waves the boundaries will surface as
  scan findings later.

## Completion Report

On success, include:
- Confirmation that `plan.md` has a `## Parse Boundaries — Go` section (or that
  it is N/A for a feature with no Go).
- A one-line summary of the boundaries, domain types, and parsers identified.
- The normal stock `/speckit-plan` completion summary.
