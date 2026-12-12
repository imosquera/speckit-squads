#!/usr/bin/env bun
// autopilot extension: merge-gate.ts — may this run merge its own PR? (issue #128)
//
// Merge-on-green is opt-in and off by default: with no `merge_on_green_labels` in
// .specify/extensions/autopilot/autopilot-config.yml, every run stops at a draft PR.
// This script answers only the mechanical half — config, labels, paths, CI checks.
// The coordinator still owns the judgment half (gates green, no unresolved review
// finding) and asks this only once that half is clean.
//
// Usage: merge-gate.ts <issue-number> <pr-number>
// Prints one line. Exit 0 `MERGE: ok`; 1 `DRAFT: <reason>`; 2 `UNKNOWN: <reason>`
// (gh or the config unreadable). Anything but exit 0 means leave the PR a draft.
import { readFileSync } from "node:fs";

/** Labels that keep a PR a draft whatever the config says. */
const NEVER_LABELS = new Set(["epic", "on-hold", "on hold"]);

export type Cfg = { labels: string[]; neverPaths: string[] };
export type Check = { state: string };

/** `key: [a, b]` or a `key:` block list of `- a` lines; [] when absent. */
export function listKey(yml: string, key: string): string[] {
  const unq = (s: string) => s.trim().replace(/^["']|["']$/g, "");
  const inline = new RegExp(`^${key}:\\s*\\[(.*)\\]\\s*(#.*)?$`, "m").exec(yml);
  if (inline) return (inline[1] ?? "").split(",").map(unq).filter(Boolean);
  const block = new RegExp(`^${key}:\\s*(#.*)?\\n((?:[ \\t]+-.*\\n?|[ \\t]*#.*\\n?)*)`, "m").exec(yml);
  if (!block) return [];
  return (block[2] ?? "")
    .split("\n")
    .map((l) => /^\s+-\s*([^#]*)/.exec(l)?.[1] ?? "")
    .map(unq)
    .filter(Boolean);
}

/** The whole decision, pure so the selftest can drive it. */
export function decide(cfg: Cfg, labels: string[], files: string[], checks: Check[]): string {
  if (cfg.labels.length === 0) return "DRAFT: merge-on-green is off (no merge_on_green_labels)";
  const lower = labels.map((l) => l.toLowerCase());
  const never = lower.find((l) => NEVER_LABELS.has(l));
  if (never) return `DRAFT: issue is labelled ${never}`;
  if (!lower.some((l) => cfg.labels.map((c) => c.toLowerCase()).includes(l)))
    return `DRAFT: issue carries none of ${cfg.labels.join(", ")}`;
  for (const glob of cfg.neverPaths) {
    const hit = files.find((f) => new Bun.Glob(glob).match(f));
    if (hit) return `DRAFT: ${hit} matches merge_on_green_never_paths ${glob}`;
  }
  if (checks.length === 0) return "DRAFT: no CI checks reported — nothing to be green";
  const bad = checks.filter((c) => !["SUCCESS", "NEUTRAL", "SKIPPED"].includes(c.state));
  if (bad.length) return `DRAFT: ${bad.length} check(s) not green (${[...new Set(bad.map((c) => c.state))].join(", ")})`;
  return "MERGE: ok";
}

function gh(...args: string[]): unknown {
  const r = Bun.spawnSync(["gh", ...args], { stdout: "pipe", stderr: "pipe" });
  if (r.exitCode !== 0) throw new Error(`gh ${args.slice(0, 2).join(" ")}: ${r.stderr.toString().trim()}`);
  return JSON.parse(r.stdout.toString());
}

if (import.meta.main) {
  const [issue, pr] = process.argv.slice(2);
  if (!/^\d+$/.test(issue ?? "") || !/^\d+$/.test(pr ?? "")) {
    console.error("usage: merge-gate.ts <issue-number> <pr-number>");
    process.exit(2);
  }
  const unknown = (why: string): never => {
    console.log(`UNKNOWN: ${why}`);
    process.exit(2);
  };
  const top = Bun.spawnSync(["git", "rev-parse", "--show-toplevel"], { stdout: "pipe" }).stdout.toString().trim();
  let yml = "";
  try {
    yml = readFileSync(`${top}/.specify/extensions/autopilot/autopilot-config.yml`, "utf8");
  } catch {
    // no config: off
  }
  const cfg = { labels: listKey(yml, "merge_on_green_labels"), neverPaths: listKey(yml, "merge_on_green_never_paths") };
  if (cfg.labels.length === 0) {
    console.log(decide(cfg, [], [], []));
    process.exit(1);
  }
  try {
    const i = gh("issue", "view", issue!, "--json", "labels") as { labels: { name: string }[] };
    const p = gh("pr", "view", pr!, "--json", "files,statusCheckRollup") as {
      files: { path: string }[];
      statusCheckRollup: { conclusion?: string; state?: string; status?: string }[];
    };
    // CheckRun carries status/conclusion; StatusContext carries state.
    const checks = p.statusCheckRollup.map((c) => ({
      state: (c.status && c.status !== "COMPLETED" ? c.status : (c.conclusion ?? c.state ?? "")).toUpperCase(),
    }));
    const verdict = decide(cfg, i.labels.map((l) => l.name), p.files.map((f) => f.path), checks);
    console.log(verdict);
    process.exit(verdict.startsWith("MERGE:") ? 0 : 1);
  } catch (e) {
    unknown((e as Error).message);
  }
}
