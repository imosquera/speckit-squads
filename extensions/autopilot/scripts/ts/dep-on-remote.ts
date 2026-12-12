#!/usr/bin/env bun
// autopilot extension: dep-on-remote.ts — is another issue's work on the base branch? (issue #143)
//
// A plan that builds on a sibling issue's work may only start once that work is
// merged into the base. Work that exists only in another session's worktree is no
// base: one run polled for an hour, then copied the sibling's uncommitted files into
// its own branch, and the sibling needed a rebase to drop them after both merged.
// Work that is pushed but unmerged is no base either: building on it carries the
// sibling's unreviewed commits into this PR, and the sibling's squash or force-push
// re-creates the same duplicate mess.
//
// Usage: dep-on-remote.ts <D>   (D = the issue whose work this run builds on)
// Prints one line:
//   exit 0  MERGED: #D PR #P merged into <base>          — go on, from a fresh origin/<base>
//   exit 1  PENDING: #D waiting on #D's PR #P to merge   — park
//           PENDING: #D #D's branch <b> pushed, no PR     — park
//           NOT_ON_REMOTE: #D blocked on #D: not on the remote … — park
//   exit 2  UNKNOWN: #D <why>   — a lookup failed; never read as MERGED
//   exit 64 usage error
//
// Read-only. The park, if any, belongs to the caller via `park-issue.ts`.
//
// A PR is #D's work only when GitHub links it to the issue
// (`closedByPullRequestsReferences`: a closing keyword or a manual link). A PR
// that merely mentions `#D` is not, so no free-text search is involved. A branch
// is #D's when a `/`-delimited segment of its name starts with `D-` or the
// zero-padded `DDD-` (preflight-issues.ts `locate()`'s rule; that module runs
// `main()` on import, so the rule is restated here).

/** How many linked PRs one query reads; a full page with nothing merged or open is UNKNOWN. */
export const LINK_CAP = 50;

export type LinkedPr = {
  number: number;
  state: string;
  headRefName: string;
  baseRefName: string;
  isCrossRepository: boolean;
};
export type Links = { defaultBranch: string; prs: LinkedPr[]; truncated: boolean };

/** Does branch `name` (`refs/heads/` already stripped) belong to issue `d`? */
export function branchMatches(d: number, name: string): boolean {
  const pad = String(d).padStart(3, "0");
  return new RegExp(`(?:^|/)(?:${d}|${pad})-`).test(name);
}

/**
 * The whole decision, pure so the selftest can drive it.
 * `links`: the issue's linked PRs, or null when the GraphQL lookup failed.
 * `branches`: origin's head names, or null when `git ls-remote` failed.
 */
export function decide(d: number, links: Links | null, branches: string[] | null): string {
  if (links === null) return `UNKNOWN: #${d} could not read the PRs linked to #${d} (gh api graphql failed)`;
  const st = (p: LinkedPr) => p.state.toUpperCase();
  const merged = links.prs.find((p) => st(p) === "MERGED" && p.baseRefName === links.defaultBranch);
  if (merged) return `MERGED: #${d} PR #${merged.number} merged into ${links.defaultBranch}`;
  const open = links.prs.find((p) => st(p) === "OPEN");
  if (open) return `PENDING: #${d} waiting on #${d}'s PR #${open.number} to merge`;
  const elsewhere = links.prs.find((p) => st(p) === "MERGED");
  if (elsewhere)
    return `PENDING: #${d} #${d}'s PR #${elsewhere.number} merged into ${elsewhere.baseRefName}, not ${links.defaultBranch}`;
  if (links.truncated)
    return `UNKNOWN: #${d} more than ${LINK_CAP} PRs are linked to #${d} and none of the first ${LINK_CAP} is merged or open`;
  if (branches === null) return `UNKNOWN: #${d} no merged or open PR is linked to #${d}, and git ls-remote origin failed`;
  // A branch left behind by a closed, unmerged PR is abandoned work, not pending work.
  // A fork PR's head name lives in another repository, so it says nothing about ours.
  const abandoned = new Set(links.prs.filter((p) => st(p) === "CLOSED" && !p.isCrossRepository).map((p) => p.headRefName));
  const branch = branches.find((b) => branchMatches(d, b) && !abandoned.has(b));
  if (branch) return `PENDING: #${d} #${d}'s branch ${branch} pushed, no PR`;
  return `NOT_ON_REMOTE: #${d} blocked on #${d}: not on the remote (no pushed branch, no open or merged PR)`;
}

export type Io = {
  links(d: number): [number, string];
  lsRemote(): [number, string];
};

/** The GraphQL answer as Links; null on a failed call, an error payload, or a missing issue. */
export function parseLinks([rc, out]: [number, string]): Links | null {
  if (rc !== 0) return null;
  try {
    const repo = JSON.parse(out)?.data?.repository;
    const refs = repo?.issue?.closedByPullRequestsReferences;
    const defaultBranch = repo?.defaultBranchRef?.name;
    if (typeof defaultBranch !== "string" || !Array.isArray(refs?.nodes)) return null;
    const ok = (p: unknown): p is LinkedPr => {
      const q = p as LinkedPr;
      return !!q && typeof q.number === "number" && typeof q.state === "string" &&
        typeof q.headRefName === "string" && typeof q.baseRefName === "string" &&
        typeof q.isCrossRepository === "boolean";
    };
    if (!refs.nodes.every(ok)) return null;
    return { defaultBranch, prs: refs.nodes, truncated: refs.pageInfo?.hasNextPage === true };
  } catch {
    return null;
  }
}

/** Remote head names from `git ls-remote --heads` output; null on a failed call. */
export function parseLsRemote([rc, out]: [number, string]): string[] | null {
  if (rc !== 0) return null;
  return out.split("\n").flatMap((l) => {
    const ref = l.split("\t")[1]?.trim() ?? "";
    return ref.startsWith("refs/heads/") ? [ref.slice("refs/heads/".length)] : [];
  });
}

export function check(d: number, io: Io): string {
  return decide(d, parseLinks(io.links(d)), parseLsRemote(io.lsRemote()));
}

function run(argv: string[]): [number, string] {
  try {
    const r = Bun.spawnSync(argv, { stdout: "pipe", stderr: "pipe" });
    return [r.exitCode ?? 1, r.stdout.toString()];
  } catch {
    return [1, ""];
  }
}

const QUERY = `query($owner:String!,$repo:String!,$d:Int!){repository(owner:$owner,name:$repo){
  defaultBranchRef{name}
  issue(number:$d){closedByPullRequestsReferences(first:${LINK_CAP},includeClosedPrs:true){
    pageInfo{hasNextPage} nodes{number state headRefName baseRefName isCrossRepository}}}}}`;

const realIo: Io = {
  links: (d) => run(["gh", "api", "graphql", "-F", "owner={owner}", "-F", "repo={repo}",
    "-F", `d=${d}`, "-f", `query=${QUERY}`]),
  lsRemote: () => run(["git", "ls-remote", "--heads", "origin"]),
};

if (import.meta.main) {
  const arg = (process.argv[2] ?? "").replace(/^#/, "");
  if (!/^\d+$/.test(arg) || process.argv.length > 3) {
    console.error("usage: dep-on-remote.ts <issue-number>");
    process.exit(64);
  }
  const verdict = check(Number(arg), realIo);
  console.log(verdict);
  process.exit(verdict.startsWith("MERGED:") ? 0 : verdict.startsWith("UNKNOWN:") ? 2 : 1);
}
