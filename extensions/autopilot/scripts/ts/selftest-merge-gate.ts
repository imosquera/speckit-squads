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

// decision
const on = { labels: ["chore"], neverPaths: ["infra/**", ".github/**"] };
const green = [{ state: "SUCCESS" }, { state: "SKIPPED" }];
starts(decide({ labels: [], neverPaths: [] }, ["chore"], ["a.ts"], green), "DRAFT: merge-on-green is off", "off by default");
eq(decide(on, ["Chore", "p3"], ["src/a.ts"], green), "MERGE: ok", "labelled chore, clean paths, green");
starts(decide(on, ["chore", "epic"], ["src/a.ts"], green), "DRAFT: issue is labelled epic", "epic never merges");
starts(decide(on, ["chore", "on-hold"], ["src/a.ts"], green), "DRAFT: issue is labelled on-hold", "on-hold never merges");
starts(decide(on, ["feature"], ["src/a.ts"], green), "DRAFT: issue carries none of chore", "unlisted label");
starts(decide(on, ["chore"], ["src/a.ts", "infra/main.tf"], green), "DRAFT: infra/main.tf matches", "infrastructure path");
starts(decide(on, ["chore"], ["src/a.ts"], []), "DRAFT: no CI checks", "no checks is not green");
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "SUCCESS" }, { state: "IN_PROGRESS" }]), "DRAFT: 1 check(s) not green", "pending check");
starts(decide(on, ["chore"], ["src/a.ts"], [{ state: "FAILURE" }]), "DRAFT: 1 check(s) not green (FAILURE)", "failed check");

console.log(failures ? `merge-gate selftest: ${failures} FAILED` : "merge-gate selftest: ok");
process.exit(failures ? 1 : 0);
