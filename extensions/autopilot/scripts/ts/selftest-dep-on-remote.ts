#!/usr/bin/env bun
// autopilot extension: selftest-dep-on-remote.ts — checks dep-on-remote.ts's decision and parsers.
// No real git or gh: the lookups are stand-ins.
// Usage: bun extensions/autopilot/scripts/ts/selftest-dep-on-remote.ts
import { branchMatches, check, decide, type LinkedPr, type Links, parseLinks, parseLsRemote } from "./dep-on-remote.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const starts = (got: string, want: string, name: string) => eq(got.startsWith(want), true, `${name} (${got})`);
const pr = (o: Partial<LinkedPr>): LinkedPr =>
  ({ number: 9, state: "OPEN", headRefName: "143-dep", baseRefName: "main", isCrossRepository: false, ...o });
const links = (prs: LinkedPr[], truncated = false): Links => ({ defaultBranch: "main", prs, truncated });

// branch matching: anchored to a `/` segment, zero-padded form included
eq(branchMatches(143, "143-park-on-unpushed"), true, "D-slug");
eq(branchMatches(82, "082-signup"), true, "zero-padded DDD-slug");
eq(branchMatches(143, "feat/143-x"), true, "prefixed segment");
eq(branchMatches(143, "1143-x"), false, "longer number is another issue");
eq(branchMatches(143, "v2.143-x"), false, "number mid-segment");
eq(branchMatches(143, "143"), false, "bare number is not a feature branch");

// decision: only work merged into the base lets the run go on
starts(decide(143, links([pr({ number: 7, state: "MERGED" })]), ["main"]), "MERGED: #143 PR #7 merged into main", "linked PR merged");
starts(decide(143, links([pr({ state: "CLOSED", headRefName: "143-a" }), pr({ number: 8, state: "MERGED" })]), []), "MERGED: #143 PR #8", "merged wins over closed");
starts(decide(143, links([pr({ number: 7 })]), ["main", "143-dep"]), "PENDING: #143 waiting on #143's PR #7 to merge", "linked PR open");
starts(decide(143, links([pr({ number: 7 })]), null), "PENDING: #143 waiting on #143's PR #7", "open PR needs no ls-remote");
starts(decide(143, links([pr({ state: "MERGED", baseRefName: "142-other" })]), []), "PENDING: #143 #143's PR #9 merged into 142-other, not main", "merged into a non-default branch is not on the base");
starts(decide(143, links([]), ["main", "feat/143-dep"]), "PENDING: #143 #143's branch feat/143-dep pushed, no PR", "pushed branch, no PR");
starts(decide(143, links([]), ["main"]), "NOT_ON_REMOTE: #143 blocked on #143: not on the remote", "nothing on the remote");
starts(decide(143, links([pr({ state: "CLOSED", headRefName: "143-dead" })]), ["main", "143-dead"]), "NOT_ON_REMOTE: #143", "branch of a closed, unmerged PR does not count");
starts(decide(143, links([pr({ state: "CLOSED", headRefName: "143-dep", isCrossRepository: true })]), ["main", "143-dep"]), "PENDING: #143 #143's branch 143-dep", "fork PR's head name says nothing about our branch");
// A PR that only mentions #143 is not linked, so it never reaches `links` at all: the
// lookup is GitHub's linkage, not a text search. The same remote with no link stays NOT_ON_REMOTE.
starts(decide(143, links([]), ["main", "151-mentions-see-143"]), "NOT_ON_REMOTE: #143", "open PR whose body says `see #143` does not count");
starts(decide(143, null, ["143-dep"]), "UNKNOWN: #143 could not read the PRs linked", "graphql failed is never MERGED");
starts(decide(143, links([]), null), "UNKNOWN: #143 no merged or open PR is linked to #143, and git ls-remote", "ls-remote failed");
starts(decide(143, links([pr({ state: "CLOSED" })], true), []), "UNKNOWN: #143 more than 50 PRs", "truncated linkage proves nothing");
starts(decide(143, links([pr({ state: "MERGED" })], true), []), "MERGED: #143", "a merged PR on a full page still counts");

// parsers
const gql = (nodes: unknown, extra: object = {}) => JSON.stringify({ data: { repository: {
  defaultBranchRef: { name: "main" },
  issue: { closedByPullRequestsReferences: { pageInfo: { hasNextPage: false }, nodes, ...extra } },
} } });
eq(parseLinks([0, gql([pr({ number: 3 })])]), links([pr({ number: 3 })]), "linkage payload");
eq(parseLinks([0, gql([], { pageInfo: { hasNextPage: true } })])?.truncated, true, "hasNextPage is truncated");
eq(parseLinks([1, gql([])]), null, "gh failure");
eq(parseLinks([0, JSON.stringify({ data: { repository: { defaultBranchRef: { name: "main" }, issue: null } } })]), null, "missing issue");
eq(parseLinks([0, JSON.stringify({ errors: [{ message: "Could not resolve" }] })]), null, "error payload");
eq(parseLinks([0, gql([{ number: 1 }])]), null, "malformed node");
eq(parseLinks([0, "not json"]), null, "unparseable");
eq(parseLsRemote([0, "abc\trefs/heads/main\ndef\trefs/heads/feat/143-x\nghi\trefs/tags/v1\n"]), ["main", "feat/143-x"], "ls-remote heads only");
eq(parseLsRemote([128, ""]), null, "ls-remote failure");
eq(parseLsRemote([0, ""]), [], "empty remote");

// end to end through the io seam
const io = (l: [number, string], ls: [number, string]) => ({ links: () => l, lsRemote: () => ls });
starts(check(143, io([0, gql([])], [0, "a\trefs/heads/main\n"])), "NOT_ON_REMOTE: #143", "check: unpushed, no PR");
starts(check(143, io([0, gql([])], [0, "a\trefs/heads/143-dep\n"])), "PENDING: #143 #143's branch 143-dep", "check: pushed branch");
starts(check(143, io([0, gql([pr({ state: "MERGED" })])], [1, ""])), "MERGED: #143", "check: merged, ls-remote down");
starts(check(143, io([1, ""], [0, "a\trefs/heads/143-dep\n"])), "UNKNOWN: #143", "check: gh down");

console.log(failures ? `dep-on-remote selftest: ${failures} FAILED` : "dep-on-remote selftest: ok");
process.exit(failures ? 1 : 0);
