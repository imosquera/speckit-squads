#!/usr/bin/env bun
// git extension: worktree-audit.ts
// One JSON record per worktree of this repo, each with a verdict saying whether
// the worktree is safe to clean. `clean.ts --all` consumes it (issue #100).
//
// Usage: worktree-audit.ts [--base <ref>] [--repo <dir>] [--no-fetch]
//
// stdout: one JSON object per line, keys in this order:
//   {path, branch, pr, prState, mergedAt, landedOnBase, dirty, ahead, behind, unpushed, verdict, reason}
// Exit 0 when the audit ran (whatever the verdicts), 2 when it could not.
//
// Only `landed` is safe to clean. The first rule that matches decides:
//   main-worktree              the primary checkout
//   current-worktree           where this command (or this script) is running from
//   base-branch                the worktree has the base branch itself checked out
//   unknown                    detached HEAD, locked, missing directory, unreadable status
//   dirty                      uncommitted or untracked work outside commit_exclude
//   in-use-by-another-session  touched inside the live window, or activity unreadable
//   unknown                    gh could not list PRs (never read as "no PR")
//   open-pr                    an open PR has this head branch
//   unknown                    verify-landed.ts answered UNKNOWN or could not run
//   no-work                    no commits past the base and no merged PR — nothing was ever done here
//   landed                     verify-landed.ts proved the content is on the base
//   closed-unmerged            PR closed without merging, content not on the base
//   no-pr-unpushed             no PR, commits exist only locally
//   unlanded                   pushed or merged, yet the branch holds content the base lacks
//
// `landedOnBase` is verify-landed.ts's answer and nothing else: this script never
// re-derives the content check. Read-only: no index refresh, one fetch in the primary.
import { existsSync, statSync } from "node:fs";
import { resolve } from "node:path";
import { commitExcludes, resolveBaseRef } from "./git-common.ts";

const USAGE = "Usage: worktree-audit.ts [--base <ref>] [--repo <dir>] [--no-fetch]";

function die(msg: string): never {
  console.error(`[worktree-audit] ${msg}`);
  process.exit(2);
}

let base = "";
let repo = "";
let doFetch = true;
const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const a = argv[i] ?? "";
  const next = (what: string) => {
    if (i + 1 >= argv.length) die(`${a} requires ${what}\n${USAGE}`);
    return argv[++i] ?? "";
  };
  if (a === "--base") base = next("a ref");
  else if (a === "--repo") repo = next("a directory");
  else if (a === "--no-fetch") doFetch = false;
  else if (a === "--help" || a === "-h") {
    console.log(`${USAGE}

One JSON record per worktree: {path, branch, pr, prState, mergedAt, landedOnBase,
dirty, ahead, behind, unpushed, verdict, reason}. Only the verdict 'landed' is safe
to clean; every unknown (gh failure, unverifiable branch) is a refusal.
SPECKIT_GIT_LIVE_WINDOW_MIN (default 120) is how recently a worktree must have
been touched to count as in use by another session.`);
    process.exit(0);
  } else die(`unknown argument: ${a}\n${USAGE}`);
}

function git(cwd: string, ...args: string[]): { ok: boolean; out: string } {
  // --no-optional-locks: a status that refreshed the index would itself count as activity.
  const r = Bun.spawnSync(["git", "--no-optional-locks", "-C", cwd, ...args], { stdout: "pipe", stderr: "ignore" });
  return { ok: r.exitCode === 0, out: r.stdout.toString().replace(/\n+$/, "") };
}

if (!Bun.which("git")) die("git not found");
repo = resolve(repo || process.cwd());
if (!git(repo, "rev-parse", "--is-inside-work-tree").ok) die(`${repo} is not a git repository`);

interface Worktree {
  path: string;
  branch: string;
  /** why this entry cannot be judged at all, or "" */
  blocked: string;
}

// Paths are read whole from --porcelain -z: they contain spaces, and may contain newlines.
function worktrees(): Worktree[] {
  const list = git(repo, "worktree", "list", "--porcelain", "-z");
  if (!list.ok) die("git worktree list failed");
  const out: Worktree[] = [];
  for (const block of list.out.split("\0\0")) {
    const wt: Worktree = { path: "", branch: "", blocked: "" };
    for (const line of block.split("\0")) {
      if (line.startsWith("worktree ")) wt.path = line.slice("worktree ".length);
      else if (line.startsWith("branch refs/heads/")) wt.branch = line.slice("branch refs/heads/".length);
      else if (line === "detached") wt.blocked ||= "detached HEAD — no branch to check";
      else if (line === "locked" || line.startsWith("locked ")) wt.blocked ||= "worktree is locked";
      else if (line === "prunable" || line.startsWith("prunable ")) wt.blocked ||= "worktree directory is missing";
    }
    if (wt.path) out.push(wt);
  }
  return out;
}

const all = worktrees();
const primary = all[0]?.path ?? die("git worktree list reported no worktrees");

// Never a candidate: the checkout the command was started from, and the one this script lives in.
let cwd: string;
try {
  cwd = process.cwd();
} catch {
  die("the current directory is unreadable — cannot tell which worktree this command runs from");
}
const here = new Set(
  [cwd, import.meta.dir].map((d) => git(d, "rev-parse", "--show-toplevel")).flatMap((r) => (r.ok ? [r.out] : [])),
);

// --- base: remote-tracking ref first, as verify-landed.ts resolves it ---
const baseName = base || "main";
const bare = baseName.replace(/^origin\//, "");
const baseRef = resolveBaseRef(primary, baseName, doFetch).ref ?? "";
// The local branch the resolved base IS, when it is one (no remote, or --base refs/heads/x).
const baseFull = baseRef ? git(primary, "rev-parse", "--symbolic-full-name", baseRef).out : "";

// --- PRs: one listing. null = unknown, which is never "no PR". ---
interface Pr {
  number: number;
  head: string;
  state: string;
  mergedAt: string | null;
}
const PR_LIMIT = 1000;
let prs: Pr[] | null = null;
let prsUnknown = "";
let prsTruncated = false;

function parsePrs(text: string): Pr[] | null {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return null;
  }
  if (!Array.isArray(raw)) return null;
  const out: Pr[] = [];
  for (const item of raw as unknown[]) {
    if (typeof item !== "object" || item === null) return null;
    const r = item as Record<string, unknown>;
    if (typeof r.number !== "number" || typeof r.headRefName !== "string" || typeof r.state !== "string") return null;
    // A fork's branch name never binds a same-named local branch.
    if (r.isCrossRepository === true) continue;
    out.push({ number: r.number, head: r.headRefName, state: r.state.toUpperCase(), mergedAt: typeof r.mergedAt === "string" ? r.mergedAt : null });
  }
  return out;
}

if (!Bun.which("gh")) prsUnknown = "gh CLI not found";
else {
  const r = Bun.spawnSync(
    ["gh", "pr", "list", "--state", "all", "--limit", String(PR_LIMIT), "--json", "number,headRefName,state,mergedAt,isCrossRepository"],
    { cwd: primary, stdout: "pipe", stderr: "ignore" },
  );
  const text = r.stdout.toString();
  if (r.exitCode !== 0) prsUnknown = "gh pr list failed (auth or network)";
  else {
    let count = 0;
    try {
      const raw: unknown = JSON.parse(text);
      if (Array.isArray(raw)) count = raw.length;
    } catch {}
    prs = parsePrs(text);
    if (prs === null) prsUnknown = "gh pr list returned unreadable output";
    else prsTruncated = count >= PR_LIMIT;
  }
}

// Open beats merged beats closed: an open PR is the one a deletion would hurt.
function prFor(branch: string): Pr | null {
  const mine = (prs ?? []).filter((p) => p.head === branch);
  for (const state of ["OPEN", "MERGED", "CLOSED"]) {
    const hit = mine.filter((p) => p.state === state).sort((a, b) => b.number - a.number)[0];
    if (hit) return hit;
  }
  return null;
}

// --- liveness: the idea of autopilot's worktree_touched() (preflight-issues.ts),
// duplicated because extensions install independently and never import each other.
// Newest of: the checkout's own git dir stamps, the branch reflog, the tip commit.
// 0 = unreadable, which the caller treats as in use — and an unreadable git dir
// is unreadable outright, never a fallback to commit age.
function lastActivity(wt: Worktree): number {
  const stamps: number[] = [];
  const gitdir = git(wt.path, "rev-parse", "--absolute-git-dir");
  if (!gitdir.ok || !gitdir.out) return 0;
  try {
    for (const f of ["", "/HEAD"]) stamps.push(Math.floor(statSync(gitdir.out + f).mtimeMs / 1000));
  } catch {
    return 0;
  }
  for (const f of ["index", "logs/HEAD"]) {
    try {
      stamps.push(Math.floor(statSync(`${gitdir.out}/${f}`).mtimeMs / 1000));
    } catch {}
  }
  for (const flags of [["-g"], []]) {
    const t = git(wt.path, "log", ...flags, "-1", "--format=%ct", `refs/heads/${wt.branch}`).out;
    if (/^\d+$/.test(t)) stamps.push(Number(t));
  }
  return stamps.length ? Math.max(...stamps) : 0;
}
const rawWindow = (process.env.SPECKIT_GIT_LIVE_WINDOW_MIN ?? "").trim();
const windowMin = /^\d+$/.test(rawWindow) ? Number(rawWindow) : 120;

const verifier = `${import.meta.dir}/verify-landed.ts`;
// The fetch already happened once above; a per-worktree fetch would stamp each git dir.
function landedOnBase(wt: Worktree): boolean | null {
  if (!existsSync(verifier)) return null;
  const r = Bun.spawnSync([process.execPath, verifier, wt.branch, "--repo", wt.path, "--no-fetch", ...(base ? ["--base", base] : [])], {
    stdout: "pipe",
    stderr: "ignore",
  });
  const first = r.stdout.toString().split("\n")[0] ?? "";
  if (r.exitCode === 0 && first.startsWith("LANDED:")) return true;
  if (r.exitCode === 1 && first.startsWith("NOT-LANDED:")) return false;
  return null;
}

const count = (s: string) => (/^\d+$/.test(s) ? Number(s) : null);
const isDir = (p: string) => {
  try {
    return statSync(p).isDirectory();
  } catch {
    return false;
  }
};

for (const wt of all) {
  const readable = isDir(wt.path);
  const judgeable = readable && wt.branch !== "";
  const pr = wt.branch ? prFor(wt.branch) : null;

  let dirty: boolean | null = null;
  if (readable) {
    const excludes = commitExcludes(wt.path).map((e) => `:(exclude)${e}`);
    // --untracked-files=all: status.showUntrackedFiles=no must not hide untracked work.
    const st = git(wt.path, "status", "--porcelain", "--untracked-files=all", "--", ".", ...excludes);
    if (st.ok) dirty = st.out !== "";
  }

  let ahead: number | null = null;
  let behind: number | null = null;
  let unpushed: number | null = null;
  let landed: boolean | null = null;
  if (judgeable) {
    const ref = `refs/heads/${wt.branch}`;
    if (baseRef) {
      const lr = /^(\d+)\s+(\d+)$/.exec(git(wt.path, "rev-list", "--left-right", "--count", `${baseRef}...${ref}`).out);
      if (lr) [behind, ahead] = [Number(lr[1]), Number(lr[2])];
    }
    // Commits on no remote and not on the base: work that exists only here.
    unpushed = count(git(wt.path, "rev-list", "--count", ref, "--not", "--remotes", ...(baseRef ? [baseRef] : [])).out);
    if (wt.path !== primary) landed = landedOnBase(wt);
  }

  let verdict: string;
  let reason: string;
  const touched = judgeable ? lastActivity(wt) : 0;
  const idleMin = touched ? Math.floor((Date.now() / 1000 - touched) / 60) : null;
  if (wt.path === primary) [verdict, reason] = ["main-worktree", "the primary checkout is never cleaned"];
  else if (here.has(wt.path)) [verdict, reason] = ["current-worktree", "this command is running from it"];
  else if (wt.branch && (wt.branch === bare || baseFull === `refs/heads/${wt.branch}`)) {
    [verdict, reason] = ["base-branch", `'${wt.branch}' is the base itself — there is nothing for it to have landed on`];
  } else if (wt.blocked || !judgeable) [verdict, reason] = ["unknown", wt.blocked || "worktree directory is missing or has no branch"];
  else if (dirty === null) [verdict, reason] = ["unknown", "git status failed — cannot tell whether it holds uncommitted work"];
  else if (dirty) [verdict, reason] = ["dirty", "uncommitted or untracked changes"];
  else if (idleMin === null) [verdict, reason] = ["in-use-by-another-session", "last activity unreadable — assumed in use"];
  else if (idleMin < windowMin) {
    verdict = "in-use-by-another-session";
    reason = `touched ${idleMin} min ago, inside the ${windowMin} min live window (SPECKIT_GIT_LIVE_WINDOW_MIN=0 if no session is using it)`;
  } else if (prs === null) [verdict, reason] = ["unknown", `${prsUnknown} — cannot tell whether a PR is open`];
  else if (pr?.state === "OPEN") [verdict, reason] = ["open-pr", `PR #${pr.number} is open — deleting the branch would close it`];
  else if (prsTruncated) [verdict, reason] = ["unknown", `PR search truncated at ${PR_LIMIT} — cannot tell whether a PR is open`];
  else if (landed === null) [verdict, reason] = ["unknown", `verify-landed.ts could not prove anything against ${baseName}`];
  else if (ahead === null) [verdict, reason] = ["unknown", `cannot count commits past ${baseName}`];
  else if (ahead === 0 && pr?.state !== "MERGED") {
    [verdict, reason] = ["no-work", `no commits past ${baseRef} and no merged PR — a feature that has not started, not one that landed`];
  } else if (landed) [verdict, reason] = ["landed", `content is on ${baseRef || baseName}${pr ? ` (PR #${pr.number} ${pr.state.toLowerCase()})` : ""}`];
  else if (pr?.state === "CLOSED") [verdict, reason] = ["closed-unmerged", `PR #${pr.number} was closed without merging — deleting throws the work away`];
  else if (pr === null && unpushed !== 0) [verdict, reason] = ["no-pr-unpushed", `no PR and ${unpushed ?? "an unknown number of"} commit(s) exist only locally`];
  else [verdict, reason] = ["unlanded", `${pr ? `PR #${pr.number} ${pr.state.toLowerCase()}` : "pushed, no PR"}, but the branch holds content ${baseRef || baseName} lacks`];

  console.log(
    JSON.stringify({
      path: wt.path,
      branch: wt.branch || null,
      pr: pr?.number ?? null,
      prState: pr?.state ?? null,
      mergedAt: pr?.mergedAt ?? null,
      landedOnBase: landed,
      dirty,
      ahead,
      behind,
      unpushed,
      verdict,
      reason,
    }),
  );
}
