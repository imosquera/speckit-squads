#!/usr/bin/env bun
// autopilot extension: selftest-login-expiry.ts — checks autopilot-schedule.ts's login-expiry warning.
// Usage: bun extensions/autopilot/scripts/ts/selftest-login-expiry.ts
import { LOGIN_COMMENT_DAYS, LOGIN_WARN_DAYS, loginExpiryWarning } from "./autopilot-schedule.ts";

let failures = 0;
const eq = (got: unknown, want: unknown, name: string): void => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};

const now = new Date("2026-12-12T12:00:00Z");
const at = (iso: string) => JSON.stringify({ loggedIn: true, authMethod: "claude.ai", loginExpiresAt: iso });
const w = (json: string) => loginExpiryWarning(json, now);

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
eq(soon?.warning.includes("claude setup-token"), true, "recommends claude setup-token");
eq((soon?.days ?? 99) < LOGIN_COMMENT_DAYS, false, "7 days is not comment-worthy");
const close = w(at("2026-12-14T12:00:00Z"));
eq(close?.days, 2, "2 days away");
eq((close?.days ?? 99) < LOGIN_COMMENT_DAYS, true, "2 days is comment-worthy");
eq(w(at("2026-12-26T11:59:59Z"))?.warning.includes("expires in 14 day(s)"), true, "just under 14 days warns");
eq(w(at("2026-12-10T00:00:00Z"))?.warning.includes("expired on 2026-12-10"), true, "already expired");

console.log(failures ? `login-expiry selftest: ${failures} FAILED` : "login-expiry selftest: ok");
process.exit(failures ? 1 : 0);
