#!/usr/bin/env python3
"""Detector for hardcoded hex/rgb/hsl colors in UI source files."""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
from pathlib import Path

UI_EXTS = {".css", ".scss", ".sass", ".less", ".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".astro", ".dart"}
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", ".nuxt", "coverage", "__pycache__", ".venv", "venv", "__tests__"}
DEFAULT_IGNORES = ("tokens.*", "theme.*", "variables.*", "design-tokens.*", "palette.*", "tailwind.config.*", "*/tokens/*", "*/theme/*")
ATTR_URL_RE = re.compile(r"""(?:href|id)\s*=\s*["']#[^"']*["']|url\(\s*["']?#[^)]*\)""", re.IGNORECASE)
COLOR_RE = re.compile(r"""(?<![A-Za-z0-9_-])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![0-9a-fA-F_-])|\b(?:rgba?|hsla?)\s*\([^)]+\)""")


def scan_dir(root: Path, extra_ignores: list[str] | None = None) -> list[str]:
    if not root.is_dir():
        return []
    patterns = DEFAULT_IGNORES + tuple(extra_ignores or ())
    findings: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            low = fname.lower()
            if Path(fname).suffix.lower() not in UI_EXTS or ".test." in low or ".spec." in low or low.endswith("_test.dart"):
                continue
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(low, p.lower()) or fnmatch.fnmatch(rel.lower(), p.lower()) for p in patterns):
                continue
            for lineno, line in enumerate(fpath.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                if "token-ok" in line.lower():
                    continue
                for match in COLOR_RE.finditer(ATTR_URL_RE.sub("", line)):
                    findings.append(f"{rel}:{lineno}: {match.group(0)}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Detect hardcoded hex/rgb/hsl colors in UI files.")
    parser.add_argument("--root", type=Path, default=Path("src"), help="Directory to scan (default: src).")
    parser.add_argument("--ignore", action="append", default=[], help="Additional glob pattern to ignore (repeatable).")
    args = parser.parse_args(argv)
    findings = scan_dir(args.root, args.ignore)
    for item in findings:
        print(item)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
