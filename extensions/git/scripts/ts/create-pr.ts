#!/usr/bin/env bun
// git extension: create-pr.ts
// Open a GitHub PR for the current feature branch. With a source_issue in
// .specify/feature.json the title is prefixed `#N: `, the body carries
// `Closes #N`, and the issue's labels (minus autopilot:*) are copied onto the
// PR unless `pr_copy_labels: false`.
//
// Usage: create-pr.ts [base_branch] [--draft] [--title <t>] [--body-file <path>]
//   base_branch defaults to "main". --draft opens it as a draft directly
//   (gh pr create --draft), never create-then-convert (issue #28).
//   --title replaces the spec H1 (the `#N: ` prefix still applies); --body-file
//   replaces the generated description, and `Closes #N` plus the session footer
//   are still appended. Both also update a PR that already exists (issue #124).
// Status lines go to stderr; stdout stays empty.
import { readFileSync, realpathSync, statSync } from "node:fs";
import { dirname } from "node:path";
import { commitExcludes, resolveBaseRef, resolveFeature, sourceIssueSidecar } from "./git-common.ts";

const USAGE = "[specify] Usage: create-pr.ts [base_branch] [--draft] [--title <t>] [--body-file <path>]";
let baseBranch = "";
let draft = false;
let titleArg = "";
let bodyArg: string | null = null;
const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const a = argv[i] ?? "";
  if (a === "--draft") draft = true;
  else if (a === "--title" || a === "--body-file") {
    const v = argv[++i];
    if (!v || v.startsWith("--")) {
      console.error(`[specify] Error: ${a} needs a value`);
      console.error(USAGE);
      process.exit(1);
    }
    if (a === "--title") titleArg = v;
    else {
      // Read here: before the chdir below, and before anything is pushed or created.
      try {
        bodyArg = readFileSync(v, "utf8").replace(/\s+$/, "");
      } catch {
        console.error(`[specify] Error: cannot read --body-file: ${v}`);
        process.exit(1);
      }
      if (!bodyArg) {
        console.error(`[specify] Error: --body-file is empty: ${v}`);
        process.exit(1);
      }
    }
  } else if (a.startsWith("-")) {
    console.error(`[specify] Error: unknown option: ${a}`);
    console.error(USAGE);
    process.exit(1);
  } else {
    if (baseBranch) {
      console.error(`[specify] Error: unexpected argument: ${a}`);
      process.exit(1);
    }
    baseBranch = a;
  }
}
baseBranch ||= "main";

const stat = (p: string) => {
  try {
    return statSync(p);
  } catch {
    return null;
  }
};
const readText = (p: string) => {
  try {
    return readFileSync(p, "utf8");
  } catch {
    return null;
  }
};
function findProjectRoot(dir: string): string | null {
  for (; dir !== "/"; dir = dirname(dir)) {
    if (stat(`${dir}/.specify`)?.isDirectory() || stat(`${dir}/.git`)?.isDirectory()) return dir;
  }
  return null;
}

type Run = { ok: boolean; out: string; both: string };
function run(cmd: string[]): Run {
  const r = Bun.spawnSync(cmd, { stdout: "pipe", stderr: "pipe" });
  const out = r.stdout.toString().replace(/\n+$/, "");
  return { ok: r.exitCode === 0, out, both: (r.stdout.toString() + r.stderr.toString()).replace(/\n+$/, "") };
}
const git = (...args: string[]) => run(["git", ...args]);
const gh = (...args: string[]) => run(["gh", ...args]);
// A step bash ran under `set -e`: output shown (stdout optionally hidden), failure aborts.
function must(cmd: string[], stdout: "inherit" | "ignore" | "pipe" = "inherit"): string {
  const r = Bun.spawnSync(cmd, { stdout, stderr: "inherit" });
  if (r.exitCode !== 0) process.exit(r.exitCode ?? 1);
  return stdout === "pipe" ? (r.stdout?.toString() ?? "").replace(/\n+$/, "") : "";
}

if (!Bun.which("git")) {
  console.error("[specify] Error: git not found");
  process.exit(1);
}
if (!Bun.which("gh")) {
  console.error("[specify] Error: gh CLI not found; install https://cli.github.com/");
  process.exit(1);
}
// The caller's checkout, not the script's: run from a feature worktree through
// the main checkout's path, the script location is `main` (issue #124).
const top = git("rev-parse", "--show-toplevel");
if (!top.ok || !top.out) {
  console.error("[specify] Error: not inside a git repository; cd into the checkout whose PR you mean");
  process.exit(1);
}
const root = top.out;
// The mirror call is ambiguous and this script force-pushes: a script inside one
// linked worktree, run from a different checkout, could mean either.
const scriptRoot = findProjectRoot(import.meta.dir);
if (scriptRoot && realpathSync(scriptRoot) !== realpathSync(root)) {
  const dirs = git("-C", scriptRoot, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir").out.split("\n");
  if (dirs.length === 2 && dirs[0] !== dirs[1]) {
    console.error(`[specify] Error: this script belongs to the linked worktree ${scriptRoot}`);
    console.error(`[specify]   but was run from ${root}. Refusing to guess; cd into the checkout you mean`);
    console.error("[specify]   and run that checkout's own copy of the script.");
    process.exit(1);
  }
}
process.chdir(root);

const currentBranch = must(["git", "rev-parse", "--abbrev-ref", "HEAD"], "pipe");
console.error(`[specify] Opening a PR from ${root} (branch ${currentBranch})`);
if (currentBranch === baseBranch) {
  console.error(`[specify] Error: refuse to open a PR from ${baseBranch} into itself`);
  process.exit(1);
}

// Directory derived from the branch; only source_issue is read from feature.json.
const feature = resolveFeature(root);
const featureDir = feature?.directory ?? "";
const sourceIssue = feature?.sourceIssue ?? "";
const hasIssue = /^[0-9]+$/.test(sourceIssue);

// Linked at creation but source_issue unrecoverable now: refuse a PR that closes nothing (issue #78).
if (!hasIssue) {
  const sidecar = sourceIssueSidecar(root);
  const saved = sidecar !== null && (stat(sidecar)?.size ?? 0) > 0 ? (readText(sidecar) ?? "").replace(/\n+$/, "") : "";
  if (saved) {
    console.error(`[specify] Error: this worktree was linked to issue #${saved} at creation,`);
    console.error("[specify]   but .specify/feature.json no longer carries source_issue and it could not");
    console.error("[specify]   be recovered. Refusing to open a PR that closes nothing.");
    process.exit(1);
  }
}

let title = titleArg;
if (!title && featureDir) {
  const spec = readText(`${root}/${featureDir}/spec.md`);
  const h1 = spec?.split("\n").find((l) => /^#\s*Feature Specification:/.test(l));
  if (h1) title = h1.replace(/^#\s*Feature Specification:\s*/, "");
}
title ||= currentBranch;
// Prefix, not a trailing `(#N)`: GitHub appends `(#<pr>)` on squash. Never double-prefix.
if (hasIssue && !new RegExp(`^#${sourceIssue}([^0-9]|$)`).test(title)) title = `#${sourceIssue}: ${title}`;

let body = bodyArg ?? (featureDir
  ? `Spec: \`${featureDir}/spec.md\`\n\nSee plan, tasks, and quickstart under \`${featureDir}/\`.`
  : `See branch \`${currentBranch}\`.`);
// A supplied body keeps the linkage (issue #78) unless text GitHub would act on
// already closes this issue: not a fenced block, an HTML comment or inline code.
function closesIssue(text: string): boolean {
  let fenced = false;
  const prose = text
    .split("\n")
    .filter((l) => {
      const fence = /^\s*(```|~~~)/.test(l);
      if (fence) fenced = !fenced;
      return !fence && !fenced;
    })
    .join("\n")
    .replace(/<!--[\s\S]*?(-->|$)/g, "")
    .replace(/`[^`\n]*`/g, "");
  return new RegExp(`\\b(close[sd]?|fix(e[sd])?|resolve[sd]?):?\\s+#${sourceIssue}\\b`, "i").test(prose);
}
if (hasIssue && !closesIssue(body)) body += `\n\nCloses #${sourceIssue}`;

const configText = readText(`${root}/.specify/extensions/git/git-config.yml`);
// One scalar from git-config.yml, whitespace-stripped and lowercased; "" when absent.
function configScalar(key: string): string {
  const line = configText?.split("\n").find((l) => new RegExp(`^\\s*${key}:`).test(l));
  return line ? line.replace(new RegExp(`^\\s*${key}:\\s*`), "").replace(/\s/g, "").toLowerCase() : "";
}
const squash = configScalar("squash_before_pr") === "true";
const copyLabels = configScalar("pr_copy_labels") !== "false";

// Labels go on after the PR exists: `gh pr create --label` rejects the whole
// create over one unknown label. autopilot:* is picker run-state, not a description.
function syncPrLabels(pr: string): void {
  if (!copyLabels || !hasIssue) return;
  const labels = gh("issue", "view", sourceIssue, "--json", "labels", "-q", ".labels[].name")
    .out.split("\n")
    .filter((l) => l && !l.startsWith("autopilot:"));
  if (labels.length === 0) return;
  const r = gh("pr", "edit", pr, ...labels.flatMap((l) => ["--add-label", l]));
  if (r.ok) console.error(`[specify] Copied ${labels.length} label(s) from #${sourceIssue} to the PR`);
  else console.error(`[specify] Warning: could not copy labels from #${sourceIssue}: ${r.both}`);
}

// Provenance footer, read from the environment (never agent-supplied); off with pr_session_footer: false.
const sessionId = process.env.CLAUDE_CODE_SESSION_ID ?? "";
if (configScalar("pr_session_footer") !== "false" && sessionId) {
  let who = git("config", "user.name").out;
  const email = git("config", "user.email").out;
  if (email) who = `${who ? `${who} ` : ""}<${email}>`;
  body += `\n\n---\n\n<!-- speckit:agent-session -->\n**Agent session** — resume this work locally:\n\n\`\`\`\nclaude --resume ${sessionId}\n\`\`\`\n`;
  if (who) body += `\n- Author: ${who}`;
  const bridge = process.env.CLAUDE_CODE_BRIDGE_SESSION_ID ?? "";
  if (bridge) body += `\n- Web: https://claude.ai/code/${bridge}`;
}

// origin/<base> freshly fetched, the local branch only without a remote copy:
// a local base behind origin puts the base's own commits into the squash (issue #124).
const { ref: baseRef, fetchFailed } = resolveBaseRef(root, baseBranch, true);
if (fetchFailed) console.error(`[specify] Warning: could not fetch ${baseBranch} from origin; ${baseRef ?? baseBranch} may be stale`);

// Where this branch's own work starts: of the fork points from origin's base and
// the local one, the later. origin's wins when the local base is behind; the
// local one wins when it carries commits origin lacks (unpushed, or origin is a
// stale fork), which are the base's work and not this feature's.
const forkFrom = (ref: string) => {
  const r = git("merge-base", "HEAD", ref);
  return r.ok ? r.out : "";
};
const isAncestor = (a: string, b: string) => git("merge-base", "--is-ancestor", a, b).ok;
let mergeBase = baseRef ? forkFrom(baseRef) : "";
{
  const localRef = `refs/heads/${baseBranch.replace(/^origin\//, "")}`;
  const localFork = git("rev-parse", "--verify", "--quiet", localRef).ok ? forkFrom(localRef) : "";
  if (!mergeBase || (localFork && isAncestor(mergeBase, localFork))) mergeBase = localFork || mergeBase;
  else if (localFork && !isAncestor(localFork, mergeBase)) {
    console.error(`[specify] Warning: local ${baseBranch} has diverged from ${baseRef}; using ${baseRef} as the base`);
  }
}

// (a) Working tree: the shared handler (issues #55, #62).
Bun.spawnSync([process.execPath, `${import.meta.dir}/scrub-commit-exclude.ts`, "--repo", root], { stdout: "inherit", stderr: "inherit" });

// (b) History: an excluded path committed on the branch is reset to the fork
// point (not the base's tip: the PR diff is three-dot, so a rebuild the base took
// since would itself show up), removed from the index first so branch-ADDED files go too.
{
  let resetAny = false;
  for (const ex of commitExcludes(root)) {
    if (mergeBase && !git("diff", "--quiet", mergeBase, "HEAD", "--", ex).ok) {
      console.error(`[specify] Excluded artifact diverges from ${baseBranch}; resetting: ${ex}`);
      git("rm", "-rq", "--cached", "--ignore-unmatch", "--", ex);
      git("checkout", mergeBase, "--", ex);
      resetAny = true;
    }
  }
  if (resetAny && !git("diff", "--cached", "--quiet").ok) {
    if (!git("commit", "-q", "-m", `chore: reset excluded generated artifacts to ${baseBranch}`).ok) {
      console.error("[specify] Warning: could not commit the artifact reset");
    }
  }
}

if (squash) {
  if (!mergeBase) {
    console.error(`[specify] Error: cannot compute merge-base with ${baseBranch}; aborting squash`);
    process.exit(1);
  }
  const count = Number(git("rev-list", "--count", `${mergeBase}..HEAD`).out) || 0;
  if (count > 1) {
    if (!git("diff-index", "--quiet", "HEAD").ok || !git("diff", "--cached", "--quiet").ok) {
      console.error("[specify] Error: working tree has uncommitted changes; commit or stash before squashing");
      process.exit(1);
    }
    console.error(`[specify] Squashing ${count} commits into one...`);
    let squashBody = git("log", "--reverse", "--format=- %s", `${mergeBase}..HEAD`).out;
    if (hasIssue) squashBody += `\n\nCloses #${sourceIssue}`;
    must(["git", "reset", "--soft", mergeBase]);
    must(["git", "commit", "-q", "-m", title, "-m", squashBody]);
  } else if (count === 0) {
    console.error(`[specify] Warning: no commits between ${baseBranch} and HEAD; nothing to squash`);
  }
}

// Push (force-with-lease only when we squashed an already-pushed branch).
if (!git("ls-remote", "--exit-code", "--heads", "origin", currentBranch).ok) {
  console.error(`[specify] Pushing ${currentBranch} to origin...`);
  must(["git", "push", "-u", "origin", currentBranch], "ignore");
} else if (squash) {
  console.error(`[specify] Force-pushing squashed ${currentBranch} to origin...`);
  must(["git", "push", "--force-with-lease", "origin", currentBranch], "ignore");
}

if (gh("pr", "view", currentBranch).ok) {
  const url = gh("pr", "view", currentBranch, "--json", "url", "-q", ".url").out;
  if (draft && gh("pr", "view", currentBranch, "--json", "isDraft", "-q", ".isDraft").out === "false") {
    console.error(`[specify] Warning: existing PR is not a draft; convert it with \`gh pr ready ${url} --undo\``);
  }
  // Only what was asked for: a generated title/body never overwrites an existing PR's.
  if (titleArg || bodyArg !== null) {
    const edit = ["gh", "pr", "edit", currentBranch];
    if (titleArg) edit.push("--title", title);
    if (bodyArg !== null) edit.push("--body", body);
    const r = run(edit);
    if (!r.ok) {
      console.error(`[specify] Error: could not update the existing PR ${url}: ${r.both}`);
      process.exit(1);
    }
    console.error(`[specify] Updated the existing PR's ${[titleArg && "title", bodyArg !== null && "body"].filter(Boolean).join(" and ")}`);
  }
  syncPrLabels(currentBranch);
  console.error(`[OK] PR already exists: ${url}`);
  process.exit(0);
}

const args = ["gh", "pr", "create", "--base", baseBranch, "--head", currentBranch, "--title", title, "--body", body];
if (draft) args.push("--draft");
const url = must(args, "pipe");
syncPrLabels(currentBranch);
console.error(draft ? `[OK] Draft PR created: ${url}` : `[OK] PR created: ${url}`);
