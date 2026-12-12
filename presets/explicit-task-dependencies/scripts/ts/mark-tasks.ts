#!/usr/bin/env bun
// explicit-task-dependencies preset: mark-tasks.ts
// Tick task checkboxes in tasks.md by id. /speckit-implement used to tick them by
// hand with sed/sd, where a pattern starting `- ` is parsed as a flag and one
// replacement in a batch can silently miss (issue #137).
//
// Usage: mark-tasks.ts <tasks.md> <ids>
//   ids: comma/space separated, each `T001` or a range `T001..T011` (every task in
//   the file numbered within it; both ends must exist).
// Exit 0 ticked (prints the count), 1 unknown id (nothing written), 2 usage/IO error.
import { readFileSync, writeFileSync } from "node:fs";

const usage = "usage: mark-tasks.ts <tasks.md> <T001,T002|T001..T011>";
const [file, ...rest] = process.argv.slice(2);
const tokens = rest.join(",").split(/[\s,]+/).filter(Boolean);
if (!file || tokens.length === 0) {
  console.error(usage);
  process.exit(2);
}

let text: string;
try {
  text = readFileSync(file, "utf8");
} catch (e) {
  console.error(`mark-tasks: cannot read ${file}: ${(e as Error).message}`);
  process.exit(2);
}

// Only checkbox lines are tasks; the Execution Wave DAG block mentions ids too.
const TASK = /^(\s*[-*]\s+\[)([ xX])(\]\s+)(T(\d+))\b/;
const lines = text.split("\n");
const byId = new Map<string, number[]>();
const num = new Map<string, number>();
lines.forEach((l, i) => {
  const [, , , , id, n] = TASK.exec(l) ?? [];
  if (!id) return;
  byId.set(id, [...(byId.get(id) ?? []), i]);
  num.set(id, Number(n));
});

const wanted = new Set<string>();
const unknown: string[] = [];
const need = (id: string) => (byId.has(id) ? true : (unknown.push(id), false));
for (const raw of tokens) {
  const t = raw.toUpperCase();
  const range = /^(T\d+)\.\.(T\d+)$/.exec(t);
  if (range) {
    const [, lo = "", hi = ""] = range;
    if (![need(lo), need(hi)].every(Boolean)) continue; // report both ends
    if (num.get(lo)! > num.get(hi)!) {
      console.error(`mark-tasks: reversed range: ${raw}`);
      process.exit(2);
    }
    for (const [id, n] of num) if (n >= num.get(lo)! && n <= num.get(hi)!) wanted.add(id);
  } else if (/^T\d+$/.test(t)) {
    if (need(t)) wanted.add(t);
  } else {
    console.error(`mark-tasks: not a task id or range: ${raw}\n${usage}`);
    process.exit(2);
  }
}
if (unknown.length) {
  console.error(`mark-tasks: no such task in ${file}: ${unknown.join(", ")} — nothing written`);
  process.exit(1);
}

const ticked: string[] = [];
let already = 0;
for (const id of wanted) {
  for (const i of byId.get(id)!) {
    if (TASK.exec(lines[i]!)?.[2] !== " ") {
      already++;
      continue;
    }
    lines[i] = lines[i]!.replace(TASK, "$1x$3$4");
    ticked.push(id);
  }
}
if (ticked.length) writeFileSync(file, lines.join("\n"));
console.log(`ticked ${ticked.length}${already ? ` (${already} already done)` : ""}${ticked.length ? `: ${ticked.join(" ")}` : ""}`);
