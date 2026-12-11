#!/usr/bin/env bun
// Checks the git extension's supersede check (pr-supersede-check.ts): before the
// base is merged into a stale PR, has the base already shipped the work (issue #101)?
// Usage: bun test-pr-supersede-check.ts
import { chmodSync, existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHECK = join(import.meta.dir, "extensions/git/scripts/ts/pr-supersede-check.ts");
const TMP = realpathSync(mkdtempSync(join(tmpdir(), "pr-supersede-")));
let fail = 0;

function check(what: string, desc: string, want: string | number | boolean | null, got: unknown): void {
  if (String(want) === String(got)) console.log(`  ok: ${what} ${desc}`);
  else {
    console.error(`  FAIL: ${what} ${desc} — expected '${want}', got '${got}'`);
    fail = 1;
  }
}
function contains(what: string, needle: string, hay: string): void {
  if (hay.includes(needle)) console.log(`  ok: ${what} mentions '${needle}'`);
  else {
    console.error(`  FAIL: ${what} does not mention '${needle}'\n${hay.replace(/^/gm, "        ")}`);
    fail = 1;
  }
}
function git(r: string, ...args: string[]): string {
  const p = Bun.spawnSync(["git", "-C", r, ...args], { stdout: "pipe", stderr: "ignore" });
  if (p.exitCode !== 0) throw new Error(`git ${args.join(" ")} failed in ${r}`);
  return p.stdout.toString().trim();
}
function write(r: string, path: string, s: string): void {
  mkdirSync(join(r, path, ".."), { recursive: true });
  writeFileSync(join(r, path), `${s}\n`);
}
function commitAll(r: string, msg: string): void {
  git(r, "add", "-A");
  git(r, "commit", "-qm", msg);
}
function newRepo(r: string): string {
  mkdirSync(r, { recursive: true });
  git(r, "init", "-q", "-b", "main");
  git(r, "config", "user.email", "t@t");
  git(r, "config", "user.name", "t");
  write(r, "web/app.ts", "base");
  write(r, "functions/index.ts", "base");
  commitAll(r, "base");
  return r;
}

let OUT = "";
let RC = 0;
function exec(env: Record<string, string>, args: string[]): void {
  const p = Bun.spawnSync(["bun", CHECK, ...args], { stdout: "pipe", stderr: "pipe", env: { ...process.env, ...env } });
  OUT = (p.stdout.toString() + p.stderr.toString()).replace(/\n+$/, "");
  RC = p.exitCode ?? -1;
}
const run = (env: Record<string, string>, ...args: string[]) => exec(env, [...args, "--no-fetch"]);
const runFetching = (...args: string[]) => exec({}, args);
const verdict = () => (OUT.split("\n")[0] ?? "").split(":")[0];

try {
  console.log("1. base shipped the same new files independently -> SUPERSEDED (the #392 shape)");
  let R = newRepo(`${TMP}/shipped`);
  git(R, "checkout", "-qb", "pr");
  write(R, "web/player.ts", "the PR's player page");
  write(R, "functions/player.ts", "the PR's endpoint");
  write(R, "web/only-pr.ts", "nobody else wrote this");
  write(R, "web/app.ts", "the PR links to the page");
  commitAll(R, "player page");
  git(R, "checkout", "-q", "main");
  write(R, "web/player.ts", "main's player page");
  write(R, "functions/player.ts", "main's endpoint");
  commitAll(R, "Players in the backoffice (#379)");
  write(R, "web/app.ts", "main moved on");
  commitAll(R, "unrelated edit to a file that already existed");
  run({}, "pr", "--repo", R);
  check("shipped", "exit code", 1, RC);
  check("shipped", "verdict", "SUPERSEDED", verdict());
  contains("shipped", "Players in the backoffice (#379)", OUT);
  contains("shipped", "2 of the 3 file(s)", OUT);
  contains("shipped", "2 add/add", OUT);
  check("shipped", "names the unrelated commit", false, OUT.includes("unrelated edit"));

  console.log("2. --json carries the issue's fields");
  run({}, "pr", "--repo", R, "--json");
  check("json", "exit code", 1, RC);
  const j = JSON.parse(OUT);
  check("json", "verdict", "SUPERSEDED", j.verdict);
  check("json", "commitsBehind", 2, j.commitsBehind);
  check("json", "mergeBase", git(R, "rev-parse", "--short", "main~2"), j.mergeBase);
  check("json", "filesAddedByPr", "functions/player.ts,web/only-pr.ts,web/player.ts", j.filesAddedByPr.join(","));
  check("json", "mainCommitsTouchingThoseFiles", 1, j.mainCommitsTouchingThoseFiles.length);
  check("json", "commit sha", git(R, "rev-parse", "--short", "main~1"), j.mainCommitsTouchingThoseFiles[0].sha);
  check("json", "addAddConflicts", 2, j.addAddConflicts);
  check("json", "conflictedFiles (the modify/modify counts too)", 3, j.conflictedFiles);

  console.log("3. base moved on elsewhere, even in files the PR modifies -> CLEAR");
  R = newRepo(`${TMP}/behind`);
  git(R, "checkout", "-qb", "pr");
  write(R, "web/new.ts", "new");
  write(R, "web/app.ts", "pr edit");
  commitAll(R, "pr");
  git(R, "checkout", "-q", "main");
  write(R, "web/app.ts", "main edit");
  write(R, "web/other.ts", "other");
  commitAll(R, "main moved");
  run({}, "pr", "--repo", R);
  check("behind", "exit code", 0, RC);
  check("behind", "verdict", "CLEAR", verdict());
  contains("behind", "1 commit(s) behind", OUT);

  console.log("4. a PR that adds nothing, and one not behind at all -> CLEAR");
  run({}, "main", "--repo", R);
  check("self", "exit code", 0, RC);
  check("self", "verdict", "CLEAR", verdict());

  console.log("5. base added the file byte-identically -> SUPERSEDED, with no add/add conflict");
  R = newRepo(`${TMP}/identical`);
  git(R, "checkout", "-qb", "pr");
  write(R, "web/new.ts", "same");
  commitAll(R, "pr");
  git(R, "checkout", "-q", "main");
  write(R, "web/new.ts", "same");
  commitAll(R, "main ships it");
  run({}, "pr", "--repo", R, "--json");
  check("identical", "exit code", 1, RC);
  check("identical", "addAddConflicts", 0, JSON.parse(OUT).addAddConflicts);

  console.log("6. overlap only under an excluded path -> CLEAR");
  R = newRepo(`${TMP}/excluded`);
  git(R, "checkout", "-qb", "pr");
  write(R, "graphify-out/graph.json", "pr build");
  commitAll(R, "graph");
  git(R, "checkout", "-q", "main");
  write(R, "graphify-out/graph.json", "ci build");
  commitAll(R, "ci graph");
  run({}, "pr", "--repo", R);
  check("excluded-off", "exit code (not excluded yet)", 1, RC);
  run({}, "pr", "--repo", R, "--exclude", "graphify-out");
  check("excluded-on", "exit code", 0, RC);
  run({}, "pr", "--repo", R, "--exclude", "");
  check("excluded-empty", "exit code (an empty exclude matches everything)", 2, RC);
  check("excluded-empty", "verdict", "UNKNOWN", verdict());
  write(R, ".specify/extensions/git/git-config.yml", "commit_exclude:\n  - graphify-out/");
  run({}, "pr", "--repo", R);
  check("commit_exclude", "exit code (read from git-config.yml)", 0, RC);

  console.log("7. what cannot be answered is UNKNOWN, never CLEAR");
  run({}, "no-such-branch", "--repo", R);
  check("unknown-branch", "exit code", 2, RC);
  check("unknown-branch", "verdict", "UNKNOWN", verdict());
  run({}, "pr", "--repo", R, "--base", "release-that-does-not-exist");
  check("unknown-base", "exit code", 2, RC);
  check("unknown-base", "verdict", "UNKNOWN", verdict());
  run({}, "pr", "--repo", `${TMP}/nowhere`);
  check("no-repo", "exit code", 2, RC);
  git(R, "checkout", "-q", "--orphan", "island");
  commitAll(R, "unrelated history");
  run({}, "island", "--repo", R);
  check("unrelated", "exit code", 2, RC);
  check("unrelated", "verdict", "UNKNOWN", verdict());
  run({}, "pr", "--repo", R, "--bogus");
  check("bad-option", "exit code", 2, RC);
  check("bad-option", "verdict on stdout", "UNKNOWN", verdict());
  run({}, "--repo", R);
  check("no-target", "exit code", 2, RC);

  console.log("8. a PR number is resolved through gh to its head sha and base");
  R = `${TMP}/shipped`;
  const BIN = `${TMP}/bin`;
  mkdirSync(BIN);
  const fakeGh = (body: string) => {
    writeFileSync(`${BIN}/gh`, `#!/bin/sh\n${body}\n`);
    chmodSync(`${BIN}/gh`, 0o755);
  };
  const PATH = `${BIN}:${process.env["PATH"] ?? ""}`;
  fakeGh(`echo '{"headRefOid":"${git(R, "rev-parse", "pr")}","baseRefName":"main"}'`);
  run({ PATH }, "392", "--repo", R);
  check("pr-number", "exit code", 1, RC);
  check("pr-number", "verdict", "SUPERSEDED", verdict());
  contains("pr-number", "#392", OUT);
  git(R, "branch", "release", "main~2");
  fakeGh(`echo '{"headRefOid":"${git(R, "rev-parse", "pr")}","baseRefName":"release"}'`);
  run({ PATH }, "392", "--repo", R);
  check("pr-base", "exit code (the PR's own base, not main)", 0, RC);
  contains("pr-base", "behind release", OUT);
  fakeGh("exit 1");
  run({ PATH }, "392", "--repo", R);
  check("pr-unreadable", "exit code", 2, RC);
  check("pr-unreadable", "verdict", "UNKNOWN", verdict());
  fakeGh(`echo '{"headRefOid":"0123456789012345678901234567890123456789","baseRefName":"main"}'`);
  run({ PATH }, "392", "--repo", R);
  check("pr-head-absent", "exit code", 2, RC);
  check("pr-head-absent", "verdict", "UNKNOWN", verdict());

  console.log("9. added paths are literal paths, never pathspecs");
  R = newRepo(`${TMP}/literal`);
  git(R, "checkout", "-qb", "magic");
  write(R, ":colon.ts", "pr");
  commitAll(R, "pr");
  git(R, "checkout", "-qb", "glob", "main");
  write(R, "r/[id].ts", "pr");
  commitAll(R, "pr");
  git(R, "checkout", "-q", "main");
  write(R, ":colon.ts", "main");
  write(R, "r/i.ts", "main");
  commitAll(R, "main");
  run({}, "magic", "--repo", R);
  check("magic-path", "exit code (same ':' path on both sides)", 1, RC);
  run({}, "glob", "--repo", R);
  check("glob-path", "exit code (base file merely matches the glob)", 0, RC);

  console.log("10. the remote is the truth: a stale local branch, an unreachable origin, a hostile base");
  const O = `${TMP}/origin.git`;
  git(TMP, "clone", "-q", "--bare", `${TMP}/shipped`, O);
  R = `${TMP}/clone`;
  git(TMP, "clone", "-q", O, R);
  git(R, "branch", "pr", "origin/main~2");
  run({}, "pr", "--repo", R);
  check("stale-local", "exit code (origin/pr decides)", 1, RC);
  contains("stale-local", "checking origin's", OUT);
  runFetching("pr", "--repo", R);
  check("fetch-ok", "exit code", 1, RC);
  const PWNED = `${TMP}/pwned`;
  runFetching("pr", "--repo", R, "--base", `--upload-pack=touch ${PWNED};`);
  check("dash-base", "exit code", 2, RC);
  check("dash-base", "verdict", "UNKNOWN", verdict());
  check("dash-base", "ran the injected command", false, existsSync(PWNED));
  git(R, "remote", "set-url", "origin", `${TMP}/gone.git`);
  runFetching("pr", "--repo", R);
  check("fetch-failed", "exit code (a stale origin/main is not an answer)", 2, RC);
  check("fetch-failed", "verdict", "UNKNOWN", verdict());
  contains("fetch-failed", "--no-fetch", OUT);
  run({}, "pr", "--repo", R);
  check("no-fetch", "exit code (local copy accepted on request)", 1, RC);
} finally {
  rmSync(TMP, { recursive: true, force: true });
}

console.log(fail ? "FAILED" : "all pr-supersede-check checks passed");
process.exit(fail);
