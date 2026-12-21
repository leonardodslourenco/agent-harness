#!/usr/bin/env python3
"""WCAG 2.1 contrast ratio calculator for HEX pairs or DESIGN.md tables."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

THRESHOLDS = {"aa": 4.5, "aa-large": 3.0, "aaa": 7.0}
HEX_RE = re.compile(r"(?<![A-Za-z0-9_-])#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-fA-F_-])")


def contrast_ratio(fg: str, bg: str) -> float:
    def lum(raw: str) -> float:
        val = raw.strip().lstrip("#")
        val = "".join(c * 2 for c in val) if len(val) == 3 else val
        if len(val) != 6 or any(c not in "0123456789abcdefABCDEF" for c in val):
            raise ValueError(f"Invalid HEX color: {raw!r}")
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (int(val[i : i + 2], 16) / 255.0 for i in (0, 2, 4))]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    l1, l2 = sorted((lum(fg), lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check WCAG 2.1 HEX color contrast (AA/AAA).")
    parser.add_argument("colors", nargs="*", help="Two HEX colors: <foreground> <background>")
    parser.add_argument("--file", type=Path, help="Check lines with two #HEX colors (e.g. DESIGN.md).")
    parser.add_argument("--level", choices=tuple(THRESHOLDS), default="aa")
    args = parser.parse_args(argv)
    pairs = [(m[0], m[1]) for ln in args.file.read_text(encoding="utf-8").splitlines() if len(m := HEX_RE.findall(ln)) >= 2] if args.file else ([tuple(args.colors)] if len(args.colors) == 2 else [])
    if not pairs:
        sys.stderr.write("Provide two HEX colors or --file containing #HEX pairs.\n")
        return 1
    failed = False
    for fg, bg in pairs:
        try:
            r = contrast_ratio(fg, bg)
        except ValueError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 1
        print(f"{fg} on {bg}: {r:.2f}:1 | AA(4.5): {'PASS' if r >= 4.5 else 'FAIL'} | AA-large(3.0): {'PASS' if r >= 3.0 else 'FAIL'} | AAA(7.0): {'PASS' if r >= 7.0 else 'FAIL'}")
        failed = failed or r < THRESHOLDS[args.level]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
