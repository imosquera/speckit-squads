#!/usr/bin/env bun
// autopilot extension: selftest-claim-issue.ts — checks claim-issue.ts's race check, no gh calls.
// Usage: bun extensions/autopilot/scripts/ts/selftest-claim-issue.ts
import { decide, newestClaim, verdictLine } from "./claim-issue.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};

const T1 = "2026-12-12T10:00:00Z";
const T2 = "2026-12-12T11:00:00Z";
const a = { at: T1, by: "alice" };
const b = { at: T2, by: "bob" };

// timeline output reader
eq(newestClaim(""), null, "empty output is unreadable");
eq(newestClaim(`${T1}\talice\n${T2}\tbob\n`), b, "newest event is the last line, across pages");
eq(newestClaim(`${T1}\t\n`), { at: T1, by: "" }, "missing actor");
eq(newestClaim('{"message":"Not Found","status":"404"}\n'), null, "error body is not an event");

// decision
eq(decide(null, b), { claimed: true, checked: true }, "no prior claim: our add made the event");
eq(decide(a, b), { claimed: true, checked: true }, "new event after the edit: no race, ours");
eq(decide(a, { at: T1, by: "alice" }), { claimed: false, holder: a }, "race: unchanged event means another run holds it");
eq(decide(null, null), { claimed: true, checked: false }, "unreadable timeline both times: proceed");
eq(decide(a, null), { claimed: true, checked: false }, "unreadable after the edit: proceed");

// output
eq(verdictLine("42", decide(a, b), "r1"), "CLAIMED: #42 (run r1)", "claimed line");
eq(verdictLine("42", decide(null, null)), "CLAIMED: #42 — timeline unreadable, race check skipped", "unchecked claim line");
eq(verdictLine("42", decide(a, a)), `YIELD: #42 was already claimed by another run at ${T1} by alice — yielding`, "yield line names who");

console.log(failures ? `claim-issue selftest: ${failures} FAILED` : "claim-issue selftest: ok");
process.exit(failures ? 1 : 0);
