#!/usr/bin/env bun
// Manage the per-repo launchd agent that runs one autopilot pass on an interval.
// Opt-in, macOS only. Usage text is in HELP below.

import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { homedir, type, userInfo } from "node:os";
import { basename, dirname, join } from "node:path";

const HELP = `Manage a launchd agent that runs /speckit-autopilot-run on a fixed interval,
so the backlog drains itself without a human kicking off each pass.

NOT scheduled by default — the user opts in by running \`install\`. One agent per
git repo (labelled by repo), so several projects can each be scheduled
independently. macOS only (launchd).

Subcommands:
  install [--interval-hours N] [--project DIR]   schedule (default N=2, DIR=cwd)
  uninstall [--project DIR]                       unschedule + remove the plist
  status  [--project DIR]                         is it loaded? interval, log tail
  run-now [--project DIR]                          fire one pass immediately
  label   [--project DIR]                          print this repo's launchd label

The interval is configurable: re-run \`install --interval-hours N\` to change it
(the agent is reloaded so the new cadence takes effect right away).
`;

const RUNNER = join(import.meta.dir, "autopilot-run.ts");
const DEFAULT_INTERVAL_HOURS = "2";

function die(msg: string): never {
  process.stderr.write(`error: ${msg}\n`);
  process.exit(1);
}

function run(argv: string[], quiet = false): number {
  return Bun.spawnSync(argv, { stdout: quiet ? "ignore" : "inherit", stderr: quiet ? "ignore" : "inherit" }).exitCode;
}

function requireMacos(): void {
  if (type() !== "Darwin") die(`launchd scheduling is macOS-only (got ${type()}).`);
}

function projectRoot(dir: string): string {
  try {
    const r = Bun.spawnSync(["git", "rev-parse", "--show-toplevel"], { cwd: dir || process.cwd(), stdout: "pipe", stderr: "ignore" });
    const out = r.stdout.toString().replace(/\n+$/, "");
    if (r.exitCode === 0) return out;
  } catch { /* cwd missing */ }
  die(`not inside a git repo: ${dir || process.cwd()}`);
}

// Readable-but-unique slug so two repos with the same basename don't collide.
// autopilot-run.ts imports this so its raw log stays a sibling of the decoded log.
export function slugFor(root: string): string {
  const base = basename(root).replace(/[^A-Za-z0-9._-]/g, "-");
  const hash = createHash("sha1").update(root).digest("hex").slice(0, 6);
  return `${base}-${hash}`;
}
const labelFor = (root: string) => `com.speckit.autopilot.${slugFor(root)}`;
const plistFor = (root: string) => `${homedir()}/Library/LaunchAgents/${labelFor(root)}.plist`;
export const logFor = (root: string) => `${homedir()}/Library/Logs/speckit-autopilot/${slugFor(root)}.log`;

// Scheduled runs use the CLI's OAuth login, which lapses silently (issue #142).
export const LOGIN_WARN_DAYS = 14;
export const LOGIN_COMMENT_DAYS = 3;
export type LoginWarning = { days: number; warning: string; expiresAt: string };

// launchd starts with a minimal PATH, so the plist spells out where claude/gh/git live.
export const jobPath = (home: string) => `${home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`;

// Where a `claude setup-token` token lives for unattended runs: the plist is
// rewritten by every `install`, so the token is never in it (nor in a log line).
export const tokenFileFor = (env: Record<string, string | undefined>) =>
  join(env.XDG_CONFIG_HOME || join(env.HOME || homedir(), ".config"), "speckit-squads", "claude-oauth-token");

// CLAUDE_CODE_OAUTH_TOKEN from env, else the token file. `warning` never carries the value.
export function oauthToken(env: Record<string, string | undefined>): { token: string; warning: string } {
  if (env.CLAUDE_CODE_OAUTH_TOKEN) return { token: env.CLAUDE_CODE_OAUTH_TOKEN, warning: "" };
  const file = tokenFileFor(env);
  try {
    const token = readFileSync(file, "utf8").trim();
    const open = (statSync(file).mode & 0o077) !== 0;
    return { token, warning: open ? `${file} is readable by group/others; run \`chmod 600 ${file}\`` : "" };
  } catch { return { token: "", warning: "" }; }
}

// Pure: `claude auth status --json` output + now -> a warning, or null when there
// is nothing to warn about (unparseable, no loginExpiresAt as with a setup-token,
// or more than LOGIN_WARN_DAYS away). selftest-login-expiry.ts is the check.
export function loginExpiryWarning(statusJson: string, now: Date, tokenFile: string): LoginWarning | null {
  let st: { loggedIn?: unknown; loginExpiresAt?: unknown } | null;
  try { st = JSON.parse(statusJson); } catch { return null; }
  if (!st || typeof st !== "object") return null;
  const advice = `For unattended jobs, run \`claude setup-token\` and save the token to ${tokenFile} with \`chmod 600\`.`;
  if (st.loggedIn === false) {
    return { days: 0, expiresAt: "logged-out", warning: `the Claude CLI is not logged in; scheduled autopilot runs will fail. ${advice}` };
  }
  const at = st.loginExpiresAt;
  if (typeof at !== "string") return null;
  const ms = Date.parse(at);
  if (Number.isNaN(ms)) return null;
  const days = (ms - now.getTime()) / 86_400_000;
  if (days >= LOGIN_WARN_DAYS) return null;
  const date = at.slice(0, 10);
  const when = days <= 0 ? `expired on ${date}` : `expires in ${Math.ceil(days)} day(s) (${date})`;
  return { days, expiresAt: date, warning: `the Claude CLI login ${when}; scheduled autopilot runs fail once it lapses. ${advice}` };
}

// Never throws: a missing or slow `claude` just means no warning. Run with the
// job's env, not the caller's, so a token exported only in a shell doesn't hide
// an expiring login. A logged-out CLI exits 1 but still prints the JSON.
export function claudeLoginWarning(env: Record<string, string | undefined>, now = new Date()): LoginWarning | null {
  try {
    const claude = Bun.which("claude", { PATH: env.PATH ?? "" });
    if (!claude) return null;
    const r = Bun.spawnSync([claude, "auth", "status", "--json"], { env, stdout: "pipe", stderr: "ignore", timeout: 15_000 });
    return loginExpiryWarning(r.stdout.toString(), now, tokenFileFor(env));
  } catch { return null; }
}

// install/status: check with the env the launchd job runs with (the plist sets
// PATH and HOME; launchd itself supplies USER, which the CLI needs to find its
// keychain login) plus the token autopilot-run.ts would load from the file.
function printJobLoginWarnings(): void {
  const home = homedir(), user = userInfo().username;
  const env: Record<string, string> = { PATH: jobPath(home), HOME: home, USER: user, LOGNAME: user };
  const { token, warning } = oauthToken(env);
  if (token) env.CLAUDE_CODE_OAUTH_TOKEN = token;
  for (const w of [warning, claudeLoginWarning(env)?.warning]) if (w) console.log(`  WARNING  ${w}`);
}

function parseCommon(args: string[]): { project: string; hours: string } {
  let project = process.cwd();
  let hours = DEFAULT_INTERVAL_HOURS;
  for (let i = 0; i < args.length; i += 2) {
    const flag = args[i]!;
    const val = args[i + 1];
    if (flag === "--project") project = val || die("--project needs a path");
    else if (flag === "--interval-hours") hours = val || die("--interval-hours needs a number");
    else die(`unknown arg: ${flag}`);
  }
  return { project, hours };
}

function install(args: string[]): void {
  requireMacos();
  const { project, hours } = parseCommon(args);
  if (!/^[0-9]+$/.test(hours) || parseInt(hours, 10) < 1) die("--interval-hours must be a positive integer (hours)");
  if (!existsSync(RUNNER)) die(`runner not found: ${RUNNER}`);

  const root = projectRoot(project);
  const label = labelFor(root), plist = plistFor(root), log = logFor(root);
  const seconds = parseInt(hours, 10) * 3600;
  const uid = process.getuid!();
  const home = homedir();
  // launchd starts with a minimal PATH: bun is pinned by absolute path, and PATH
  // spells out where claude/gh/git live. PATH lookup first: execPath is a
  // version-specific Cellar path that `brew upgrade bun` deletes.
  const bun = Bun.which("bun") ?? process.execPath;
  const pathEnv = jobPath(home);

  mkdirSync(dirname(plist), { recursive: true });
  mkdirSync(dirname(log), { recursive: true });
  writeFileSync(plist, `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${bun}</string>
    <string>${RUNNER}</string>
    <string>${root}</string>
  </array>
  <key>StartInterval</key><integer>${seconds}</integer>
  <key>RunAtLoad</key><false/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>${pathEnv}</string>
    <key>HOME</key><string>${home}</string>
  </dict>
  <key>StandardOutPath</key><string>${log}</string>
  <key>StandardErrorPath</key><string>${log}</string>
</dict>
</plist>
`);

  // Reload so a changed interval takes effect; fall back to load/unload on older macOS.
  if (run(["launchctl", "bootout", `gui/${uid}/${label}`], true) !== 0) run(["launchctl", "unload", plist], true);
  if (run(["launchctl", "bootstrap", `gui/${uid}`, plist], true) !== 0 && run(["launchctl", "load", plist]) !== 0) {
    die(`launchctl failed to load ${plist}`);
  }

  console.log(`scheduled  ${label}`);
  console.log(`  every    ${hours}h (StartInterval=${seconds}s)`);
  console.log(`  repo     ${root}`);
  console.log(`  plist    ${plist}`);
  console.log(`  log      ${log}`);
  console.log(`  note     RunAtLoad is off — first pass fires in ~${hours}h; use 'run-now' to trigger one immediately.`);
  printJobLoginWarnings();
}

function uninstall(args: string[]): void {
  requireMacos();
  const root = projectRoot(parseCommon(args).project);
  const label = labelFor(root), plist = plistFor(root);
  if (run(["launchctl", "bootout", `gui/${process.getuid!()}/${label}`], true) !== 0) run(["launchctl", "unload", plist], true);
  rmSync(plist, { force: true });
  console.log(`unscheduled ${label} (plist removed)`);
}

function status(args: string[]): void {
  requireMacos();
  const root = projectRoot(parseCommon(args).project);
  const label = labelFor(root), plist = plistFor(root), log = logFor(root);

  const loaded = run(["launchctl", "print", `gui/${process.getuid!()}/${label}`], true) === 0
    || Bun.spawnSync(["launchctl", "list"], { stdout: "pipe", stderr: "inherit" }).stdout.toString().includes(label);
  if (loaded) {
    console.log(`SCHEDULED  ${label}`);
  } else {
    console.log(`NOT SCHEDULED  ${label}`);
    console.log(`  schedule it with: install --interval-hours N --project ${root}`);
  }
  printJobLoginWarnings();
  if (existsSync(plist)) {
    // First number on the StartInterval line or the one after it.
    const lines = readFileSync(plist, "utf8").split("\n");
    const i = lines.findIndex((l) => l.includes("StartInterval"));
    const n = i < 0 ? "" : (lines.slice(i, i + 2).join("\n").match(/[0-9]+/)?.[0] ?? "");
    console.log(`  plist  ${plist}  (interval ${n}s)`);
  }
  if (existsSync(log)) {
    console.log(`  log    ${log}`);
    console.log("  --- last log lines ---");
    const tail = Bun.spawnSync(["tail", "-n", "5", log], { stdout: "pipe", stderr: "ignore" }).stdout.toString();
    if (tail) for (const l of tail.replace(/\n$/, "").split("\n")) console.log(`  ${l}`);
  }
}

function runNow(args: string[]): void {
  requireMacos();
  const root = projectRoot(parseCommon(args).project);
  const label = labelFor(root);
  if (Bun.spawnSync(["launchctl", "kickstart", "-k", `gui/${process.getuid!()}/${label}`], { stdout: "inherit", stderr: "ignore" }).exitCode !== 0) {
    die("not scheduled yet — run 'install' first");
  }
  console.log(`kicked off one pass for ${label} (watch ${logFor(root)})`);
}

if (import.meta.main) {
  const [sub = "", ...rest] = process.argv.slice(2);
  switch (sub) {
    case "install": install(rest); break;
    case "uninstall": uninstall(rest); break;
    case "status": status(rest); break;
    case "run-now": runNow(rest); break;
    case "label": process.stdout.write(labelFor(projectRoot(parseCommon(rest).project))); break; // no trailing newline, as before
    case "": case "help": case "-h": case "--help": process.stdout.write(HELP); break;
    default: die(`unknown subcommand: ${sub} (try: install | uninstall | status | run-now | label)`);
  }
}
