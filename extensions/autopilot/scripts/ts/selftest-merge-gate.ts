#!/usr/bin/env bun
// autopilot extension: selftest-merge-gate.ts — checks merge-gate.ts's decision and config reader.
// Usage: bun extensions/autopilot/scripts/ts/selftest-merge-gate.ts
import { decide, listKey } from "./merge-gate.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const starts = (got: string, want: string, name: string) => eq(got.startsWith(want), true, `${name} (${got})`);

// config reader
eq(listKey("merge_on_green_labels: [chore, 'docs']\n", "merge_on_green_labels"), ["chore", "docs"], "inline list");
eq(listKey("merge_on_green_labels: []\n", "merge_on_green_labels"), [], "empty inline list");
eq(listKey("merge_on_green_labels:\n  - chore # small\n  # c\n  - docs\nother: 1\n", "merge_on_green_labels"), ["chore", "docs"], "block list");
eq(listKey("other: [x]\n", "merge_on_green_labels"), [], "absent key");
eq(listKey("# merge_on_green_labels: [chore]\n", "merge_on_green_labels"), [], "commented-out key is off");
eq(listKey("merge_on_green_never_paths:\n- infra/**\n- .github/**\n", "merge_on_green_never_paths"), ["infra/**", ".github/**"], "flush-left block list");
eq(listKey("merge_on_green_never_paths: \"infra/**\"\n", "merge_on_green_never_paths"), ["infra/**"], "single scalar");
eq(listKey("merge_on_green_never_paths: [\"{infra,ops}/**\", x]\n", "merge_on_green_never_paths"), ["{infra,ops}/**", "x"], "brace group kept whole");
eq(listKey("merge_on_green_never_paths: [\n  infra/**,\n]\n", "merge_on_green_never_paths"), null, "multi-line bracket list is refused, not empty");
eq(listKey("merge_on_green_labels:\nother: 1\n", "merge_on_green_labels"), [], "empty key is off");
eq(listKey("merge_on_green_never_paths:\r\n  - infra/**\r\n", "merge_on_green_never_paths"), ["infra/**"], "CRLF block list");
eq(listKey("merge_on_green_never_paths:\n  [ \"infra/**\" ]\n", "merge_on_green_never_paths"), null, "next-line bracket list is refused");
eq(listKey("merge_on_green_never_paths: >\n  infra/**\n", "merge_on_green_never_paths"), null, "block scalar is refused");
eq(listKey("merge_on_green_never_paths: []\nmerge_on_green_never_paths: [infra/**]\n", "merge_on_green_never_paths"), null, "duplicate key is refused");

// decision
const on = { labels: ["chore"], neverPaths: ["infra/**", ".github/**"] };
const green = [{ state: "SUCCESS" }, { state: "SKIPPED" }];
starts(decide({ labels: [], neverPaths: [] }, ["chore"], ["a.ts"], green), "DRAFT: merge-on-green is off", "off by default");
eq(decide(on, ["Chore", "p3"], ["src/a.ts"], green), "MERGE: ok", "labelled chore, clean paths, green");
starts(decide(on, ["chore", "epic"], ["src/a.ts"], green), "DRAFT: issue is labelled epic", "epic never merges");
starts(decide(on, ["chore", "on-hold"], ["src/a.ts"], green), "DRAFT: issue is labelled on-hold", "on-hold never merges");
starts(decide(on, ["feature"], ["src/a.ts"], green), "DRAFT: issue carries none of chore", "unlisted label");
starts(decide(on, ["chore"], ["src/a.ts", "infra/main.tf"], green), "DRAFT: infra/main.tf matches", "infrastructure path");
starts(decide(on, ["chore"], ["src/a.ts"], []), "DRAFT: no CI check succeeded", "no checks is not green");
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "SKIPPED" }, { state: "NEUTRAL" }]), "DRAFT: no CI check succeeded", "skipped-only is not green");
starts(decide(on, ["chore"], ["a/b/infra/x"], green), "MERGE: ok", "infra/** is anchored at the root");
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "SUCCESS" }, { state: "IN_PROGRESS" }]), "DRAFT: 1 check(s) not green", "pending check");
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "FAILURE" }]), "DRAFT: 1 check(s) not green (FAILURE)", "failed check");
const T = "2026-12-12T12:00:00Z";
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "SUCCESS", completedAt: "2026-12-12T11:59:00Z" }, { state: "SKIPPED", completedAt: "2026-12-12T11:58:00Z" }], T), "DRAFT: 1 check(s) skipped before the PR was ready", "draft-time SKIPPED is a leftover");
eq(decide(on, ["chore"], ["src/a.ts"], [{ state: "SUCCESS", completedAt: "2026-12-12T12:03:00Z" }, { state: "SKIPPED", completedAt: "2026-12-12T12:01:00Z" }], T), "MERGE: ok", "ready-time SKIPPED counts");

console.log(failures ? `merge-gate selftest: ${failures} FAILED` : "merge-gate selftest: ok");
process.exit(failures ? 1 : 0);
