#!/usr/bin/env bun
// autopilot extension: merge-gate.ts — may this run merge its own PR? (issue #128)
//
// Merge-on-green is opt-in and off by default: with no `merge_on_green_labels` in
// .specify/extensions/autopilot/autopilot-config.yml, every run stops at a draft PR.
// This script answers only the mechanical half — config, labels, paths, CI checks.
// The coordinator still owns the judgment half (gates green, no unresolved review
// finding) and asks this only once that half is clean.
//
// Usage: merge-gate.ts <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]
//   --ready-at: when `gh pr ready` ran; a SKIPPED check completed before it is a
//   draft-time leftover, not a result.
// Prints one line. Exit 0 `MERGE: ok`; 1 `DRAFT: <reason>`; 2 `UNKNOWN: <reason>`
// (gh or the config unreadable). Anything but exit 0 means leave the PR a draft.
import { readFileSync } from "node:fs";

/** Labels that keep a PR a draft whatever the config says. */
const NEVER_LABELS = new Set(["epic", "on-hold", "on hold"]);

export type Cfg = { labels: string[]; neverPaths: string[] };
export type Check = { state: string; completedAt?: string };

/**
 * A list-valued key: `key: [a, b]`, a `key:` block of `- a` lines (indented or
 * not), or a single scalar `key: a`. [] when the key is absent or empty; null
 * when it is present but not one of those shapes (a bracket list spread over
 * lines, a block scalar, a duplicate key). Null is a refusal, never "no entries": an unreadable
 * never-paths list must not read as "nothing is protected".
 */
export function listKey(yml: string, key: string): string[] | null {
  const unq = (s: string) => s.trim().replace(/^["']|["']$/g, "").trim();
  const lines = yml.split(/\r?\n/);
  const hits = lines.flatMap((l, i) => (l.startsWith(`${key}:`) ? [i] : []));
  if (hits.length === 0) return [];
  if (hits.length > 1) return null; // YAML keeps the last; refuse rather than guess
  const at = hits[0]!;
  const rest = (lines[at] ?? "").slice(key.length + 1).replace(/\s+#.*$/, "").trim();
  if (rest.startsWith("[")) {
    if (!rest.endsWith("]")) return null;
    // Split on commas outside {a,b} brace groups.
    return rest.slice(1, -1).split(/,(?![^{]*\})/).map(unq).filter(Boolean);
  }
  if (/^[>|&*!%@`{]/.test(rest)) return null; // block scalar, anchor, tag, flow map
  if (rest) return [unq(rest)];
  const items: string[] = [];
  for (const l of lines.slice(at + 1)) {
    if (/^\s*(#.*)?$/.test(l)) continue;
    const m = /^\s*-\s*(.*?)(\s+#.*)?$/.exec(l);
    if (!m) {
      if (/^\s/.test(l)) return null; // indented, but not a "- a" item (e.g. a next-line [..])
      break;
    }
    items.push(unq(m[1] ?? ""));
  }
  return items.filter(Boolean);
}

/** The whole decision, pure so the selftest can drive it. */
export function decide(cfg: Cfg, labels: string[], files: string[], checks: Check[], readyAt = ""): string {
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
  const bad = checks.filter((c) => !["SUCCESS", "NEUTRAL", "SKIPPED"].includes(c.state));
  if (bad.length) return `DRAFT: ${bad.length} check(s) not green (${[...new Set(bad.map((c) => c.state))].join(", ")})`;
  // A SKIPPED left over from while it was a draft: the run `gh pr ready` triggers has
  // not registered yet, so the real result is still unknown.
  const stale = readyAt ? checks.filter((c) => c.state === "SKIPPED" && c.completedAt && c.completedAt < readyAt) : [];
  if (stale.length) return `DRAFT: ${stale.length} check(s) skipped before the PR was ready; their ready-time run has not registered`;
  // Skipped/neutral alone prove nothing: a workflow that skips drafts reports SKIPPED.
  if (!checks.some((c) => c.state === "SUCCESS")) return "DRAFT: no CI check succeeded — nothing to be green";
  return "MERGE: ok";
}

function gh(...args: string[]): unknown {
  const r = Bun.spawnSync(["gh", ...args], { stdout: "pipe", stderr: "pipe" });
  if (r.exitCode !== 0) throw new Error(`gh ${args.slice(0, 2).join(" ")}: ${r.stderr.toString().trim()}`);
  return JSON.parse(r.stdout.toString());
}

if (import.meta.main) {
  const [issue, pr, flag, readyAt = ""] = process.argv.slice(2);
  if (flag !== undefined && (flag !== "--ready-at" || !readyAt)) {
    console.error("usage: merge-gate.ts <issue-number> <pr-number> [--ready-at <ISO-8601 UTC>]");
    process.exit(2);
  }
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
  const labels = listKey(yml, "merge_on_green_labels");
  const neverPaths = listKey(yml, "merge_on_green_never_paths");
  if (labels === null || neverPaths === null)
    unknown(`autopilot-config.yml: ${labels === null ? "merge_on_green_labels" : "merge_on_green_never_paths"} is not a one-line [a, b] or a "- a" list`);
  const cfg = { labels: labels!, neverPaths: neverPaths! };
  if (cfg.labels.length === 0) {
    console.log(decide(cfg, [], [], []));
    process.exit(1);
  }
  try {
    const i = gh("issue", "view", issue!, "--json", "labels") as { labels: { name: string }[] };
    const p = gh("pr", "view", pr!, "--json", "files,changedFiles,statusCheckRollup") as {
      files: { path: string }[];
      changedFiles: number;
      statusCheckRollup: { conclusion?: string; state?: string; status?: string; completedAt?: string }[];
    };
    // gh caps `files` at 100; a never-path past the cap must not go unchecked.
    if (p.files.length < p.changedFiles) unknown(`PR changes ${p.changedFiles} files, gh listed ${p.files.length}`);
    // CheckRun carries status/conclusion; StatusContext carries state.
    const checks = p.statusCheckRollup.map((c) => ({
      state: (c.status && c.status !== "COMPLETED" ? c.status : (c.conclusion ?? c.state ?? "")).toUpperCase(),
      completedAt: c.completedAt,
    }));
    const verdict = decide(cfg, i.labels.map((l) => l.name), p.files.map((f) => f.path), checks, readyAt);
    console.log(verdict);
    process.exit(verdict.startsWith("MERGE:") ? 0 : 1);
  } catch (e) {
    unknown((e as Error).message);
  }
}
