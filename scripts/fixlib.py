"""Zero the stale compiler lock handle in a library built with /GL and /MP.

Usage: python fixlib.py <library>

Firaxis built CvWorldBuilderMapWin32.lib with /MP, so its objects carry the
option `-MPdiagMutex <16 hex digits>`: a handle of a compiler that exited long
ago. At link time c2.dll waits on that number as a handle of our own linker,
which can hang forever. With zero it does not wait. The file keeps its size,
and a library that is already fixed is left alone.
"""
import re
import sys
from pathlib import Path


def fix(data: bytes) -> tuple[bytes, int]:
    """Return the data with every handle zeroed, and how many handles it has."""
    out, found = bytearray(data), 0
    for encoding in ("ascii", "utf-16-le"):
        tag, zero = "-MPdiagMutex".encode(encoding), "0".encode(encoding)
        digit = rb"[0-9A-Fa-f]" + (b"\0" if len(zero) == 2 else b"")
        for m in re.finditer(re.escape(tag), data):
            digits = re.compile(rb"(?:" + digit + rb"){16}").search(data, m.end(), m.end() + 24 * len(zero))
            if digits:
                out[digits.start():digits.end()] = zero * 16
                found += 1
    return bytes(out), found


if __name__ == "__main__":
    path = Path(sys.argv[1])
    before = path.read_bytes()
    after, found = fix(before)
    if not found:
        sys.exit(f"No -MPdiagMutex option in {path}")
    if after != before:
        path.write_bytes(after)
    print(f"{path.name}: {'fixed' if after != before else 'already fixed'} ({found} handles)")
