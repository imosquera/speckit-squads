#!/usr/bin/env bun
// autopilot extension: selftest-install-stamp.ts — checks install-stamp.ts's stamp merge and report.
// Usage: bun extensions/autopilot/scripts/ts/selftest-install-stamp.ts
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type Since, type Source, type Stamp, expandHome, parseStamp, readSource, report, tildify, updateStamp } from "./install-stamp.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const starts = (got: string | undefined, want: string, name: string) => eq(got?.startsWith(want), true, `${name} (${got})`);

const A = "a".repeat(40), B = "b".repeat(40), C = "c".repeat(40), D = "d".repeat(40);
const e = (commit: string, flags: string[] = [], dirty = false) => ({ commit, dirty, flags });
const H = "/Users/me";

// home
eq(tildify("/Users/me/Code/squads", H), "~/Code/squads", "tildify under $HOME");
eq(tildify("/Users/meme/x", H), "/Users/meme/x", "tildify needs a path boundary");
eq(expandHome("~/Code/squads", H), "/Users/me/Code/squads", "expandHome");

// parse
eq(parseStamp("not json"), null, "garbage is no stamp");
eq(parseStamp('{"items":{}}'), null, "no source is no stamp");
eq(parseStamp(`{"source":"~/s","items":{"extensions/git":{"commit":"${A}","dirty":true,"flags":["--ts","--rm"]},"x":{"commit":"nope"},"y":1}}`),
  { source: "~/s", items: { "extensions/git": e(A, ["--ts"], true), x: e("") } }, "bad commit is unknown, unknown flags dropped");

// merge
const s1 = updateStamp(null, "~/s", e(A, ["--ts"]), ["presets/tdd", "extensions/git"], []);
eq(s1, { source: "~/s", items: { "extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"]) } }, "first install stamps every item");
eq(updateStamp(s1, "~/s", e(B), ["extensions/git"], ["presets/tdd"]).items, { "extensions/git": e(B) }, "reinstalled item moves, removed counterpart drops");
eq(updateStamp(s1, "~/s", e(B), [], [], { "presets/tdd": [] }).items["presets/tdd"], e(A, ["--ts"]), "kept item keeps its old commit");
eq(updateStamp(s1, "~/other", e(B), ["extensions/git"], []).items["presets/tdd"], e(A, ["--ts"]), "a new source keeps earlier entries");
eq(updateStamp(null, "~/s", e(B), ["extensions/git"], [], { "extensions/review": [], "presets/tdd": ["--ts"] }).items,
  { "extensions/git": e(B), "extensions/review": e(""), "presets/tdd": e("", ["--ts"]) }, "kept item with no entry gets an unknown commit");

// report
const src = (tip: string, logs: Record<string, Since>, o: Partial<Source> = {}): Source =>
  ({ base: "main", tip, checkoutOnTip: true, dirty: false, since: (c) => logs[c] ?? null, ...o });
const on = (...subjects: string[]): Since => ({ onBase: true, subjects });
const st = (items: Stamp["items"], source = "~/src/squads"): Stamp => ({ source, items });
const r = (stamp: Stamp | null, s: Source | null, project = "/p") => report(stamp, s, project, H);
starts(r(null, null)[0], "INSTALL: unknown — no install stamp", "missing stamp is neutral");
starts(r(st({}), null)[0], "INSTALL: unknown — the install stamp lists no items", "empty stamp is neutral");
starts(r(st({ "extensions/git": e(A) }, "src/squads"), src(A, {}))[0], "INSTALL: unknown — the stamp's source src/squads is not an absolute path", "relative source is neutral");
starts(r(st({ "extensions/git": e(A) }), null)[0], "INSTALL: unknown — source ~/src/squads is not reachable", "unreachable source is neutral");
eq(r(st({ "extensions/git": e(A) }), src(A, {})), ["INSTALL: current (main at aaaaaaa)"], "same commit as the base tip is current");
eq(r(st({ "extensions/git": e(A) }), src(A, {}, { dirty: true })), ["INSTALL: current (main at aaaaaaa; the source checkout has uncommitted changes)"], "dirty source now is a note");
starts(r(st({ "extensions/git": e(A, [], true) }), src(A, {}))[0], "INSTALL: unknown — 1 of 1 item(s): installed from uncommitted changes", "dirty at install, same commit, is neutral");
starts(r(st({ "extensions/git": e(A) }), src(B, {}))[0], "INSTALL: unknown — 1 of 1 item(s): install commit aaaaaaa is not in the source", "commit missing from source is neutral");
starts(r(st({ "extensions/git": e(A) }), src(B, { [A]: { onBase: false, subjects: [] } }))[0], "INSTALL: unknown — 1 of 1 item(s): install commit aaaaaaa is not behind main", "a commit ahead of the base is neutral");
starts(r(st({ "extensions/git": e(A), "extensions/review": e("") }), src(A, {}))[0], "INSTALL: unknown — 1 of 2 item(s): installed with no recorded commit", "an item with no recorded commit is never current");

const behind = r(
  st({ "extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"]), "presets/tdd-ios": e(B, ["--ios"]), "extensions/review": e(C, ["--ios"]), "extensions/clean": e(D) }),
  src(C, { [A]: on("#128: merge-on-green", "ci: drop job", "#124: create-pr fixes (#134)"), [B]: on("#128: merge-on-green") }),
  "/my project",
);
eq(behind, [
  "INSTALL: behind — 3 of 5 item(s) are up to 3 commit(s) behind main (ccccccc) in ~/src/squads; 1 more unknown",
  "  update: /Users/me/src/squads/install.ts --force --ts --ios '/my project'",
  "  summary: installed speckit-squads copy is 3 commit(s) behind main; changes: #128, #124",
  "  changes since install (2):",
  "    #128: merge-on-green",
  "    #124: create-pr fixes (#134)",
], "behind: flags repeated, changes deduped by #N, one missing commit does not hide the rest");
eq(r(st({ "extensions/git": e(A) }), src(B, { [A]: on("#9: x") }, { checkoutOnTip: false }))[1],
  "  update: git -C /Users/me/src/squads switch main && git -C /Users/me/src/squads pull --ff-only && /Users/me/src/squads/install.ts --force /p",
  "checkout off the base tip: switch and pull first");
eq(r(st({ "extensions/git": e(A) }), src(B, { [A]: { onBase: false, subjects: ["#9: squash of the install"] } })).at(-1),
  "  note: some items came from a commit not on main; the list runs from where it branched and may repeat changes the copy already has",
  "install commit off the base is flagged");
const many = Array.from({ length: 25 }, (_, i) => `#${i + 1}: fix ${i + 1}`);
eq(r(st({ "extensions/git": e(A) }), src(B, { [A]: on(...many) })).at(-1), "    ... and 5 more", "long change list is capped");
eq(r(st({ "extensions/git": e(A) }), src(B, { [A]: on("chore") })).length, 3, "behind with no #N: changes lists none");

// readSource against real repos: a clone whose origin/HEAD is main, checked out on a feature branch
const dir = mkdtempSync(join(tmpdir(), "install-stamp-"));
const g = (cwd: string, ...a: string[]) =>
  Bun.spawnSync(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", ...a], { stdout: "pipe", stderr: "ignore" }).stdout.toString().trim();
try {
  const up = join(dir, "up"), clone = join(dir, "clone");
  g(dir, "init", "-q", "-b", "main", up);
  const commit = (cwd: string, msg: string) => (writeFileSync(join(cwd, "f"), msg), g(cwd, "add", "f"), g(cwd, "commit", "-qm", msg), g(cwd, "rev-parse", "HEAD"));
  const first = commit(up, "#1: first");
  g(dir, "clone", "-q", up, clone);
  g(up, "switch", "-qc", "feat");
  const feat = commit(up, "#3: feature wip");
  g(up, "switch", "-q", "main");
  const second = commit(up, "#2: second");
  g(clone, "fetch", "-q", "origin", "main:refs/remotes/origin/main", "feat:refs/remotes/origin/feat");
  g(clone, "switch", "-qc", "wip");
  commit(clone, "#4: local wip");
  const s = readSource(clone)!;
  eq([s.base, s.tip === second, s.checkoutOnTip, s.dirty], ["main", true, false, false], "readSource: base is origin/HEAD's branch, not the checkout");
  eq(s.since(first), { onBase: true, subjects: ["#2: second"] }, "readSource: an ancestor lists only base commits, not the checkout's wip");
  eq(s.since(feat), { onBase: false, subjects: ["#2: second"] }, "readSource: an off-base commit lists from the merge-base");
  eq(s.since("0".repeat(40)), null, "readSource: unknown commit");
  g(clone, "switch", "-q", "main");
  eq(readSource(clone)!.checkoutOnTip, false, "readSource: a stale local main is not on the tip");
  g(clone, "merge", "-q", "--ff-only", "origin/main");
  writeFileSync(join(clone, "g"), "x");
  eq([readSource(clone)!.checkoutOnTip, readSource(clone)!.dirty], [true, true], "readSource: main at the tip; untracked file is dirty");
  eq(readSource(up)!.tip === second, true, "readSource: no origin falls back to local main");
  eq(readSource(join(dir, "missing")), null, "readSource: missing dir is unreachable");
} finally {
  rmSync(dir, { recursive: true, force: true });
}

console.log(failures ? `install-stamp selftest: ${failures} FAILED` : "install-stamp selftest: ok");
process.exit(failures ? 1 : 0);
