#!/usr/bin/env bun
// Checks the git extension's repo-wide worktree audit (worktree-audit.ts) and
// `clean.ts --all`, which cleans only what the audit calls `landed` (issue #100).
// Every unknown must fail closed: the failure that matters is deleting unlanded work.
// Usage: bun test-worktree-audit.ts
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const SRC = join(import.meta.dir, "extensions/git/scripts/ts");
// Physical path: git reports resolved worktree paths and macOS $TMPDIR is a symlink.
const TMP = realpathSync(mkdtempSync(join(tmpdir(), "worktree-audit-")));
let fail = 0;

function check(what: string, desc: string, want: string | number | boolean | null, got: string | number | boolean | null | undefined): void {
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
function git(r: string, ...args: string[]): boolean {
  return Bun.spawnSync(["git", "-C", r, ...args], { stdout: "ignore", stderr: "ignore" }).exitCode === 0;
}
const write = (p: string, s: string) => writeFileSync(p, `${s}\n`);
const commitAll = (r: string, msg: string) => git(r, "add", "-A") && git(r, "commit", "-qm", msg);

// A fake `gh` first on PATH: prints $FAKE_GH_JSON, or fails with $FAKE_GH_RC.
mkdirSync(`${TMP}/bin`);
writeFileSync(
  `${TMP}/bin/gh`,
  `#!/usr/bin/env bun
import { readFileSync } from "node:fs";
const rc = Number(process.env.FAKE_GH_RC || "0");
if (rc) { console.error("gh: could not authenticate"); process.exit(rc); }
process.stdout.write(readFileSync(process.env.FAKE_GH_JSON ?? "", "utf8"));
`,
);
chmodSync(`${TMP}/bin/gh`, 0o755);
const PRS = `${TMP}/prs.json`;

// The repo: scripts committed on main (clean.ts anchors on its own checkout), a bare origin.
const R = `${TMP}/repo`;
const ORIGIN = `${TMP}/origin.git`;
mkdirSync(R);
git(R, "init", "-q", "-b", "main");
git(R, "config", "user.email", "t@t");
git(R, "config", "user.name", "t");
cpSync(SRC, `${R}/ext/scripts/ts`, { recursive: true });
commitAll(R, "base");
Bun.spawnSync(["git", "init", "-q", "--bare", "-b", "main", ORIGIN]);
git(R, "remote", "add", "origin", ORIGIN);
git(R, "push", "-q", "origin", "main");

// One worktree per branch, each with one commit in its own file.
const wt = (name: string) => `${TMP}/wts/${name}`;
function addWorktree(name: string, dir = name, push = true): string {
  const p = wt(dir);
  git(R, "worktree", "add", "-q", "-b", name, p, "main");
  write(`${p}/${name}.txt`, "work");
  commitAll(p, `${name} work`);
  if (push) git(p, "push", "-q", "origin", name);
  return p;
}
const squash = (name: string) => git(R, "merge", "--squash", "-q", name) && git(R, "commit", "-qm", `${name} (squash)`);

const LANDED = addWorktree("landed", "landed with space");
const OPEN = addWorktree("open");
const CLOSED = addWorktree("closed");
const LOCAL = addWorktree("local", "local", false);
const DIRTY = addWorktree("dirty");
const LATE = addWorktree("late");
const DETACHED = addWorktree("detached");
for (const b of ["landed", "open", "dirty", "late", "detached"]) squash(b);
git(R, "push", "-q", "origin", "main");
write(`${DIRTY}/scratch.txt`, "uncommitted");
write(`${LATE}/after-merge.txt`, "stranded");
commitAll(LATE, "pushed after the squash");
git(LATE, "push", "-q", "origin", "late");
git(DETACHED, "checkout", "-q", "--detach");

const pr = (number: number, headRefName: string, state: string, isCrossRepository = false) => ({
  number,
  headRefName,
  state,
  mergedAt: state === "MERGED" ? "2026-09-10T00:00:00Z" : null,
  isCrossRepository,
});
const REAL_PRS = [
  pr(1, "landed", "MERGED"),
  pr(2, "open", "OPEN"),
  pr(3, "closed", "CLOSED"),
  pr(4, "dirty", "MERGED"),
  pr(5, "late", "MERGED"),
  pr(6, "local", "OPEN", true), // a fork's same-named branch: must not bind
  pr(7, "open", "MERGED"), // an earlier merged PR never outranks the open one
];
const setPrs = (list: object[]) => writeFileSync(PRS, JSON.stringify(list));
setPrs(REAL_PRS);

let OUT = "";
let RC = 0;
interface Opts {
  cwd?: string;
  env?: Record<string, string>;
}
function exec(cmd: string[], o: Opts = {}): void {
  const p = Bun.spawnSync(cmd, {
    cwd: o.cwd ?? R,
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env, PATH: `${TMP}/bin:${process.env.PATH}`, FAKE_GH_JSON: PRS, SPECKIT_GIT_LIVE_WINDOW_MIN: "0", ...o.env },
  });
  OUT = (p.stdout.toString() + p.stderr.toString()).replace(/\n+$/, "");
  RC = p.exitCode ?? -1;
}
type Rec = Record<string, string | number | boolean | null>;
function audit(o: Opts = {}, ...args: string[]): Map<string, Rec> {
  exec(["bun", `${R}/ext/scripts/ts/worktree-audit.ts`, ...args], o);
  const m = new Map<string, Rec>();
  if (RC !== 0) return m;
  for (const line of OUT.split("\n")) {
    const r = JSON.parse(line) as Rec;
    m.set(String(r.path), r);
  }
  return m;
}
const clean = (o: Opts, ...args: string[]) => exec(["bun", `${R}/ext/scripts/ts/clean.ts`, ...args], o);
const CANDIDATES = [LANDED, OPEN, CLOSED, LOCAL, DIRTY, LATE, DETACHED];
const allPresent = (what: string) => {
  for (const p of CANDIDATES) check(what, `left ${p.slice(TMP.length + 5)} alone`, true, existsSync(p));
};

try {
  console.log("1. one record per worktree, each verdict");
  let a = audit();
  check("audit", "exit code", 0, RC);
  check("audit", "record count", 8, a.size);
  check("main", "verdict", "main-worktree", a.get(R)?.verdict);
  check("landed", "verdict (path with a space read whole)", "landed", a.get(LANDED)?.verdict);
  check("landed", "landedOnBase", true, a.get(LANDED)?.landedOnBase);
  check("landed", "pr", 1, a.get(LANDED)?.pr);
  check("landed", "prState", "MERGED", a.get(LANDED)?.prState);
  check("landed", "mergedAt", "2026-09-10T00:00:00Z", a.get(LANDED)?.mergedAt);
  check("landed", "dirty", false, a.get(LANDED)?.dirty);
  check("landed", "ahead", 1, a.get(LANDED)?.ahead);
  check("landed", "unpushed", 0, a.get(LANDED)?.unpushed);
  check("open", "verdict (open PR beats content on base)", "open-pr", a.get(OPEN)?.verdict);
  check("open", "landedOnBase is still reported", true, a.get(OPEN)?.landedOnBase);
  check("open", "pr is the open one", 2, a.get(OPEN)?.pr);
  check("closed", "verdict", "closed-unmerged", a.get(CLOSED)?.verdict);
  check("closed", "landedOnBase", false, a.get(CLOSED)?.landedOnBase);
  check("local", "verdict (fork PR of the same name does not bind)", "no-pr-unpushed", a.get(LOCAL)?.verdict);
  check("local", "pr", null, a.get(LOCAL)?.pr);
  check("local", "unpushed", 1, a.get(LOCAL)?.unpushed);
  check("dirty", "verdict (dirty beats content on base)", "dirty", a.get(DIRTY)?.verdict);
  check("dirty", "dirty", true, a.get(DIRTY)?.dirty);
  check("late", "verdict (merged PR, commit after the squash)", "unlanded", a.get(LATE)?.verdict);
  check("detached", "verdict", "unknown", a.get(DETACHED)?.verdict);

  console.log("2. the worktree the command runs from is never a candidate");
  a = audit({ cwd: LANDED }, "--repo", R);
  check("current", "verdict", "current-worktree", a.get(LANDED)?.verdict);

  console.log("3. recent activity beats landed (default live window)");
  a = audit({ env: { SPECKIT_GIT_LIVE_WINDOW_MIN: "" } });
  check("live", "verdict", "in-use-by-another-session", a.get(LANDED)?.verdict);
  check("live", "landedOnBase is still reported", true, a.get(LANDED)?.landedOnBase);

  console.log("4. gh failure is never read as 'no PR'");
  a = audit({ env: { FAKE_GH_RC: "1" } });
  check("gh-fail", "exit code", 0, RC);
  check("gh-fail", "landed verdict", "unknown", a.get(LANDED)?.verdict);
  check("gh-fail", "local verdict", "unknown", a.get(LOCAL)?.verdict);
  check("gh-fail", "nothing is landed", 0, [...a.values()].filter((r) => r.verdict === "landed").length);
  writeFileSync(PRS, "not json");
  a = audit();
  check("gh-garbage", "nothing is landed", 0, [...a.values()].filter((r) => r.verdict === "landed").length);
  check("gh-garbage", "landed verdict", "unknown", a.get(LANDED)?.verdict);

  console.log("5. a PR listing that hits the cap is truncated, not complete");
  setPrs([...REAL_PRS, ...Array.from({ length: 1000 }, (_, i) => pr(100 + i, `other-${i}`, "MERGED"))]);
  a = audit();
  check("truncated", "landed verdict", "unknown", a.get(LANDED)?.verdict);
  check("truncated", "an open PR that was seen still counts", "open-pr", a.get(OPEN)?.verdict);
  setPrs(REAL_PRS);

  console.log("6. verify-landed UNKNOWN is never landed");
  a = audit({}, "--base", "release-that-does-not-exist");
  check("unknown-base", "landedOnBase", null, a.get(LANDED)?.landedOnBase);
  check("unknown-base", "landed verdict", "unknown", a.get(LANDED)?.verdict);
  check("unknown-base", "nothing is landed", 0, [...a.values()].filter((r) => r.verdict === "landed").length);

  console.log("7. the audit refuses to guess outside a repository or on a typo");
  exec(["bun", `${R}/ext/scripts/ts/worktree-audit.ts`, "--repo", TMP]);
  check("no-repo", "exit code", 2, RC);
  exec(["bun", `${R}/ext/scripts/ts/worktree-audit.ts`, "--al"]);
  check("typo", "exit code", 2, RC);

  console.log("8. clean.ts --all --force is refused; nothing is deleted");
  clean({}, "--all", "--force");
  check("all-force", "exit code", 1, RC);
  contains("all-force", "--force is not allowed with --all", OUT);
  allPresent("all-force");

  console.log("9. clean.ts --all --dry-run lists and changes nothing");
  clean({}, "--all", "--dry-run");
  check("dry-run", "exit code", 0, RC);
  contains("dry-run", `would clean ${LANDED}`, OUT);
  contains("dry-run", "1 would be cleaned, 7 declined", OUT);
  allPresent("dry-run");

  console.log("10. clean.ts --all with gh failing cleans nothing");
  clean({ env: { FAKE_GH_RC: "1" } }, "--all");
  check("all-gh-fail", "exit code", 0, RC);
  contains("all-gh-fail", "cleaned 0, failed 0, declined 8", OUT);
  allPresent("all-gh-fail");

  console.log("11. clean.ts --all started from the landed worktree does not delete it");
  clean({ cwd: LANDED }, "--all");
  contains("all-from-landed", "current-worktree", OUT);
  allPresent("all-from-landed");

  console.log("12. clean.ts --all cleans the landed worktree and only that one");
  clean({}, "--all");
  check("all", "exit code", 0, RC);
  check("all", "landed worktree removed", false, existsSync(LANDED));
  check("all", "landed branch deleted", false, git(R, "show-ref", "--verify", "--quiet", "refs/heads/landed"));
  for (const [p, v] of [
    [OPEN, "open-pr"],
    [CLOSED, "closed-unmerged"],
    [LOCAL, "no-pr-unpushed"],
    [DIRTY, "dirty"],
    [LATE, "unlanded"],
    [DETACHED, "unknown"],
  ] as const) {
    check("all", `kept ${v} worktree`, true, existsSync(p));
    contains("all", `declined ${p} `, OUT);
    contains("all", `: ${v} — `, OUT);
  }
  for (const b of ["open", "closed", "local", "dirty", "late"]) check("all", `kept branch ${b}`, true, git(R, "show-ref", "--verify", "--quiet", `refs/heads/${b}`));
  contains("all", "cleaned 1, failed 0, declined 7", OUT);
} finally {
  rmSync(TMP, { recursive: true, force: true });
}

console.log(fail === 0 ? "ALL PASS" : "FAILURES");
process.exit(fail);
