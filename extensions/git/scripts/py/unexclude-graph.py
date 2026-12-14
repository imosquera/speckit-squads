#!/usr/bin/env python3
"""Git extension: unexclude-graph.py

Remove the graphify-out/ stanza seed-graph.py (or the graph-first-navigation
preset) once wrote to info/exclude — our own stanza only, matched by the same
expression pre-uninstall uses. seed-graph.py calls it when the repo tracks
its graph, which must then stay visible.

Usage: unexclude-graph.py <info-exclude-path>
Prints one line when it removed the stanza; silent when there was none.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

STANZA = re.compile(r"\n*# Local knowledge graph[^\n]*\n# [^\n]*\ngraphify-out/\n")


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: unexclude-graph.py <info-exclude-path>", file=sys.stderr)
        return 1
    p = sys.argv[1]
    with open(p, "rb") as f:
        t = f.read().decode("utf-8")  # strict, like TextDecoder({fatal: true})
    if t.startswith("﻿"):
        t = t[1:]  # TextDecoder drops one leading BOM
    updated = STANZA.sub("\n", t)
    if updated != t:
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(updated)
        print(f"[specify] seed-graph: removed our graphify-out/ exclusion from {p} (the repo tracks its graph)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
