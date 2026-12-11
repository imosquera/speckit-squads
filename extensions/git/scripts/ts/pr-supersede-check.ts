#!/usr/bin/env bun
// git extension: pr-supersede-check.ts
// Before merging <base> into a PR that has fallen behind: has <base> already
// shipped this work on its own? Two of five "merge in main and repush" runs found
// out only after a worktree, an install and a 21-conflict merge (issue #101).
// The signal is base commits since the fork point touching files the PR *adds*:
// those paths did not exist when the PR forked, so anything on the base under
// them was built independently. Needs no worktree and no install.
//
// Usage: pr-supersede-check.ts <pr-number | branch | commit> [--base <ref>] [--repo <dir>]
//                              [--exclude <path>]... [--no-fetch] [--json]
//
// An all-digit argument is always a PR number; name a branch called `123` as
// `refs/heads/123`.
//
// Contract: first stdout line is `CLEAR:` / `SUPERSEDED:` / `UNKNOWN:`; exit 0
// CLEAR, 1 SUPERSEDED, 2 UNKNOWN (a usage error included). Only exit 0 says "go
// ahead and merge". --json replaces the CLEAR/SUPERSEDED text with one JSON line
// of fixed shape.
import { resolve } from "node:path";
import { statSync } from "node:fs";
import { commitExcludes, resolveBaseRef } from "./git-common.ts";

const USAGE =
  "[pr-supersede-check] Usage: pr-supersede-check.ts <pr-number | branch | commit> [--base <ref>] [--repo <dir>] [--exclude <path>]... [--no-fetch] [--json]";

function dieUsage(msg: string): never {
  console.log(`UNKNOWN: ${msg}`);
  console.error(USAGE);
  process.exit(2);
}

function unknown(msg: string): never {
  console.log(`UNKNOWN: ${msg}`);
  process.exit(2);
}

let target = "";
let base = "";
let repo = "";
let doFetch = true;
let json = false;
const excludes: string[] = [];

const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const a = argv[i] ?? "";
  const next = (what: string) => {
    if (i + 1 >= argv.length) dieUsage(`${a} requires ${what}`);
    return argv[++i] ?? "";
  };
  if (a === "--base") base = next("a ref");
  else if (a === "--repo") repo = next("a directory");
  else if (a === "--exclude") {
    const e = next("a path");
    // An empty exclude is the pathspec for everything: no added files, always CLEAR.
    if (!e) dieUsage("--exclude requires a non-empty path");
    excludes.push(e);
  }
  else if (a === "--no-fetch") doFetch = false;
  else if (a === "--json") json = true;
  else if (a === "--help" || a === "-h") {
    console.log(`Usage: pr-supersede-check.ts <pr-number | branch | commit> [--base <ref>] [--repo <dir>]
                             [--exclude <path>]... [--no-fetch] [--json]

Run BEFORE merging the base into a PR that has fallen behind. An all-digit
argument is always a PR number (head and base are read from gh) — name a branch
called 123 as refs/heads/123. Anything else is a branch or commit; a branch that
also exists on origin is read from origin when the two differ.

Verdict (first line of stdout):
  CLEAR:      the base has not touched any file this PR adds — merge as usual
  SUPERSEDED: the base has commits since the fork point under files this PR adds;
              read them, then close as superseded or file the delta — do not merge first
  UNKNOWN:    the question could not be answered (no such PR or branch, unresolvable base, …)

Exit: 0 = CLEAR, 1 = SUPERSEDED, 2 = UNKNOWN. UNKNOWN is not a pass.`);
    process.exit(0);
  } else if (a.startsWith("-")) dieUsage(`unknown option: ${a}`);
  else {
    if (target) dieUsage("only one PR number or branch may be given");
    target = a;
  }
}
if (!target) dieUsage("no PR number or branch given");

if (!Bun.which("git")) unknown("git not found");

if (repo) {
  repo = resolve(repo);
  let isDir = false;
  try {
    isDir = statSync(repo).isDirectory();
  } catch {}
  if (!isDir) unknown("--repo path does not exist");
} else {
  repo = process.cwd();
}

function git(cwd: string, ...args: string[]): { ok: boolean; code: number; out: string } {
  const r = Bun.spawnSync(["git", "-C", cwd, ...args], { stdout: "pipe", stderr: "ignore" });
  return { ok: r.exitCode === 0, code: r.exitCode ?? -1, out: r.stdout.toString().replace(/\n+$/, "") };
}
const nul = (s: string) => s.split("\0").filter((l) => l !== "");

if (!git(repo, "rev-parse", "--is-inside-work-tree").ok) unknown(`${repo} is not a git repository`);
const top = git(repo, "rev-parse", "--show-toplevel");
const root = top.ok ? top.out : repo;
const g = (...args: string[]) => git(root, ...args);
const isCommit = (ref: string) => g("rev-parse", "--verify", "--quiet", `${ref}^{commit}`).ok;

// The head. A PR number is resolved through gh to a sha, never to a local branch
// of the same name: a local branch behind the PR answers for a stale copy.
let headRef = target;
let label = target;
let pr: number | null = null;
if (/^\d+$/.test(target)) {
  pr = Number(target);
  if (!Bun.which("gh")) unknown(`gh not found — cannot resolve PR #${pr}; pass its branch instead`);
  const r = Bun.spawnSync(["gh", "pr", "view", target, "--json", "headRefOid,baseRefName"], { cwd: root, stdout: "pipe", stderr: "ignore" });
  let view: { headRefOid?: unknown; baseRefName?: unknown } = {};
  try {
    if (r.exitCode === 0) view = JSON.parse(r.stdout.toString());
  } catch {}
  if (typeof view.headRefOid !== "string" || !view.headRefOid) unknown(`could not read PR #${pr} from gh`);
  headRef = view.headRefOid;
  label = `#${pr}`;
  if (!base && typeof view.baseRefName === "string") base = view.baseRefName;
  if (!isCommit(headRef) && doFetch) g("fetch", "--quiet", "origin", `pull/${pr}/head`);
  if (!isCommit(headRef)) unknown(`PR #${pr}'s head ${headRef.slice(0, 8)} is not in this repository — fetch it first`);
} else {
  // Remote first, as for the base: the PR is what origin holds, and a local
  // branch left behind it adds fewer files and reads as CLEAR.
  const sha = (ref: string) => g("rev-parse", "--verify", "--quiet", `${ref}^{commit}`).out;
  const local = sha(`refs/heads/${target}`);
  const remote = sha(`refs/remotes/origin/${target}`);
  if (remote && (!isCommit(target) || (local && local !== remote))) {
    headRef = `refs/remotes/origin/${target}`;
    label = `origin/${target}`;
    if (local) console.error(`[pr-supersede-check] local '${target}' (${local.slice(0, 8)}) differs from origin/${target} (${remote.slice(0, 8)}) — checking origin's`);
  } else if (!isCommit(target)) unknown(`no such branch or commit '${target}'`);
}

base ||= "main";
const resolved = resolveBaseRef(root, base, doFetch);
const baseRef = resolved.ref;
if (baseRef === null) unknown(`base '${base}' does not resolve to a commit here`);
// A base that could not be refreshed is missing exactly the commits being asked about.
if (resolved.fetchFailed) unknown(`could not refresh origin/${base.replace(/^origin\//, "")} — re-run with --no-fetch to accept the local copy`);

const headSha = g("rev-parse", `${headRef}^{commit}`).out;
const baseSha = g("rev-parse", `${baseRef}^{commit}`).out;
const mb = g("merge-base", baseSha, headSha);
if (!mb.ok || !mb.out) unknown(`${label} and ${baseRef} share no history — no fork point to measure from`);
const mergeBase = mb.out;

const behind = g("rev-list", "--count", `${mergeBase}..${baseSha}`);
if (!behind.ok) unknown(`could not count commits on ${baseRef}`);
const commitsBehind = Number(behind.out);

// Files the PR adds: absent at the fork point, present on the head. --no-renames
// so a path is judged by where it now lives, whatever diff.renames says.
// commit_exclude paths are generated churn, not work; --exclude adds to them.
excludes.push(...commitExcludes(root));
const pathspec = ["--", ".", ...excludes.map((e) => `:(exclude)${e}`)];
const added = g("diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", mergeBase, headSha, ...pathspec);
if (!added.ok) unknown(`could not diff ${label} against its fork point`);
const filesAddedByPr = nul(added.out).sort();

// The deciding evidence: base commits since the fork point under those paths.
// The added files never go on a command line: as arguments they are pathspecs
// (`r/[id].ts` is a glob, `:x.ts` is magic) and enough of them overflow argv.
// Each side is listed whole and intersected here, by literal path.
const addedSet = new Set(filesAddedByPr);
let mainCommits: { sha: string; subject: string }[] = [];
let touched: string[] = [];
let addAdd: string[] = [];
if (filesAddedByPr.length && commitsBehind > 0) {
  const log = g("log", "--format=%x01%h%x09%s%x02", "--name-only", "--no-renames", "-z", `${mergeBase}..${baseSha}`);
  if (!log.ok) unknown(`could not read ${baseRef}'s history since the fork point`);
  const hit = new Set<string>();
  for (const rec of log.out.split("\x01").slice(1)) {
    const end = rec.indexOf("\x02");
    const names = nul(rec.slice(end + 1)).map((n) => n.replace(/^\n+/, "")).filter((n) => addedSet.has(n));
    if (!names.length) continue;
    for (const n of names) hit.add(n);
    const head = rec.slice(0, end);
    const t = head.indexOf("\t");
    mainCommits.push({ sha: head.slice(0, t), subject: head.slice(t + 1) });
  }
  touched = filesAddedByPr.filter((f) => hit.has(f));
  // add/add = absent at the fork point, present on both sides, different content.
  // Read off the two trees rather than parsed out of a merge's prose.
  const blobs = (rev: string) => {
    const r = g("ls-tree", "-r", "-z", rev);
    if (!r.ok) unknown(`could not list the tree of ${rev.slice(0, 8)}`);
    const m = new Map<string, string>();
    for (const e of nul(r.out)) {
      const t = e.indexOf("\t");
      const path = e.slice(t + 1);
      if (addedSet.has(path)) m.set(path, e.slice(0, t));
    }
    return m;
  };
  const onBase = blobs(baseSha);
  const onHead = blobs(headSha);
  addAdd = filesAddedByPr.filter((f) => onBase.has(f) && onBase.get(f) !== onHead.get(f));
}

// Size of the merge being avoided, as a dry run in the object database (git >= 2.38).
// null when this git cannot say; the verdict never depends on it.
let conflictedFiles: number | null = null;
const mt = g("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", baseSha, headSha);
if (mt.code === 0) conflictedFiles = 0;
else if (mt.code === 1) conflictedFiles = Math.max(0, nul(mt.out).length - 1);

const superseded = mainCommits.length > 0;
const verdict = superseded ? "SUPERSEDED" : "CLEAR";
const short = (sha: string) => g("rev-parse", "--short", sha).out || sha.slice(0, 8);

if (json) {
  console.log(
    JSON.stringify({
      verdict,
      superseded,
      pr,
      head: headSha,
      base: baseRef,
      mergeBase: short(mergeBase),
      commitsBehind,
      filesAddedByPr,
      mainCommitsTouchingThoseFiles: mainCommits,
      addAddConflicts: addAdd.length,
      conflictedFiles,
    }),
  );
  process.exit(superseded ? 1 : 0);
}

const where = `${label} (${headSha.slice(0, 8)}) forked at ${short(mergeBase)}, ${commitsBehind} commit(s) behind ${baseRef}`;
if (!superseded) {
  console.log(`CLEAR: ${baseRef} has not touched any of the ${filesAddedByPr.length} file(s) ${label} adds — merge as usual`);
  console.log(`       ${where}${conflictedFiles === null ? "" : `; ${conflictedFiles} conflicted file(s) expected`}`);
  process.exit(0);
}

console.log(
  `SUPERSEDED: ${baseRef} has ${mainCommits.length} commit(s) since the fork point under ${touched.length} of the ${filesAddedByPr.length} file(s) ${label} adds — read them before merging; close as superseded, or file the delta`,
);
console.log(
  `            ${where}; ${addAdd.length} add/add conflict(s)${conflictedFiles === null ? "" : `, ${conflictedFiles} conflicted file(s) in all`}`,
);
console.log(`--- ${baseRef} commits touching files ${label} adds ---`);
console.log(mainCommits.slice(0, 50).map((c) => `${c.sha} ${c.subject}`).join("\n"));
console.log(`--- files ${label} adds that ${baseRef} has touched ---`);
console.log(touched.slice(0, 50).map((f) => (addAdd.includes(f) ? `${f}  (add/add)` : f)).join("\n"));
process.exit(1);
