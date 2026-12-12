#!/usr/bin/env bun
// autopilot extension: claim-issue.ts — claim an issue for this run, or yield (issue #147).
//
// The SINGLE writer of `autopilot:claimed` (Step 1 of speckit.autopilot.run.md).
// `gh issue edit --add-label` is not a compare-and-swap: adding a label that is
// already there is a silent no-op. GitHub records a `labeled` timeline event only
// when the label is actually added, so the newest such event is read before and
// after the edit; if it did not change, our add was the no-op and the standing
// claim belongs to another run. An unreadable timeline (no network, a token
// without the scope) means proceed: the check is an added layer, and losing it is
// no worse than the state before it existed.
//
// Usage: claim-issue.ts <issue-number> [--run-id <id>]
//   --run-id: tags the output line so a log names which run claimed.
// Prints one line. Exit 0 `CLAIMED: #N ...` (the claim is ours — remove it on every
// exit path); 1 `YIELD: ...` (another run holds it — leave its label alone) or
// `FAILED: ...` (the label write failed — stop, nothing to remove).

export {}; // a module, so its top-level names stay file-local

const LABEL = "autopilot:claimed";
const USAGE = "usage: claim-issue.ts <issue-number> [--run-id <id>]";

/** A `labeled autopilot:claimed` event: when, and by whom ("" when unknown). */
export type ClaimEvent = { at: string; by: string };

/**
 * The newest claim event in `gh api --paginate --jq` output (one
 * `<created_at>\t<login>` line per event, oldest first), or null when there is
 * none or the output is unreadable. Lines that don't start with a timestamp are
 * ignored, so an error body never reads as an event.
 */
export function newestClaim(out: string): ClaimEvent | null {
  let last: ClaimEvent | null = null;
  for (const line of out.split("\n")) {
    const [at = "", by = ""] = line.trim().split("\t");
    if (/^\d{4}-\d\d-\d\dT/.test(at)) last = { at, by };
  }
  return last;
}

export type Verdict = { claimed: true; checked: boolean } | { claimed: false; holder: ClaimEvent };

/**
 * Was the add ours? Only an unchanged, readable newest event means it was a
 * no-op on somebody else's claim. An empty read after the edit (unreadable, or
 * both empty) proceeds unchecked.
 */
export function decide(before: ClaimEvent | null, after: ClaimEvent | null): Verdict {
  if (!after) return { claimed: true, checked: false };
  if (before && after.at === before.at) return { claimed: false, holder: after };
  return { claimed: true, checked: true };
}

export function verdictLine(n: string, v: Verdict, runId = ""): string {
  const run = runId ? ` (run ${runId})` : "";
  if (!v.claimed)
    return `YIELD: #${n} was already claimed by another run at ${v.holder.at}${v.holder.by ? ` by ${v.holder.by}` : ""} — yielding${run}`;
  return `CLAIMED: #${n}${run}${v.checked ? "" : " — timeline unreadable, race check skipped"}`;
}

if (import.meta.main) {
  const args = process.argv.slice(2);
  let n = "";
  let runId = "";
  for (let i = 0; i < args.length; i++) {
    const a = args[i]!;
    if (a === "--run-id" && i + 1 < args.length) runId = args[++i]!;
    else if (!n && !a.startsWith("-")) n = a.replace(/^#/, "");
    else {
      console.error(USAGE);
      process.exit(2);
    }
  }
  if (!/^\d+$/.test(n)) {
    console.error(USAGE);
    process.exit(2);
  }

  const fail = (): never => {
    console.log(`FAILED: claim failed on #${n} — stopping rather than risk a collision`);
    process.exit(1);
  };
  if (!Bun.which("gh")) fail();

  const readClaim = (): ClaimEvent | null => {
    const r = Bun.spawnSync(["gh", "api", `repos/{owner}/{repo}/issues/${n}/timeline`, "--paginate", "--jq",
      `.[] | select(.event=="labeled" and .label.name=="${LABEL}") | [.created_at, (.actor.login // "")] | @tsv`],
      { stdout: "pipe", stderr: "ignore" });
    return newestClaim(r.stdout.toString());
  };

  Bun.spawnSync(["gh", "label", "create", LABEL, "--color", "0075ca",
    "--description", "Autopilot is actively working this issue"], { stdout: "ignore", stderr: "ignore" });
  const before = readClaim();
  if (Bun.spawnSync(["gh", "issue", "edit", n, "--add-label", LABEL], { stdout: "ignore", stderr: "inherit" }).exitCode !== 0) fail();
  const v = decide(before, readClaim());
  console.log(verdictLine(n, v, runId));
  process.exit(v.claimed ? 0 : 1);
}
