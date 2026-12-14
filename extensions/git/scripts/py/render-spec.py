#!/usr/bin/env python3
# Git extension: render-spec.py
#
# Render a feature's spec.md into the region of its tracking issue body that
# sync-issue-body.py owns: a `Spec path:` line, the spec with its H1 and any
# omitted `## <heading>` sections dropped, and a trailing `## Notes` footer.
# sync-issue-body.py is the only caller; the preservation surgery stays there.
#
# Usage: render-spec.py <spec-path> [<omit-heading>]...
# Exit codes: 0 rendered to stdout, 1 spec unreadable or not valid UTF-8.
import sys
if sys.version_info < (3, 11):  # macOS /usr/bin/python3 is 3.9: refuse, never crash into a verdict
    sys.stderr.write(f"error: {sys.argv[0]} needs Python >= 3.11, not {sys.version.split()[0]} ({sys.executable})\n"); sys.exit(2)

import errno
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# JavaScript's `\s` / String.prototype.trim set: Python's differs (\x1c-\x1f, \x85
# are whitespace to Python, U+FEFF is not), which changed which headings matched.
JS_WS = "\t\n\v\f\r \u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B)) + "\u2028\u2029\u202f\u205f\u3000\ufeff"
_S = "[" + re.escape(JS_WS) + "]"
HEADING = re.compile(f"^(#{{1,6}}){_S}+(.*?){_S}*$")


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("usage: render-spec.py <spec-path> [<omit-heading>]...", file=sys.stderr)
        return 1
    spec, omit = args[0], {a.strip(JS_WS).lower() for a in args[1:]}

    try:
        with open(spec, "rb") as f:
            text = f.read().decode("utf-8-sig")  # TextDecoder drops a leading BOM
    except UnicodeDecodeError:
        print(f"render-spec: cannot read {spec}: The encoded data was not valid for encoding utf-8", file=sys.stderr)
        return 1
    except OSError as e:
        # Node's wording: "ENOENT: no such file or directory, open '<path>'".
        code = errno.errorcode.get(e.errno or 0, "EIO")
        if e.errno == errno.EISDIR:
            detail = "EISDIR: illegal operation on a directory, read"
        else:
            detail = f"{code}: {(e.strerror or str(e)).lower()}, open '{spec}'"
        print(f"render-spec: cannot read {spec}: {detail}", file=sys.stderr)
        return 1

    out: list[str] = []
    skipping = False
    seen_h1 = False
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            level, title = len(m.group(1)), m.group(2)
            if level == 1 and not seen_h1:
                seen_h1 = True  # the H1 is the template heading, not a section
                continue
            if level == 2:
                skipping = title.lower() in omit
        if not skipping:
            out.append(line)
    body = "\n".join(out).strip("\n")
    sys.stdout.buffer.write(f"Spec path: {spec}\n\n{body}\n\n## Notes\n\nGenerated/updated by /speckit-git-issue\n".encode("utf-8", "surrogateescape"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
