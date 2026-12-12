#!/usr/bin/env bun
// autopilot extension: install-stamp.ts — is this project's vendored copy behind its source? (issue #146)
//
// `install.ts` copies every item (specify `add --dev` never symlinks), so a project
// keeps running whatever it was last installed with. install.ts writes STAMP: the
// source checkout it ran from (`~` for $HOME, since consumers commit `.specify/`)
// and, per item, the source commit it was copied from ("" when unknown), whether
// that tree was dirty, and the --ts/--ios flags. specify records none of that (its
// .registry says only `"source": "local"`), and the file is ours, so no
// `specify add`/`remove` rewrites it.
//
// The comparison is against the source's DEFAULT BRANCH tip (origin/HEAD's branch as
// last fetched, else local main), never the checkout's HEAD: a feature branch there
// is not a fix, and a stale local main hides landed ones. Nothing is fetched.
//
// Usage: install-stamp.ts [<project-dir>]   (default: the git toplevel of $PWD)
// Prints one `INSTALL:` line — `current`, `behind` (plus `update:`, a pathless
// `summary:` and the `#N:` changes since), or `unknown`. Always exits 0: advice, never a gate.
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";

export const STAMP = ".specify/speckit-squads-install.json";
export const FLAGS = ["--ts", "--ios"] as const;
const MAX_CHANGES = 20;

/** `commit` is "" when the item is installed but nobody recorded what from. */
export type Entry = { commit: string; dirty: boolean; flags: string[] };
/** `items` keys are `extensions/<id>` / `presets/<id>`, the source tree's own paths. */
export type Stamp = { source: string; items: Record<string, Entry> };

/** `$HOME/x` → `~/x`, so a committed stamp carries no username. */
export const tildify = (p: string, home: string): string => (home && (p === home || p.startsWith(`${home}/`)) ? `~${p.slice(home.length)}` : p);
export const expandHome = (p: string, home: string): string => (p === "~" || p.startsWith("~/") ? home + p.slice(1) : p);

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
    if (!e || typeof e.commit !== "string") continue;
    const flags = Array.isArray(e.flags) ? e.flags.filter((f): f is string => (FLAGS as readonly string[]).includes(f as string)) : [];
    out[k] = { commit: /^[0-9a-f]{7,64}$/.test(e.commit) ? e.commit : "", dirty: e.dirty === true, flags };
  }
  return { source, items: out };
}

/**
 * The stamp after one install run. `installed` items get `entry`; `removed` items
 * drop out; `kept` items (found installed but not copied: a plain run's "already
 * installed", or a skipped language preset) keep their entry, or get an
 * unknown-commit one with the given flags, so the check never reads them as current. Every other
 * entry survives, a source change included: commit hashes do not depend on the clone.
 */
export function updateStamp(prev: Stamp | null, source: string, entry: Entry, installed: string[], removed: string[], kept: Record<string, string[]> = {}): Stamp {
  const items: Record<string, Entry> = { ...(prev?.items ?? {}) };
  for (const k of removed) delete items[k];
  for (const [k, flags] of Object.entries(kept)) items[k] ??= { commit: "", dirty: false, flags: [...flags] };
  for (const k of installed) items[k] = { ...entry, flags: [...entry.flags] };
  const sorted: Record<string, Entry> = {};
  for (const k of Object.keys(items).sort()) sorted[k] = items[k]!;
  return { source, items: sorted };
}

/** Where a commit stands against the base tip: null when the source lacks it. */
export type Since = { onBase: boolean; subjects: string[] } | null;
/**
 * The source checkout. `base`: the default branch's name; `tip`: its commit.
 * `checkoutOnTip`: HEAD is that branch and contains the tip, so install.ts there
 * delivers it. `since(c)`: subjects of c..tip when c is on the base, else of
 * merge-base..tip (which may repeat changes the copy already has).
 */
export type Source = { base: string; tip: string; checkoutOnTip: boolean; dirty: boolean; since: (commit: string) => Since };

/** The report lines. Pure: the CLI below feeds it git; the selftest feeds it fakes. */
export function report(stamp: Stamp | null, src: Source | null, project: string, home: string): string[] {
  if (!stamp) return ["INSTALL: unknown — no install stamp (installed before #146, or not by install.ts)"];
  const entries = Object.values(stamp.items);
  if (entries.length === 0) return ["INSTALL: unknown — the install stamp lists no items"];
  const dir = expandHome(stamp.source, home);
  if (!isAbsolute(dir)) return [`INSTALL: unknown — the stamp's source ${stamp.source} is not an absolute path`];
  if (!src) return [`INSTALL: unknown — source ${stamp.source} is not reachable from here`];
  const short = (c: string) => c.slice(0, 7);

  const unknown: string[] = []; // one reason per item we cannot place
  const behind = new Map<string, string[]>(); // commit -> subjects up to the tip
  let offBase = false;
  const seen = new Map<string, Since>();
  for (const e of entries) {
    if (!e.commit) {
      unknown.push("installed with no recorded commit");
      continue;
    }
    if (e.commit === src.tip) {
      if (e.dirty) unknown.push(`installed from uncommitted changes at ${short(e.commit)}`);
      continue;
    }
    if (!seen.has(e.commit)) seen.set(e.commit, src.since(e.commit));
    const s = seen.get(e.commit)!;
    if (s === null) unknown.push(`install commit ${short(e.commit)} is not in the source`);
    else if (s.subjects.length === 0) unknown.push(`install commit ${short(e.commit)} is not behind ${src.base}`);
    else {
      behind.set(e.commit, s.subjects);
      if (!s.onBase) offBase = true;
    }
  }
  const note = src.dirty ? "; the source checkout has uncommitted changes" : "";
  if (behind.size === 0) {
    if (unknown.length) return [`INSTALL: unknown — ${unknown.length} of ${entries.length} item(s): ${[...new Set(unknown)].join("; ")}`];
    return [`INSTALL: current (${src.base} at ${short(src.tip)}${note})`];
  }

  const stale = entries.filter((e) => behind.has(e.commit)).length;
  const ahead = Math.max(...[...behind.values()].map((s) => s.length));
  const flags = FLAGS.filter((f) => entries.some((e) => e.flags.includes(f)));
  const changes: string[] = [];
  const nums: string[] = [];
  for (const subjects of behind.values())
    for (const s of subjects) {
      const n = /^#(\d+):/.exec(s)?.[1];
      if (n && !nums.includes(n)) nums.push(n), changes.push(s);
    }
  const q = (s: string) => (/^[\w@%+=:,./-]+$/.test(s) ? s : `'${s.replace(/'/g, `'\\''`)}'`);
  const install = [q(join(dir, "install.ts")), "--force", ...flags, q(project)].join(" ");
  const update = src.checkoutOnTip ? install : `git -C ${q(dir)} switch ${q(src.base)} && git -C ${q(dir)} pull --ff-only && ${install}`;
  const more = unknown.length ? `; ${unknown.length} more unknown` : "";
  const out = [
    `INSTALL: behind — ${stale} of ${entries.length} item(s) are up to ${ahead} commit(s) behind ${src.base} (${short(src.tip)}) in ${stamp.source}${more}${note}`,
    `  update: ${update}`,
    `  summary: installed speckit-squads copy is ${ahead} commit(s) behind ${src.base}` +
      (nums.length ? `; changes: ${nums.slice(0, MAX_CHANGES).map((n) => `#${n}`).join(", ")}${nums.length > MAX_CHANGES ? ", ..." : ""}` : ""),
  ];
  if (changes.length) {
    out.push(`  changes since install (${changes.length}):`);
    for (const s of changes.slice(0, MAX_CHANGES)) out.push(`    ${s}`);
    if (changes.length > MAX_CHANGES) out.push(`    ... and ${changes.length - MAX_CHANGES} more`);
  }
  if (offBase) out.push(`  note: some items came from a commit not on ${src.base}; the list runs from where it branched and may repeat changes the copy already has`);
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

/** The source checkout's state, or null when it is not a reachable git work tree with a default branch. */
export function readSource(dir: string): Source | null {
  if (!existsSync(dir)) return null;
  const status = git(dir, ["status", "--porcelain"]);
  if (status === null) return null;
  // origin/HEAD as last fetched (e.g. "origin/main"), else local main.
  const remote = git(dir, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"]);
  const remoteTip = remote ? git(dir, ["rev-parse", "--verify", "--quiet", `refs/remotes/${remote}^{commit}`]) : null;
  const base = (remoteTip && remote?.replace(/^origin\//, "")) || "main";
  const tip = remoteTip ?? git(dir, ["rev-parse", "--verify", "--quiet", "refs/heads/main^{commit}"]);
  if (!tip) return null;
  const onBranch = git(dir, ["symbolic-ref", "--quiet", "--short", "HEAD"]) === base;
  const isAncestor = (a: string, b: string) => git(dir, ["merge-base", "--is-ancestor", a, b]) !== null;
  const log = (range: string) => (git(dir, ["log", "--format=%s", range]) ?? "").split("\n").filter(Boolean);
  return {
    base,
    tip,
    checkoutOnTip: onBranch && isAncestor(tip, "HEAD"),
    dirty: status !== "",
    since: (c) => {
      if (git(dir, ["cat-file", "-e", `${c}^{commit}`]) === null) return null;
      if (isAncestor(c, tip)) return { onBase: true, subjects: log(`${c}..${tip}`) };
      const mb = git(dir, ["merge-base", c, tip]);
      return { onBase: false, subjects: mb ? log(`${mb}..${tip}`) : [] };
    },
  };
}

if (import.meta.main) {
  const home = homedir();
  const project = process.argv[2] ?? git(process.cwd(), ["rev-parse", "--show-toplevel"]) ?? process.cwd();
  let stamp: Stamp | null = null;
  try {
    stamp = parseStamp(readFileSync(join(project, STAMP), "utf8"));
  } catch { /* no stamp */ }
  const dir = stamp ? expandHome(stamp.source, home) : "";
  const src = dir && isAbsolute(dir) ? readSource(dir) : null;
  console.log(report(stamp, src, project, home).join("\n"));
}
