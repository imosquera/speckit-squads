#!/usr/bin/env python3
"""Print the real path of the directory that decides which repo `<path>` is in.

Usage: resolve-path.py <path>

Expands `~`/`~user`, makes the path absolute, and for a path that does not
exist yet (an issue may ask for a NEW file) walks up to its deepest existing
ancestor — the directory the file would be created in — before resolving
symlinks. `check-target-repo.py` then asks git which repo that directory is in.

This is the inline Python `check-target-repo.sh` once ran (`expanduser` →
`abspath` → walk up while missing → `realpath`), restored as a script.
"""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import sys

# bun writes UTF-8 whatever the locale; never crash on an unencodable character.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) < 2:
    sys.stderr.write("usage: resolve-path.py <path>\n")
    sys.exit(2)

p = os.path.expanduser(sys.argv[1])
p = os.path.abspath(p)
while not os.path.exists(p) and p != os.path.dirname(p):
    p = os.path.dirname(p)
print(os.path.realpath(p))
