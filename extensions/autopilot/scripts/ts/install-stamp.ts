#!/usr/bin/env bun
// autopilot extension: install-stamp.ts — is this project's vendored copy behind its source? (issue #146)
//
// `install.ts` copies every item (specify `add --dev` never symlinks), so a project
// keeps running whatever it was last installed with. install.ts writes STAMP: the
// source checkout it ran from and, per item it actually (re)installed, the source
// commit, whether that tree was dirty, and the --ts/--ios flags. specify records
// none of that (its .registry says only `"source": "local"`), and the file is ours,
// so no `specify add`/`remove` rewrites it.
//
// Usage: install-stamp.ts [<project-dir>]   (default: the git toplevel of $PWD)
// Prints one `INSTALL:` line — `current`, `behind` (plus an update command and the
// `#N:` fixes since), or `unknown` (no stamp, source unreachable, commit gone, ...).
// Always exits 0: this is advice, never a gate.
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

export const STAMP = ".specify/speckit-squads-install.json";
export const FLAGS = ["--ts", "--ios"] as const;
const MAX_FIXES = 20;

export type Entry = { commit: string; dirty: boolean; flags: string[] };
/** `items` keys are `extensions/<id>` / `presets/<id>`, the source tree's own paths. */
export type Stamp = { source: string; items: Record<string, Entry> };

/** Parse the stamp file's text; null for anything that is not a usable stamp. */
export function parseStamp(text: string): Stamp | null {
  let j: unknown;
  try {
    j = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof j !== "object" || j === null) return null;
  const { source, items } = j as Record<string, unknown>;
  if (typeof source !== "string" || !source || typeof items !== "object" || items === null) return null;
  const out: Record<string, Entry> = {};
  for (const [k, v] of Object.entries(items as Record<string, unknown>)) {
    const e = v as Record<string, unknown> | null;
    if (!e || typeof e.commit !== "string" || !/^[0-9a-f]{7,64}$/.test(e.commit)) continue;
    const flags = Array.isArray(e.flags) ? e.flags.filter((f): f is string => (FLAGS as readonly string[]).includes(f as string)) : [];
    out[k] = { commit: e.commit, dirty: e.dirty === true, flags };
  }
  return { source, items: out };
}

/**
 * The stamp after one install run: `installed` items get `entry`, `removed` items
 * drop out, every other item keeps the entry it had (a no-op "already installed"
 * is still the old snapshot). A changed source starts over from this run's items.
 */
export function updateStamp(prev: Stamp | null, source: string, entry: Entry, installed: string[], removed: string[]): Stamp {
  const items: Record<string, Entry> = prev && prev.source === source ? { ...prev.items } : {};
  for (const k of removed) delete items[k];
  for (const k of installed) items[k] = { ...entry, flags: [...entry.flags] };
  const sorted: Record<string, Entry> = {};
  for (const k of Object.keys(items).sort()) sorted[k] = items[k]!;
  return { source, items: sorted };
}

/** What the source checkout says now. `since(c)`: subjects of `c..HEAD`, null when `c` is unknown there. */
export type Source = { head: string; dirty: boolean; since: (commit: string) => string[] | null };

/** The report lines. Pure: the CLI below feeds it git; the selftest feeds it fakes. */
export function report(stamp: Stamp | null, src: Source | null, project: string): string[] {
  if (!stamp) return ["INSTALL: unknown — no install stamp (installed before #146, or not by install.ts)"];
  const entries = Object.values(stamp.items);
  if (entries.length === 0) return ["INSTALL: unknown — the install stamp lists no items"];
  if (!src) return [`INSTALL: unknown — source ${stamp.source} is not reachable from here`];
  const short = (c: string) => c.slice(0, 7);
  const commits = [...new Set(entries.map((e) => e.commit))];
  const behind = new Map<string, string[]>();
  for (const c of commits) {
    if (c === src.head) continue;
    const subjects = src.since(c);
    if (subjects === null) return [`INSTALL: unknown — install commit ${short(c)} is not in ${stamp.source}`];
    if (subjects.length) behind.set(c, subjects);
  }
  const note = src.dirty ? "; the source has uncommitted changes" : "";
  if (behind.size === 0) {
    if (commits.some((c) => c !== src.head)) return [`INSTALL: unknown — source HEAD ${short(src.head)} is not ahead of the install commit${note}`];
    if (entries.some((e) => e.dirty)) return [`INSTALL: unknown — installed from uncommitted changes at ${short(src.head)}${note}`];
    return [`INSTALL: current (${short(src.head)}${note})`];
  }
  const stale = entries.filter((e) => behind.has(e.commit)).length;
  const ahead = Math.max(...[...behind.values()].map((s) => s.length));
  const flags = FLAGS.filter((f) => entries.some((e) => e.flags.includes(f)));
  const fixes: string[] = [];
  const seen = new Set<string>();
  for (const subjects of behind.values())
    for (const s of subjects) {
      const n = /^#(\d+):/.exec(s)?.[1];
      if (n && !seen.has(n)) seen.add(n), fixes.push(s);
    }
  const q = (s: string) => (/^[\w@%+=:,./-]+$/.test(s) ? s : `'${s.replace(/'/g, `'\\''`)}'`);
  const out = [
    `INSTALL: behind — ${stale} of ${entries.length} item(s) installed from ${[...behind.keys()].map(short).join(", ")}; source ${stamp.source} is ${ahead} commit(s) ahead at ${short(src.head)}${note}`,
    `  update: ${[q(join(stamp.source, "install.ts")), "--force", ...flags, q(project)].join(" ")}`,
  ];
  if (fixes.length) {
    out.push(`  fixed since install (${fixes.length}):`);
    for (const s of fixes.slice(0, MAX_FIXES)) out.push(`    ${s}`);
    if (fixes.length > MAX_FIXES) out.push(`    ... and ${fixes.length - MAX_FIXES} more`);
  }
  return out;
}

/** `git -C dir args`, trimmed stdout; null on any failure. */
function git(dir: string, args: string[]): string | null {
  try {
    const r = Bun.spawnSync(["git", "-C", dir, ...args], { stdout: "pipe", stderr: "ignore" });
    return r.exitCode === 0 ? r.stdout.toString().replace(/\n+$/, "") : null;
  } catch {
    return null;
  }
}

/** The source checkout's state, or null when it is not a reachable git work tree. */
export function readSource(dir: string): Source | null {
  if (!existsSync(dir)) return null;
  const head = git(dir, ["rev-parse", "HEAD"]);
  const status = git(dir, ["status", "--porcelain"]);
  if (!head || status === null) return null;
  return {
    head,
    dirty: status !== "",
    since: (c) => {
      if (git(dir, ["cat-file", "-e", `${c}^{commit}`]) === null) return null;
      const log = git(dir, ["log", "--format=%s", `${c}..HEAD`]);
      return log === null ? null : log.split("\n").filter(Boolean);
    },
  };
}

if (import.meta.main) {
  const project = process.argv[2] ?? git(process.cwd(), ["rev-parse", "--show-toplevel"]) ?? process.cwd();
  let stamp: Stamp | null = null;
  try {
    stamp = parseStamp(readFileSync(join(project, STAMP), "utf8"));
  } catch { /* no stamp */ }
  const lines = report(stamp, stamp ? readSource(stamp.source) : null, project);
  console.log(lines.join("\n"));
}
