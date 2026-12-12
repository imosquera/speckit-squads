#!/usr/bin/env bun
// explicit-task-dependencies preset: selftest-mark-tasks.ts — checks mark-tasks.ts.
// Usage: bun presets/explicit-task-dependencies/scripts/ts/selftest-mark-tasks.ts
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const MARK = join(import.meta.dir, "mark-tasks.ts");
const WORK = mkdtempSync(join(tmpdir(), "selftest-mark-tasks-"));
const F = join(WORK, "tasks.md");
const BASE = [
  "## Phase 1",
  "- [ ] T001 Create structure",
  "- [X] T002 Init project (depends on T001)",
  "- [ ] T003 [P] Lint (depends on T001)",
  "- [ ] T005 [P] Auth (depends on T002, T003)",
  "- [ ] T011 Polish",
  "",
  "## Execution Wave DAG",
  "```text",
  "Wave 1:",
  "  T001  Create structure",
  "  T004  Mentioned only in the DAG",
  "```",
  "",
].join("\n");

let failures = 0;
function check(name: string, ok: boolean, detail = ""): void {
  console.log(`${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : ` — ${detail}`}`);
  if (!ok) failures++;
}
function run(...ids: string[]): { rc: number; out: string; file: string } {
  const p = Bun.spawnSync(["bun", MARK, F, ...ids], { stdout: "pipe", stderr: "pipe" });
  return { rc: p.exitCode ?? -1, out: p.stdout.toString() + p.stderr.toString(), file: readFileSync(F, "utf8") };
}
const ticks = (s: string) => s.split("\n").filter((l) => /^- \[x\]/.test(l)).map((l) => l.split(" ")[2]);

try {
  writeFileSync(F, BASE);
  let r = run("T001,T003");
  check("list ticks exactly those ids", r.rc === 0 && ticks(r.file).join() === "T001,T003", `${r.rc} ${ticks(r.file)}`);
  check("list prints the count", r.out.startsWith("ticked 2"), r.out);
  check("DAG block untouched", r.file.includes("  T001  Create structure"), r.file);

  writeFileSync(F, BASE);
  r = run("T001..T011");
  check("range ticks every task in it, skipping gaps", r.rc === 0 && ticks(r.file).join() === "T001,T003,T005,T011", `${r.rc} ${ticks(r.file)}`);
  check("range reports already-done tasks", r.out.includes("(1 already done)"), r.out);
  check("[X] left as written", r.file.includes("- [X] T002"), r.file);

  writeFileSync(F, BASE);
  r = run("t005", "T001");
  check("lowercase ids and separate args accepted", r.rc === 0 && ticks(r.file).join() === "T001,T005", `${r.rc} ${ticks(r.file)}`);

  writeFileSync(F, BASE);
  r = run("T001,T004");
  check("unknown id (DAG-only) exits 1", r.rc === 1 && r.out.includes("T004"), `${r.rc} ${r.out}`);
  check("unknown id writes nothing", r.file === BASE);
  r = run("T001..T009");
  check("range with missing end exits 1", r.rc === 1 && r.file === BASE, `${r.rc} ${r.out}`);

  r = run("T005..T001");
  check("reversed range is a usage error", r.rc === 2 && r.file === BASE, `${r.rc} ${r.out}`);
  r = run("- [ ] T001");
  check("non-id token is a usage error", r.rc === 2 && r.file === BASE, `${r.rc} ${r.out}`);
  r = run();
  check("no ids is a usage error", r.rc === 2, `${r.rc}`);
} finally {
  rmSync(WORK, { recursive: true, force: true });
}
console.log(failures ? `mark-tasks selftest: ${failures} FAILED` : "mark-tasks selftest: ok");
process.exit(failures ? 1 : 0);
