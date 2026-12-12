#!/usr/bin/env bun
// autopilot extension: selftest-login-expiry.ts — checks autopilot-schedule.ts's login-expiry warning and token-file reader.
// Usage: bun extensions/autopilot/scripts/ts/selftest-login-expiry.ts
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { LOGIN_COMMENT_DAYS, LOGIN_WARN_DAYS, loginExpiryWarning, oauthToken, tokenFileFor } from "./autopilot-schedule.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};

const now = new Date("2026-12-12T12:00:00Z");
const TF = "/home/u/.config/speckit-squads/claude-oauth-token";
const at = (iso: string) => JSON.stringify({ loggedIn: true, authMethod: "claude.ai", loginExpiresAt: iso });
const w = (json: string) => loginExpiryWarning(json, now, TF);

eq(LOGIN_WARN_DAYS, 14, "warn threshold is 14 days");
eq(LOGIN_COMMENT_DAYS, 3, "comment threshold is 3 days");

// nothing to warn about
eq(w(at("2027-01-30T00:00:00Z")), null, "far away");
eq(w(at("2026-12-26T12:00:00Z")), null, "exactly 14 days is not < 14");
eq(w(JSON.stringify({ loggedIn: true, authMethod: "oauth_token" })), null, "no loginExpiresAt (setup-token)");
eq(w(JSON.stringify({ loginExpiresAt: null })), null, "null loginExpiresAt");
eq(w(at("not a date")), null, "unparseable date");
eq(w("Logged in as someone"), null, "text output, not JSON");
eq(w(""), null, "empty output");
eq(w("null"), null, "JSON null");

// warnings
const soon = w(at("2026-12-19T09:39:25.417Z"));
eq(soon?.warning.includes("expires in 7 day(s) (2026-12-19)"), true, "7 days away names the days and date");
eq(soon?.warning.includes(`run \`claude setup-token\` and save the token to ${TF} with \`chmod 600\``), true, "advice names setup-token, the token file and chmod 600");
eq(soon?.expiresAt, "2026-12-19", "expiresAt is the date (comment marker)");
eq((soon?.days ?? 99) < LOGIN_COMMENT_DAYS, false, "7 days is not comment-worthy");
const close = w(at("2026-12-14T12:00:00Z"));
eq(close?.days, 2, "2 days away");
eq((close?.days ?? 99) < LOGIN_COMMENT_DAYS, true, "2 days is comment-worthy");
eq(w(at("2026-12-26T11:59:59Z"))?.warning.includes("expires in 14 day(s)"), true, "just under 14 days warns");
eq(w(at("2026-12-10T00:00:00Z"))?.warning.includes("expired on 2026-12-10"), true, "already expired");

// logged out: `claude auth status` exits 1 but still prints this
const out = w(JSON.stringify({ loggedIn: false, loginExpiresAt: null }));
eq(out?.warning.startsWith("the Claude CLI is not logged in; scheduled autopilot runs will fail."), true, "logged out warns");
eq(out?.warning.includes("claude setup-token"), true, "logged out recommends setup-token");
eq((out?.days ?? 99) <= 0 && (out?.days ?? 99) < LOGIN_COMMENT_DAYS, true, "logged out is comment-worthy");
eq(out?.expiresAt, "logged-out", "logged out marker");

// token file
eq(tokenFileFor({ HOME: "/home/u" }), TF, "token file defaults under ~/.config");
eq(tokenFileFor({ HOME: "/home/u", XDG_CONFIG_HOME: "/x" }), "/x/speckit-squads/claude-oauth-token", "token file honours XDG_CONFIG_HOME");
const dir = mkdtempSync(join(tmpdir(), "login-expiry-"));
try {
  const env = { HOME: dir, XDG_CONFIG_HOME: join(dir, "cfg") };
  eq(oauthToken(env), { token: "", warning: "" }, "no token file → no token, no warning");
  const file = tokenFileFor(env);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, "sk-test-token\n");
  chmodSync(file, 0o600);
  eq(oauthToken(env), { token: "sk-test-token", warning: "" }, "chmod 600 file is read and trimmed");
  chmodSync(file, 0o644);
  const loose = oauthToken(env);
  eq(loose.token, "sk-test-token", "group/world-readable file is still used");
  eq(loose.warning.includes("readable by group/others") && !loose.warning.includes("sk-test-token"), true, "loose file warns without the value");
  eq(oauthToken({ ...env, CLAUDE_CODE_OAUTH_TOKEN: "from-env" }), { token: "from-env", warning: "" }, "CLAUDE_CODE_OAUTH_TOKEN wins over the file");
} finally {
  rmSync(dir, { recursive: true, force: true });
}

console.log(failures ? `login-expiry selftest: ${failures} FAILED` : "login-expiry selftest: ok");
process.exit(failures ? 1 : 0);
