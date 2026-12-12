#!/usr/bin/env bun
// autopilot extension: dep-on-remote.ts — is another issue's work on the remote? (issue #143)
//
// A plan that builds on a sibling issue's work can only take that work from the
// remote. Work that exists only in another session's worktree is not a base: one run
// polled for an hour, then copied the sibling's uncommitted files into its own branch,
// and the sibling needed a rebase to drop them after both merged.
//
// Usage: dep-on-remote.ts <N>   (N = the issue whose work this run depends on)
// Prints one line:
//   exit 0  ON_REMOTE: #N <evidence>       — pushed branch, or an open or merged PR
//   exit 1  NOT_ON_REMOTE: #N <what was checked> — park this run
//   exit 2  UNKNOWN: #N <why>              — a lookup failed; never read as ON_REMOTE
//
// Read-only. The park, if any, belongs to the caller via `park-issue.ts`.
//
// Same matching rules as preflight-issues.ts, which runs `main()` on import and so
// cannot be imported here:
//   * a branch belongs to #N when a `/`-delimited segment of its name starts with
//     `N-` or the zero-padded `NNN-` (`locate()`'s globs);
//   * a PR references #N when its title or body matches `#N\b`, decided locally
//     (`has_open_pr()`): GitHub search tokenizes a bare number, so `401` matches
//     every PR about an HTTP 401. The search only narrows, and a page that comes
//     back full proves nothing about a miss.

export type Pr = { number: number; state: string; title: string; body: string; headRefName: string };

/** How many PRs one search may return before a miss stops meaning anything. */
export const PR_SEARCH_CAP = 100;

/** Does branch `name` (`refs/heads/` already stripped) belong to issue `n`? */
export function branchMatches(n: number, name: string): boolean {
  const pad = String(n).padStart(3, "0");
  return new RegExp(`(?:^|/)(?:${n}|${pad})-`).test(name);
}

/** Does `pr` reference issue `n` (`#N\b` in title/body, or a branch for #N)? */
export function prReferences(n: number, pr: Pr): boolean {
  const ref = new RegExp(`#${n}(?![\\p{L}\\p{N}_])`, "u");
  return ref.test(`${pr.title ?? ""}\n${pr.body ?? ""}`) || branchMatches(n, pr.headRefName ?? "");
}

/**
 * The whole decision, pure so the selftest can drive it.
 * `branches`: remote head names, or null when `git ls-remote` failed.
 * `prs`: the search result, or null when `gh` failed or answered something unparseable.
 */
export function decide(n: number, branches: string[] | null, prs: Pr[] | null): string {
  const branch = branches?.find((b) => branchMatches(n, b));
  if (branch) return `ON_REMOTE: #${n} branch origin/${branch}`;
  const pr = prs?.find((p) => ["OPEN", "MERGED"].includes(p.state.toUpperCase()) && prReferences(n, p));
  if (pr) return `ON_REMOTE: #${n} PR #${pr.number} (${pr.state.toLowerCase()}, ${pr.headRefName})`;
  if (branches === null) return `UNKNOWN: #${n} git ls-remote origin failed, and no open or merged PR references #${n}`;
  if (prs === null) return `UNKNOWN: #${n} no pushed branch, and gh pr list failed`;
  if (prs.length >= PR_SEARCH_CAP) return `UNKNOWN: #${n} no pushed branch, and the PR search came back full (${PR_SEARCH_CAP})`;
  return `NOT_ON_REMOTE: #${n} no pushed branch for #${n} on origin and no open or merged PR references it`;
}

export type Io = {
  lsRemote(): [number, string];
  prList(n: number): [number, string];
};

/** Remote head names from `git ls-remote --heads` output; null on a failed call. */
export function parseLsRemote([rc, out]: [number, string]): string[] | null {
  if (rc !== 0) return null;
  return out.split("\n").flatMap((l) => {
    const ref = l.split("\t")[1]?.trim() ?? "";
    return ref.startsWith("refs/heads/") ? [ref.slice("refs/heads/".length)] : [];
  });
}

/** PRs from `gh pr list --json`; null on a failed call or a payload that is not a list of PRs. */
export function parsePrList([rc, out]: [number, string]): Pr[] | null {
  if (rc !== 0) return null;
  try {
    const v: unknown = out.trim() ? JSON.parse(out) : [];
    if (!Array.isArray(v)) return null;
    if (!v.every((p) => p && typeof p === "object" && typeof (p as Pr).state === "string")) return null;
    return v as Pr[];
  } catch {
    return null;
  }
}

export function check(n: number, io: Io): string {
  return decide(n, parseLsRemote(io.lsRemote()), parsePrList(io.prList(n)));
}

function run(argv: string[]): [number, string] {
  try {
    const r = Bun.spawnSync(argv, { stdout: "pipe", stderr: "pipe" });
    return [r.exitCode ?? 1, r.stdout.toString()];
  } catch {
    return [1, ""];
  }
}

const realIo: Io = {
  lsRemote: () => run(["git", "ls-remote", "--heads", "origin"]),
  prList: (n) => run(["gh", "pr", "list", "--state", "all", "--search", `#${n} in:title,body`,
    "--limit", String(PR_SEARCH_CAP), "--json", "number,state,title,body,headRefName"]),
};

if (import.meta.main) {
  const arg = (process.argv[2] ?? "").replace(/^#/, "");
  if (!/^\d+$/.test(arg) || process.argv.length > 3) {
    console.error("usage: dep-on-remote.ts <issue-number>");
    process.exit(2);
  }
  const verdict = check(Number(arg), realIo);
  console.log(verdict);
  process.exit(verdict.startsWith("ON_REMOTE:") ? 0 : verdict.startsWith("NOT_ON_REMOTE:") ? 1 : 2);
}
