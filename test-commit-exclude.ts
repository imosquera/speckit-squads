#!/usr/bin/env bun
// Checks the git extension's one handler for `commit_exclude` churn
// (scrub-commit-exclude.ts), its callers clean.ts and create-pr.ts, and auto-commit.ts,
// which holds excluded paths and untracked Xcode build/user state out of its commit
// without scrubbing (issue #109). create-pr.ts runs against a local bare origin and a stubbed gh;
// nothing leaves the machine. Also create-pr.ts's root, base and --title/--body-file (issue #124).
// Usage: bun test-commit-exclude.ts
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { writeFeatureJson } from "./extensions/git/scripts/ts/git-common.ts";

const ROOT = import.meta.dir;
const SRC = join(ROOT, "extensions/git/scripts/ts");
const TMP = mkdtempSync(join(tmpdir(), "commit-exclude-"));
let fail = 0;

function check(what: string, desc: string, want: string | number | boolean, got: string | number | boolean | undefined): void {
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
  return Bun.spawnSync(["git", "-C", r, ...args], { stdout: "pipe", stderr: "ignore" }).stdout.toString().replace(/\n+$/, "");
}
const read = (p: string) => readFileSync(p, "utf8").replace(/\n+$/, "");
const write = (p: string, s: string) => writeFileSync(p, `${s}\n`);
const EXT = ".specify/extensions/git";

// A consumer-shaped repo: the extension under .specify/extensions/git/, graphify-out/ tracked and excluded.
function makeRepo(r: string, excl = "  - graphify-out", extra = "auto_commit:\n  default: false\n"): string {
  mkdirSync(`${r}/${EXT}/scripts`, { recursive: true });
  cpSync(SRC, `${r}/${EXT}/scripts/ts`, { recursive: true });
  writeFileSync(`${r}/${EXT}/git-config.yml`, `squash_before_pr: true\ncommit_exclude:\n${excl}\n\n${extra}`);
  git(r, "init", "-q", "-b", "main");
  git(r, "config", "user.email", "t@t");
  git(r, "config", "user.name", "t");
  mkdirSync(`${r}/graphify-out`);
  write(`${r}/graphify-out/graph.json`, '{"nodes":[]}');
  write(`${r}/app.txt`, "source");
  git(r, "add", "-A");
  git(r, "commit", "-qm", "base");
  return r;
}
function runIn(cwd: string, cmd: string[], env: Record<string, string | undefined> = {}): { out: string; rc: number } {
  const p = Bun.spawnSync(cmd, { cwd, stdout: "pipe", stderr: "pipe", env: { ...process.env, ...env } });
  return { out: (p.stdout.toString() + p.stderr.toString()).replace(/\n+$/, ""), rc: p.exitCode ?? -1 };
}
const scrub = (r: string, ...args: string[]) => runIn(r, ["bun", `${r}/${EXT}/scripts/ts/scrub-commit-exclude.ts`, "--repo", r, ...args]);

try {
  console.log("1. a modified excluded path is restored to HEAD; real work is untouched");
  let R = makeRepo(`${TMP}/r1`);
  write(`${R}/graphify-out/graph.json`, '{"nodes":[1,2,3]}');
  write(`${R}/app.txt`, "edited");
  let s = scrub(R);
  check("scrub", "exit code", 0, s.rc);
  contains("scrub", "graphify-out", s.out);
  check("graph", "restored", '{"nodes":[]}', read(`${R}/graphify-out/graph.json`));
  check("work", "preserved", "edited", read(`${R}/app.txt`));

  console.log("2. untracked output under an excluded path is removed");
  R = makeRepo(`${TMP}/r2`);
  mkdirSync(`${R}/graphify-out/2026-09-10`);
  write(`${R}/graphify-out/2026-09-10/cost.json`, '{"cost":1}');
  scrub(R);
  check("untracked", "removed", false, existsSync(`${R}/graphify-out/2026-09-10/cost.json`));

  console.log("3. a STAGED excluded path is unstaged, not committed");
  R = makeRepo(`${TMP}/r3`);
  write(`${R}/graphify-out/graph.json`, '{"nodes":[9]}');
  write(`${R}/app.txt`, "edited");
  git(R, "add", "-A");
  scrub(R);
  check("staged", "index carries no excluded path", "", git(R, "diff", "--cached", "--name-only", "--", "graphify-out"));
  check("staged", "real work still staged", "app.txt", git(R, "diff", "--cached", "--name-only", "--", "app.txt"));

  console.log("4. auto-commit leaves excluded paths on disk and out of the commit (issue #109)");
  R = makeRepo(`${TMP}/r4`, "  - graphify-out", "auto_commit:\n  default: true\n");
  write(`${R}/graphify-out/graph.json`, '{"nodes":[7]}');
  write(`${R}/graphify-out/new.json`, '{"cost":1}');
  write(`${R}/app.txt`, "edited");
  git(R, "add", "-A"); // already staged by the flow
  runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_plan"]);
  check("auto-commit", "modified graph survives", '{"nodes":[7]}', read(`${R}/graphify-out/graph.json`));
  check("auto-commit", "untracked graph output survives", '{"cost":1}', read(`${R}/graphify-out/new.json`));
  check("auto-commit", "real work committed", "app.txt", git(R, "show", "--name-only", "--pretty=", "HEAD", "--", "app.txt"));
  check("auto-commit", "commit carries no excluded path", "", git(R, "show", "--name-only", "--pretty=", "HEAD", "--", "graphify-out"));

  console.log("5. an empty commit_exclude list is a silent no-op");
  R = makeRepo(`${TMP}/r5`, "  []");
  writeFileSync(`${R}/${EXT}/git-config.yml`, "commit_exclude: []\nauto_commit:\n  default: false\n");
  write(`${R}/graphify-out/graph.json`, '{"nodes":[4]}');
  s = scrub(R);
  check("empty-list", "exit code", 0, s.rc);
  check("empty-list", "no output", "", s.out);
  check("empty-list", "leaves the tree alone", '{"nodes":[4]}', read(`${R}/graphify-out/graph.json`));

  console.log("6. a clean tree scrubs nothing and still exits 0");
  R = makeRepo(`${TMP}/r6`);
  s = scrub(R);
  check("clean-tree", "exit code", 0, s.rc);
  contains("clean-tree", "nothing to scrub", s.out);

  console.log("7. --require-clean flags dirt OUTSIDE the excluded paths only");
  R = makeRepo(`${TMP}/r7`);
  write(`${R}/graphify-out/graph.json`, '{"nodes":[5]}');
  check("require-clean", "excluded-only dirt exits 0", 0, scrub(R, "--require-clean").rc);
  write(`${R}/app.txt`, "edited");
  s = scrub(R, "--require-clean");
  check("require-clean", "real dirt exits 2", 2, s.rc);
  contains("require-clean", "app.txt", s.out);

  console.log("8. a rebuild in flight is waited for, not raced (issue #55)");
  R = makeRepo(`${TMP}/r8`);
  write(`${R}/graphify-out/.rebuild.lock`, "");
  write(`${R}/graphify-out/graph.json`, '{"nodes":[6]}');
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/scrub-commit-exclude.ts`, "--repo", R], { SPECKIT_SCRUB_LOCK_TIMEOUT: "2" });
  contains("lock", "Waiting for a rebuild in flight", s.out);
  contains("lock", "scrubbing anyway", s.out);
  check("lock", "still scrubs after the timeout", '{"nodes":[]}', read(`${R}/graphify-out/graph.json`));

  console.log("9. create-pr and clean reach the one handler; auto-commit does not (issue #109)");
  check("auto-commit.ts", "does not scrub", false, read(join(SRC, "auto-commit.ts")).includes("scrub-commit-exclude.ts"));
  for (const f of ["create-pr.ts", "clean.ts"]) {
    check(f, "calls scrub-commit-exclude.ts", true, read(join(SRC, f)).includes("scrub-commit-exclude.ts"));
  }
  check("extension.yml", "declares scripts/ts/scrub-commit-exclude.ts", true, read(join(ROOT, "extensions/git/extension.yml")).includes("scripts/ts/scrub-commit-exclude.ts"));

  console.log("10. a NEWLY ADDED excluded file is left neither staged nor on disk");
  R = makeRepo(`${TMP}/r10`);
  mkdirSync(`${R}/graphify-out/2026-09-10`);
  write(`${R}/graphify-out/2026-09-10/cost.json`, '{"cost":1}');
  write(`${R}/app.txt`, "edited");
  git(R, "add", "-A");
  scrub(R);
  check("new-addition", "index carries no excluded path", "", git(R, "diff", "--cached", "--name-only", "--", "graphify-out"));
  check("new-addition", "nothing left untracked", "", git(R, "ls-files", "--others", "--exclude-standard", "--", "graphify-out"));
  check("new-addition", "removed from disk", false, existsSync(`${R}/graphify-out/2026-09-10/cost.json`));
  check("new-addition", "real work still staged", "app.txt", git(R, "diff", "--cached", "--name-only", "--", "app.txt"));

  console.log("11. auto-commit enabled: commits real work, holds out excluded paths, appends Closes #N");
  R = makeRepo(`${TMP}/r11`, "  - graphify-out", "auto_commit:\n  default: true\n");
  writeFeatureJson(R, "7");
  git(R, "add", "-A");
  git(R, "commit", "-qm", "link");
  write(`${R}/app.txt`, "edited");
  git(R, "add", "app.txt");
  write(`${R}/graphify-out/graph.json`, '{"nodes":[8]}');
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_plan"]);
  check("auto-commit-on", "exit code", 0, s.rc);
  check("auto-commit-on", "message", "[Spec Kit] Auto-commit after plan\n\nCloses #7", git(R, "log", "-1", "--pretty=%B"));
  check("auto-commit-on", "commit touches only app.txt", "app.txt", git(R, "show", "--name-only", "--pretty=", "HEAD"));

  console.log("11b. auto-commit disabled: says so on stderr, commits nothing (issue #122)");
  R = makeRepo(`${TMP}/r11b`);
  write(`${R}/app.txt`, "edited");
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_specify"]);
  check("auto-commit-off", "exit code", 0, s.rc);
  contains("auto-commit-off", "auto-commit disabled for after_specify; nothing committed", s.out);
  check("auto-commit-off", "nothing committed", "base", git(R, "log", "-1", "--pretty=%s"));
  rmSync(`${R}/${EXT}/git-config.yml`);
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_specify"]);
  check("auto-commit-no-config", "exit code", 0, s.rc);
  contains("auto-commit-no-config", "auto-commit disabled for after_specify (no git-config.yml)", s.out);

  console.log("12. create-pr --draft: draft, #N title, Closes #N, labels copied minus autopilot:*, excluded history reset");
  R = makeRepo(`${TMP}/r12`);
  const bare = `${TMP}/r12-origin.git`;
  Bun.spawnSync(["git", "init", "-q", "--bare", "-b", "main", bare]);
  git(R, "remote", "add", "origin", bare);
  git(R, "push", "-q", "origin", "main");
  git(R, "checkout", "-qb", "042-demo");
  mkdirSync(`${R}/specs/042-demo`, { recursive: true });
  write(`${R}/specs/042-demo/spec.md`, "# Feature Specification: Demo thing\n\nbody");
  writeFeatureJson(R, "7");
  write(`${R}/graphify-out/graph.json`, '{"nodes":["branch"]}');
  git(R, "add", "-A");
  git(R, "commit", "-qm", "spec and a stray graph");
  write(`${R}/app.txt`, "feature");
  git(R, "commit", "-qam", "work");

  // Stub gh: logs argv as JSON lines; no PR exists yet; issue #7 has three labels.
  const bin = `${TMP}/bin`;
  const log = `${TMP}/gh.log`;
  mkdirSync(bin);
  writeFileSync(
    `${bin}/gh`,
    `#!/usr/bin/env bun
const a = process.argv.slice(2);
require("node:fs").appendFileSync(${JSON.stringify(log)}, JSON.stringify(a) + "\\n");
const k = a.slice(0, 2).join(" ");
if (k === "pr view") {
  if (!process.env.GH_STUB_PR_EXISTS) process.exit(1);
  console.log("https://example.test/pull/1");
}
if (k === "pr edit" && process.env.GH_STUB_EDIT_FAILS) process.exit(1);
if (k === "pr create") console.log("https://example.test/pull/1");
if (k === "issue view") console.log("p1\\nautopilot:claimed\\nfeature");
`,
    { mode: 0o755 },
  );
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/create-pr.ts`, "--draft"], {
    PATH: `${bin}:${process.env.PATH}`,
    CLAUDE_CODE_SESSION_ID: "",
    CLAUDE_CODE_BRIDGE_SESSION_ID: "",
  });
  check("create-pr", "exit code", 0, s.rc);
  contains("create-pr", "[OK] Draft PR created: https://example.test/pull/1", s.out);
  const calls = read(log)
    .split("\n")
    .map((l) => JSON.parse(l) as string[]);
  const create = calls.find((c) => c[0] === "pr" && c[1] === "create") ?? [];
  const flag = (f: string) => create[create.indexOf(f) + 1] ?? "";
  check("create-pr", "--draft passed", true, create.includes("--draft"));
  check("create-pr", "title", "#7: Demo thing", flag("--title"));
  check("create-pr", "base", "main", flag("--base"));
  contains("create-pr body", "Closes #7", flag("--body"));
  const edit = calls.find((c) => c[0] === "pr" && c[1] === "edit") ?? [];
  check("create-pr", "labels copied", '["pr","edit","042-demo","--add-label","p1","--add-label","feature"]', JSON.stringify(edit));
  check("create-pr", "pushed to the bare origin as one squashed commit", "1", git(bare, "rev-list", "--count", "main..042-demo"));
  check("create-pr", "excluded path carries no branch change", "", git(bare, "diff", "--name-only", "main", "042-demo", "--", "graphify-out"));
  contains("create-pr squash", "Closes #7", git(bare, "log", "-1", "--pretty=%B", "042-demo"));

  console.log("13. auto-commit never commits Xcode build output or per-user state, even with no .gitignore");
  R = makeRepo(`${TMP}/r13`, "  []", "auto_commit:\n  default: true\n");
  mkdirSync(`${R}/Pods`);
  write(`${R}/Pods/Manifest.lock`, "committed by this team");
  git(R, "add", "-A");
  git(R, "commit", "-qm", "commit Pods/");
  const junk = [
    "DerivedData/App/Build/Intermediates.noindex/x.o",
    "DerivedData/App/Build/Products/Release-iphoneos/App.app/Info.plist",
    ".build/checkouts/Kit/Package.swift",
    "App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist",
    "App.xcodeproj/project.xcworkspace/xcuserdata/me.xcuserdatad/UserInterfaceState.xcuserstate",
    ".swiftpm/xcode/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist",
    "TestResults/Run 1.xcresult/Info.plist",
    "Stray.xcuserstate",
  ];
  for (const f of junk) {
    mkdirSync(join(R, f, ".."), { recursive: true });
    write(join(R, f), "generated");
  }
  write(`${R}/Pods/Manifest.lock`, "bumped"); // tracked: the team's convention, still committed
  write(`${R}/app.txt`, "edited");
  git(R, "add", "--", "DerivedData"); // an agent already staged some of it
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_implement"]);
  check("xcode", "exit code", 0, s.rc);
  contains("xcode", "Held out Xcode build/user state", s.out);
  const committed = git(R, "show", "--name-only", "--pretty=", "HEAD").split("\n").sort().join(",");
  check("xcode", "commit carries only real work and tracked Pods/", "Pods/Manifest.lock,app.txt", committed);
  check("xcode", "build output left on disk", "generated", read(`${R}/DerivedData/App/Build/Intermediates.noindex/x.o`));
  check("xcode", "nothing staged afterwards", "", git(R, "diff", "--cached", "--name-only"));

  console.log("14. only Xcode artifacts changed -> nothing to commit, exit 0");
  s = runIn(R, ["bun", `${R}/${EXT}/scripts/ts/auto-commit.ts`, "after_implement"]);
  check("xcode-only", "exit code", 0, s.rc);
  contains("xcode-only", "Nothing to commit after after_implement", s.out);

  // Issue #124. Each run starts from an empty gh log and returns the calls it made.
  const ghEnv = { PATH: `${bin}:${process.env.PATH}`, CLAUDE_CODE_SESSION_ID: "", CLAUDE_CODE_BRIDGE_SESSION_ID: "" };
  const createPr = (cwd: string, script: string, args: string[], env: Record<string, string> = {}) => {
    rmSync(log, { force: true });
    const r = runIn(cwd, ["bun", `${script}/${EXT}/scripts/ts/create-pr.ts`, ...args], { ...ghEnv, ...env });
    const made = existsSync(log) ? read(log).split("\n").map((l) => JSON.parse(l) as string[]) : [];
    const call = (verb: string) => made.find((c) => c[0] === "pr" && c[1] === verb) ?? [];
    const arg = (verb: string, f: string) => (call(verb).includes(f) ? (call(verb)[call(verb).indexOf(f) + 1] ?? "") : "");
    return { ...r, call, arg };
  };
  const withOrigin = (name: string): [string, string] => {
    const r = makeRepo(`${TMP}/${name}`);
    const o = `${TMP}/${name}-origin.git`;
    Bun.spawnSync(["git", "init", "-q", "--bare", "-b", "main", o]);
    git(r, "remote", "add", "origin", o);
    git(r, "push", "-q", "origin", "main");
    return [r, o];
  };
  // Someone else lands a commit on origin's main; the test repo's origin/main does not move.
  const landUpstream = (o: string, file: string, text: string) => {
    const c = `${o}.clone`;
    Bun.spawnSync(["git", "clone", "-q", o, c]);
    git(c, "config", "user.email", "u@u");
    git(c, "config", "user.name", "u");
    write(`${c}/${file}`, text);
    git(c, "add", "-A");
    git(c, "commit", "-qm", "upstream");
    git(c, "push", "-q", "origin", "main");
  };

  console.log("15. create-pr from a feature worktree, through the MAIN checkout's script path (issue #124)");
  let [M, O] = withOrigin("r15");
  const W = `${TMP}/r15-wt`;
  git(M, "worktree", "add", "-q", "-b", "043-wt", W, "main");
  writeFeatureJson(W, "9");
  write(`${W}/app.txt`, "from the worktree");
  git(W, "add", "-A");
  git(W, "commit", "-qm", "work");
  let p = createPr(W, M, []);
  check("worktree", "exit code", 0, p.rc);
  contains("worktree", "(branch 043-wt)", p.out);
  check("worktree", "head is the worktree's branch, not main", "043-wt", p.arg("create", "--head"));
  check("worktree", "title from the worktree's own linkage", "#9: 043-wt", p.arg("create", "--title"));
  check("worktree", "worktree branch pushed", "from the worktree", git(O, "show", "043-wt:app.txt"));
  check("worktree", "main checkout still on main", "main", git(M, "rev-parse", "--abbrev-ref", "HEAD"));

  console.log("16. a stale local base: the squash is cut at origin/<base>, not at the local branch");
  [M, O] = withOrigin("r16");
  landUpstream(O, "upstream.txt", "landed on origin after local main was last pulled");
  git(M, "checkout", "-qb", "044-stale");
  git(M, "pull", "-q", "--ff-only", O, "main"); // by URL: the branch has the commit, origin/main does not move
  write(`${M}/app.txt`, "one");
  git(M, "commit", "-qam", "one");
  write(`${M}/app.txt`, "two");
  git(M, "commit", "-qam", "two");
  check("stale-base", "local main is behind the branch", "3", git(M, "rev-list", "--count", "main..HEAD"));
  check("stale-base", "origin/main is stale too until the script fetches", git(M, "rev-parse", "main"), git(M, "rev-parse", "origin/main"));
  p = createPr(M, M, []);
  check("stale-base", "exit code", 0, p.rc);
  check("stale-base", "squashed commit sits on origin's main", git(O, "rev-parse", "main"), git(O, "rev-parse", "044-stale~1"));
  check("stale-base", "PR diff carries only the feature's file", "app.txt", git(O, "diff", "--name-only", "main...044-stale"));
  check("stale-base", "squash lists only the feature's commits", "044-stale\n\n- one\n- two", git(O, "log", "-1", "--pretty=%B", "044-stale"));

  console.log("17. --title / --body-file on create: both used, Closes #N and the session footer kept");
  [M, O] = withOrigin("r17");
  git(M, "checkout", "-qb", "045-flags");
  writeFeatureJson(M, "7");
  write(`${M}/app.txt`, "flags");
  git(M, "add", "-A");
  git(M, "commit", "-qm", "work");
  write(`${M}/app.txt`, "more flags");
  git(M, "commit", "-qam", "more work");
  write(`${TMP}/body.md`, "## What changed\n\nA hand-written body.");
  p = createPr(M, M, ["--title", "Custom title", "--body-file", `${TMP}/missing.md`]);
  check("body-file missing", "exit code", 1, p.rc);
  contains("body-file missing", "cannot read --body-file", p.out);
  check("body-file missing", "gh never called", "[]", JSON.stringify(p.call("create")));
  check("body-file missing", "nothing pushed", "", git(O, "branch", "--list", "045-flags"));
  p = createPr(M, M, ["--title"]);
  check("title without a value", "exit code", 1, p.rc);
  p = createPr(M, M, ["--title", "--draft"]);
  check("title swallowing a flag", "exit code", 1, p.rc);
  contains("title swallowing a flag", "--title needs a value", p.out);
  write(`${TMP}/blank.md`, "  ");
  p = createPr(M, M, ["--body-file", `${TMP}/blank.md`]);
  check("body-file empty", "exit code", 1, p.rc);
  check("body-file empty", "nothing pushed", "", git(O, "branch", "--list", "045-flags"));
  p = createPr(M, M, ["--title", "Custom title", "--body-file", `${TMP}/body.md`], { CLAUDE_CODE_SESSION_ID: "sess-1" });
  check("flags", "exit code", 0, p.rc);
  check("flags", "title overrides the default, #N prefix kept", "#7: Custom title", p.arg("create", "--title"));
  check("flags", "body starts with the file", true, p.arg("create", "--body").startsWith("## What changed\n\nA hand-written body.\n\nCloses #7"));
  check("flags", "generated description replaced", false, p.arg("create", "--body").includes("See branch"));
  contains("flags body", "claude --resume sess-1", p.arg("create", "--body"));
  check("flags", "squash commit subject is the --title", "#7: Custom title", git(O, "log", "-1", "--pretty=%s", "045-flags"));

  console.log("18. --title / --body-file on a PR that already exists: edited, not recreated");
  write(`${TMP}/body.md`, "Rewritten. Fixes #7");
  p = createPr(M, M, ["--title", "#7: Second title", "--body-file", `${TMP}/body.md`], { GH_STUB_PR_EXISTS: "1" });
  check("exists", "exit code", 0, p.rc);
  check("exists", "no second create", "[]", JSON.stringify(p.call("create")));
  check("exists", "edited with exactly the title and body", '["pr","edit","045-flags","--title","#7: Second title","--body","Rewritten. Fixes #7"]', JSON.stringify(p.call("edit")));
  contains("exists", "[OK] PR already exists: https://example.test/pull/1", p.out);
  p = createPr(M, M, ["--title", "Third"], { GH_STUB_PR_EXISTS: "1" });
  check("exists", "title alone leaves the body alone", '["pr","edit","045-flags","--title","#7: Third"]', JSON.stringify(p.call("edit")));
  p = createPr(M, M, [], { GH_STUB_PR_EXISTS: "1" });
  check("exists", "no flags: only the label copy edits the PR", '["pr","edit","045-flags","--add-label","p1","--add-label","feature"]', JSON.stringify(p.call("edit")));
  const inert = "Fixes #70\n\n```\nCloses #7\n```\n\nRun `Closes #7` <!-- Closes #7 -->";
  write(`${TMP}/body.md`, inert);
  p = createPr(M, M, ["--body-file", `${TMP}/body.md`], { GH_STUB_PR_EXISTS: "1" });
  check("exists", "another issue, a code fence, inline code and a comment do not count as closing #7", `${inert}\n\nCloses #7`, p.arg("edit", "--body"));
  mkdirSync(`${M}/notes`);
  write(`${M}/notes/body.md`, "From a subdirectory.");
  p = createPr(`${M}/notes`, M, ["--body-file", "body.md"], { GH_STUB_PR_EXISTS: "1" });
  check("exists", "a relative --body-file is read from the caller's cwd", "From a subdirectory.\n\nCloses #7", p.arg("edit", "--body"));
  p = createPr(M, M, ["--title", "Fourth"], { GH_STUB_PR_EXISTS: "1", GH_STUB_EDIT_FAILS: "1" });
  check("exists", "a failed gh pr edit is fatal", 1, p.rc);
  contains("exists", "[specify] Error: could not update the existing PR", p.out);

  console.log("19. a local base AHEAD of origin: its commit stays its own, outside the feature's squash");
  [M, O] = withOrigin("r19");
  write(`${M}/base.txt`, "committed on main, not pushed");
  git(M, "add", "-A");
  git(M, "commit", "-qm", "unpushed base work");
  git(M, "checkout", "-qb", "047-ahead");
  write(`${M}/app.txt`, "one");
  git(M, "commit", "-qam", "one");
  write(`${M}/app.txt`, "two");
  git(M, "commit", "-qam", "two");
  p = createPr(M, M, []);
  check("ahead", "exit code", 0, p.rc);
  check("ahead", "squash holds only the feature's file", "app.txt", git(O, "show", "--name-only", "--pretty=", "047-ahead"));
  check("ahead", "the base's commit survives under it", "unpushed base work", git(O, "log", "-1", "--pretty=%s", "047-ahead~1"));

  console.log("20. origin rebuilt an excluded path after the fork: the reset goes to the fork point, not the base's tip");
  [M, O] = withOrigin("r20");
  git(M, "checkout", "-qb", "048-graph");
  write(`${M}/graphify-out/graph.json`, '{"nodes":["branch"]}');
  git(M, "commit", "-qam", "a stray graph");
  write(`${M}/app.txt`, "feature");
  git(M, "commit", "-qam", "work");
  landUpstream(O, "graphify-out/graph.json", '{"nodes":["rebuilt on main"]}');
  p = createPr(M, M, []);
  check("fork-point reset", "exit code", 0, p.rc);
  check("fork-point reset", "PR diff carries only real work", "app.txt", git(O, "diff", "--name-only", "main...048-graph"));

  console.log("21. script inside a linked worktree, run from another checkout: refused, nothing touched");
  [M, O] = withOrigin("r21");
  git(M, "worktree", "add", "-q", "-b", "061-wt", `${TMP}/r21-wt`, "main");
  git(M, "checkout", "-qb", "060-other");
  write(`${M}/app.txt`, "one");
  git(M, "commit", "-qam", "one");
  write(`${M}/app.txt`, "two");
  git(M, "commit", "-qam", "two");
  git(M, "push", "-q", "origin", "060-other");
  const pushed = git(O, "rev-parse", "060-other");
  p = createPr(M, `${TMP}/r21-wt`, []);
  check("mirror", "exit code", 1, p.rc);
  contains("mirror", "Refusing to guess", p.out);
  check("mirror", "pushed branch not rewritten", pushed, git(O, "rev-parse", "060-other"));
  check("mirror", "local branch not squashed", "2", git(M, "rev-list", "--count", "main..060-other"));
  check("mirror", "gh never called", false, existsSync(log));
  p = createPr(TMP, M, []);
  check("outside a repo", "exit code", 1, p.rc);
  contains("outside a repo", "not inside a git repository", p.out);
} finally {
  rmSync(TMP, { recursive: true, force: true });
}

console.log(fail === 0 ? "commit_exclude check: ok" : "commit_exclude check: FAILED");
process.exit(fail);
