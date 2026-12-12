#!/usr/bin/env bun
// autopilot extension: selftest-dep-on-remote.ts — checks dep-on-remote.ts's decision and parsers.
// No real git or gh: the lookups are stand-ins.
// Usage: bun extensions/autopilot/scripts/ts/selftest-dep-on-remote.ts
import { branchMatches, check, decide, parseLsRemote, parsePrList, PR_SEARCH_CAP, type Pr } from "./dep-on-remote.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const starts = (got: string, want: string, name: string) => eq(got.startsWith(want), true, `${name} (${got})`);
const pr = (o: Partial<Pr>): Pr => ({ number: 9, state: "OPEN", title: "", body: "", headRefName: "x", ...o });

// branch matching: anchored to a `/` segment, zero-padded form included
eq(branchMatches(143, "143-park-on-unpushed"), true, "N-slug");
eq(branchMatches(82, "082-signup"), true, "zero-padded NNN-slug");
eq(branchMatches(143, "feat/143-x"), true, "prefixed segment");
eq(branchMatches(143, "1143-x"), false, "longer number is another issue");
eq(branchMatches(143, "v2.143-x"), false, "number mid-segment");
eq(branchMatches(143, "143"), false, "bare number is not a feature branch");

// decision
starts(decide(143, ["main", "143-dep"], []), "ON_REMOTE: #143 branch origin/143-dep", "pushed branch");
starts(decide(143, ["main"], [pr({ number: 7, title: "#143: thing" })]), "ON_REMOTE: #143 PR #7 (open", "open PR by title");
starts(decide(143, ["main"], [pr({ state: "MERGED", body: "Closes #143" })]), "ON_REMOTE: #143 PR #9 (merged", "merged PR, branch deleted");
starts(decide(143, ["main"], [pr({ headRefName: "143-dep" })]), "ON_REMOTE: #143 PR #9", "PR found by its head branch");
starts(decide(143, ["main"], [pr({ state: "CLOSED", title: "#143: thing" })]), "NOT_ON_REMOTE: #143", "closed-unmerged PR does not count");
starts(decide(143, ["main"], [pr({ title: "fix HTTP 143 and #1430" })]), "NOT_ON_REMOTE: #143", "bare number and #1430 are not #143");
starts(decide(143, ["main"], []), "NOT_ON_REMOTE: #143", "nothing on the remote");
starts(decide(143, null, []), "UNKNOWN: #143 git ls-remote", "ls-remote failed is not on the remote");
starts(decide(143, ["main"], null), "UNKNOWN: #143 no pushed branch, and gh pr list failed", "gh failed is not on the remote");
starts(decide(143, null, null), "UNKNOWN: #143", "both failed");
const full = Array.from({ length: PR_SEARCH_CAP }, (_, i) => pr({ number: i, title: "about 143" }));
starts(decide(143, ["main"], full), "UNKNOWN: #143 no pushed branch, and the PR search came back full", "truncated search proves nothing");
starts(decide(143, null, [pr({ title: "#143: x" })]), "ON_REMOTE: #143 PR", "a found PR wins over a failed ls-remote");

// parsers
eq(parseLsRemote([0, "abc\trefs/heads/main\ndef\trefs/heads/feat/143-x\nghi\trefs/tags/v1\n"]), ["main", "feat/143-x"], "ls-remote heads only");
eq(parseLsRemote([128, ""]), null, "ls-remote failure");
eq(parseLsRemote([0, ""]), [], "empty remote");
eq(parsePrList([0, "[]"]), [], "no PRs");
eq(parsePrList([0, ""]), [], "empty output");
eq(parsePrList([1, "[]"]), null, "gh failure");
eq(parsePrList([0, "{\"message\":\"rate limited\"}"]), null, "non-list payload");
eq(parsePrList([0, "[1]"]), null, "list of non-PRs");
eq(parsePrList([0, "not json"]), null, "unparseable");

// end to end through the io seam
const io = (ls: [number, string], prs: [number, string]) => ({ lsRemote: () => ls, prList: () => prs });
starts(check(143, io([0, "a\trefs/heads/main\n"], [0, "[]"])), "NOT_ON_REMOTE: #143", "check: unpushed, no PR");
starts(check(143, io([0, "a\trefs/heads/143-dep\n"], [1, ""])), "ON_REMOTE: #143 branch", "check: pushed branch, gh down");
starts(check(143, io([0, "a\trefs/heads/main\n"], [1, ""])), "UNKNOWN: #143", "check: gh down, no branch");

console.log(failures ? `dep-on-remote selftest: ${failures} FAILED` : "dep-on-remote selftest: ok");
process.exit(failures ? 1 : 0);
