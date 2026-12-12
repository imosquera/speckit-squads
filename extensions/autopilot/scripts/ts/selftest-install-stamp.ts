#!/usr/bin/env bun
// autopilot extension: selftest-install-stamp.ts — checks install-stamp.ts's stamp merge and report.
// Usage: bun extensions/autopilot/scripts/ts/selftest-install-stamp.ts
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type Source, type Stamp, parseStamp, readSource, report, updateStamp } from "./install-stamp.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const starts = (got: string | undefined, want: string, name: string) => eq(got?.startsWith(want), true, `${name} (${got})`);

const A = "a".repeat(40), B = "b".repeat(40), C = "c".repeat(40);
const e = (commit: string, flags: string[] = [], dirty = false) => ({ commit, dirty, flags });

// parse
eq(parseStamp("not json"), null, "garbage is no stamp");
eq(parseStamp('{"items":{}}'), null, "no source is no stamp");
eq(parseStamp(`{"source":"/s","items":{"extensions/git":{"commit":"${A}","dirty":true,"flags":["--ts","--rm"]},"x":{"commit":"nope"}}}`),
  { source: "/s", items: { "extensions/git": e(A, ["--ts"], true) } }, "bad entries and unknown flags dropped");

// merge
const s1 = updateStamp(null, "/s", e(A, ["--ts"]), ["presets/tdd", "extensions/git"], []);
eq(s1, { source: "/s", items: { "extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"]) } }, "first install stamps every item");
const s2 = updateStamp(s1, "/s", e(B), ["extensions/git"], ["presets/tdd"]);
eq(s2.items, { "extensions/git": e(B) }, "reinstalled item moves, removed counterpart drops");
eq(updateStamp(s1, "/s", e(B), ["extensions/git"], []).items["presets/tdd"], e(A, ["--ts"]), "already-installed item keeps its old commit");
eq(Object.keys(updateStamp(s1, "/elsewhere", e(B), ["extensions/git"], []).items), ["extensions/git"], "a new source starts over");

// report
const src = (head: string, logs: Record<string, string[]>, dirty = false): Source => ({ head, dirty, since: (c) => logs[c] ?? null });
const st = (items: Stamp["items"]): Stamp => ({ source: "/src/squads", items });
starts(report(null, null, "/p")[0], "INSTALL: unknown — no install stamp", "missing stamp is neutral");
starts(report(st({}), null, "/p")[0], "INSTALL: unknown — the install stamp lists no items", "empty stamp is neutral");
starts(report(st({ "extensions/git": e(A) }), null, "/p")[0], "INSTALL: unknown — source /src/squads is not reachable", "unreachable source is neutral");
eq(report(st({ "extensions/git": e(A) }), src(A, {}), "/p"), ["INSTALL: current (aaaaaaa)"], "same commit is current");
eq(report(st({ "extensions/git": e(A) }), src(A, {}, true), "/p"), ["INSTALL: current (aaaaaaa; the source has uncommitted changes)"], "dirty source now is a note, not a warning");
starts(report(st({ "extensions/git": e(A, [], true) }), src(A, {}), "/p")[0], "INSTALL: unknown — installed from uncommitted changes", "dirty at install, same commit, is neutral");
starts(report(st({ "extensions/git": e(A) }), src(B, {}), "/p")[0], "INSTALL: unknown — install commit aaaaaaa is not in", "commit missing from source is neutral");
starts(report(st({ "extensions/git": e(A) }), src(B, { [A]: [] }), "/p")[0], "INSTALL: unknown — source HEAD bbbbbbb is not ahead", "source behind the stamp is neutral");

const behind = report(
  st({ "extensions/git": e(A, ["--ts"]), "presets/tdd": e(A, ["--ts"]), "presets/tdd-ios": e(B, ["--ios"]), "extensions/review": e(C, ["--ios"]) }),
  src(C, { [A]: ["#128: merge-on-green", "ci: drop job", "#124: create-pr fixes (#134)"], [B]: ["#128: merge-on-green"] }),
  "/my project",
);
eq(behind, [
  "INSTALL: behind — 3 of 4 item(s) installed from aaaaaaa, bbbbbbb; source /src/squads is 3 commit(s) ahead at ccccccc",
  "  update: /src/squads/install.ts --force --ts --ios '/my project'",
  "  fixed since install (2):",
  "    #128: merge-on-green",
  "    #124: create-pr fixes (#134)",
], "behind: update command repeats the flags, fixes deduped by #N, non-issue commits skipped");
const many = Array.from({ length: 25 }, (_, i) => `#${i + 1}: fix ${i + 1}`);
eq(report(st({ "extensions/git": e(A) }), src(B, { [A]: many }), "/p").at(-1), "    ... and 5 more", "long fix list is capped");
eq(report(st({ "extensions/git": e(A) }), src(B, { [A]: ["chore"] }), "/p").length, 2, "behind with no #N: fixes lists none");

// readSource against a real repo
const dir = mkdtempSync(join(tmpdir(), "install-stamp-"));
const g = (...a: string[]) => Bun.spawnSync(["git", "-C", dir, "-c", "user.name=t", "-c", "user.email=t@t", ...a], { stdout: "pipe", stderr: "ignore" }).stdout.toString().trim();
try {
  g("init", "-q");
  writeFileSync(join(dir, "f"), "1");
  g("add", "f");
  g("commit", "-qm", "#1: first");
  const first = g("rev-parse", "HEAD");
  writeFileSync(join(dir, "f"), "2");
  g("commit", "-qam", "#2: second");
  const s = readSource(dir)!;
  eq([s.head === first, s.dirty, s.since(first), s.since("0".repeat(40))], [false, false, ["#2: second"], null], "readSource: head, clean, log, unknown commit");
  writeFileSync(join(dir, "g"), "x");
  eq(readSource(dir)!.dirty, true, "readSource: untracked file is dirty");
  eq(readSource(join(dir, "missing")), null, "readSource: missing dir is unreachable");
} finally {
  rmSync(dir, { recursive: true, force: true });
}

console.log(failures ? `install-stamp selftest: ${failures} FAILED` : "install-stamp selftest: ok");
process.exit(failures ? 1 : 0);
