#!/usr/bin/env bun
// autopilot extension: selftest-claim-issue.ts — checks claim-issue.ts's race check, no gh calls.
// Usage: bun extensions/autopilot/scripts/ts/selftest-claim-issue.ts
import { claimToRelease, decide, newestClaim, UNREADABLE, verdictLine } from "./claim-issue.ts";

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
eq(newestClaim(""), null, "empty output: no event");
eq(newestClaim(`${T1}\talice\n${T2}\tbob\n`), b, "newest event is the last line, across pages");
eq(newestClaim(`${T1}\t\n`), { at: T1, by: "" }, "missing actor");
eq(newestClaim('{"message":"Not Found","status":"404"}\n'), null, "error body is not an event");
eq(newestClaim('{"message":"Not Found","status":"404"}', 1), UNREADABLE, "failed gh call is unreadable");
eq(newestClaim(`${T1}\talice\n{"message":"Server Error","status":"502"}`, 1), UNREADABLE, "partial pagination failure is unreadable, not page 1's event");

// decision
eq(decide(null, b), { claimed: true, checked: true }, "no prior claim: our add made the event");
eq(decide(a, b), { claimed: true, checked: true }, "new event after the edit: no race, ours");
eq(decide(a, { at: T1, by: "alice" }), { claimed: false, holder: a }, "race: unchanged event means another run holds it");
eq(decide(null, null), { claimed: true, checked: false }, "unreadable timeline both times: proceed");
eq(decide(a, null), { claimed: true, checked: false }, "no event after the edit: proceed unchecked");
eq(decide(a, UNREADABLE), { claimed: true, checked: false }, "partial read after the edit: proceed unchecked, not checked");
eq(decide(UNREADABLE, b), { claimed: true, checked: false }, "failed read before the edit: proceed unchecked");
eq(decide(UNREADABLE, UNREADABLE), { claimed: true, checked: false }, "both reads failed: proceed unchecked");

// output
eq(verdictLine("42", decide(a, b), "r1"), "CLAIMED: #42 (run r1)", "claimed line");
eq(verdictLine("42", decide(null, null)), "CLAIMED: #42 — timeline unreadable, race check skipped", "unchecked claim line");
eq(verdictLine("42", decide(a, a)), `YIELD: #42 was already claimed by another run at ${T1} by alice — yielding`, "yield line names who");

// wrapper exit handler: unclaim only what this run recorded
eq(claimToRelease(null), "", "no claim file: leave the label (yielded, failed, or never claimed)");
eq(claimToRelease(""), "", "empty claim file: leave the label");
eq(claimToRelease("42\n"), "42", "recorded claim: release it");
eq(claimToRelease("garbage"), "", "unreadable record: leave the label");

console.log(failures ? `claim-issue selftest: ${failures} FAILED` : "claim-issue selftest: ok");
process.exit(failures ? 1 : 0);
