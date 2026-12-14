#!/usr/bin/env python3
"""CLI entry point for install_stamp.py (the importable module beside it): is this
project's vendored copy behind its source? (issue #146)

Usage: install-stamp.py [<project-dir>]   (default: the git toplevel of $PWD)
Prints one `INSTALL:` line — `current`, `behind` (plus `update:`, a pathless
`summary:` and the `#N:` changes since), or `unknown`. Always exits 0."""
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)
import os
import sys

sys.dont_write_bytecode = True  # never litter __pycache__ beside an installed copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install_stamp  # noqa: E402

if __name__ == "__main__":
    install_stamp.main()
