#!/usr/bin/env python3
# Fetch the open-issue backlog to a FILE, oldest-first, for preflight-issues.py.
# A file, not stdin: piping data into a stdin-heredoc script silently loses it.
# Usage: fetch-open-issues.py <output-file>
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import subprocess
import sys

# bun writes UTF-8 whatever the locale; never crash on an unencodable character.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) < 2 or not sys.argv[1]:
    sys.stderr.write("usage: fetch-open-issues.py <output-file>\n")
    sys.exit(1)
out = sys.argv[1]

ok = False
try:
    with open(out, "w") as fh:
        ok = subprocess.run(
            ["gh", "issue", "list", "--state", "open", "--limit", "200",
             "--json", "number,title,labels,createdAt,assignees,body", "--jq", "sort_by(.createdAt)"],
            stdout=fh).returncode == 0
except OSError as e:
    sys.stderr.write(f"{e}\n")
if not ok:
    sys.stderr.write("gh issue list failed — run 'gh auth status' and confirm a GitHub remote\n")
    sys.exit(1)
if os.stat(out).st_size == 0:
    sys.stderr.write("gh returned no data — treat as a failure, not an empty backlog\n")
    sys.exit(1)
