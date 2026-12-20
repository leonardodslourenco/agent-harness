#!/usr/bin/env python3
"""Deterministic pre-submission audit for academic repositories.

Separates findings strictly into:
- ERROR (exit code 1): tracked .env*, .env not ignored by .gitignore, tracked junk/artifacts,
  unambiguous debug breakpoints, high-confidence hardcoded secrets (+ gitleaks if installed).
- WARNING (exit code 0): local .githooks not enabled, dirty working tree, stdout/console prints
  listed with file:line for manual review, template files still present.

Always scans tracked + non-ignored untracked files while excluding `.agents/` and `.githooks/`
to prevent self-triggering.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

EXCLUDED_PREFIXES = (".agents/", ".githooks/", ".git/")

JUNK_DIR_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
}
JUNK_FILENAMES = {".ds_store", "thumbs.db"}
JUNK_EXTENSIONS = {".pyc", ".pyo", ".tmp", ".bak", ".swp", ".orig", ".log"}

BREAKPOINT_RULES: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    ".py": [
        ("python-breakpoint", re.compile(r"\b(?:i?pdb\.set_trace|breakpoint)\s*\(")),
    ],
    ".js": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".jsx": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".ts": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".tsx": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".mjs": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".cjs": [("js-debugger", re.compile(r"(?:^|[;\s{])debugger\s*(?:;|$)"))],
    ".rs": [("rust-dbg", re.compile(r"\bdbg!\s*\("))],
    ".rb": [("ruby-debugger", re.compile(r"\b(?:binding\.pry|byebug)\b"))],
}

PRINT_WARNING_RULES: dict[str, re.Pattern[str]] = {
    ".py": re.compile(r"\bprint\s*\("),
    ".js": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".jsx": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".ts": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".tsx": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".mjs": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".cjs": re.compile(r"\bconsole\.(?:log|debug)\s*\("),
    ".go": re.compile(r"\bfmt\.Print(?:ln|f)?\s*\("),
    ".java": re.compile(r"\bSystem\.out\.print(?:ln)?\s*\("),
    ".kt": re.compile(r"\bprintln\s*\("),
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private-key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("api-sk-token", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_-]{20,}|sk_live_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{24,})\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    (
        "hardcoded-credential",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|db_pass)\b"
            r"\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]"
        ),
    ),
]

PLACEHOLDER_SUBSTRINGS = (
    "changeme",
    "example",
    "your_",
    "your-",
    "dummy",
    "placeholder",
    "replace_me",
    "<",
    "${",
    "{{",
    "xxxx",
)

TEMPLATE_FILES = ("AGENTS.md", ".agents", "RUBRIC_CHECKLIST.md")


def run_git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def is_excluded(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    return any(norm == p.rstrip("/") or norm.startswith(p) for p in EXCLUDED_PREFIXES)


def is_forbidden_env_path(rel_path: str) -> bool:
    base = os.path.basename(rel_path.replace("\\", "/")).lower()
    if base == ".env.example":
        return False
    return base == ".env" or base.startswith(".env.")


def is_junk_path(rel_path: str) -> bool:
    parts = [p.lower() for p in rel_path.replace("\\", "/").split("/")]
    if any(part in JUNK_DIR_PARTS for part in parts[:-1]):
        return True
    base = parts[-1]
    if base in JUNK_FILENAMES:
        return True
    _, ext = os.path.splitext(base)
    return ext in JUNK_EXTENSIONS


def list_git_files(repo: Path, extra_args: list[str]) -> list[str]:
    proc = run_git(repo, ["ls-files", "-z", *extra_args])
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.split("\x00") if p]


def is_binary_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            chunk = fh.read(8192)
        return b"\x00" in chunk
    except OSError:
        return True


def is_placeholder_value(val: str) -> bool:
    low = val.lower()
    return any(marker in low for marker in PLACEHOLDER_SUBSTRINGS)


def scan_repo(repo: Path) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    info: dict[str, Any] = {}

    if run_git(repo, ["rev-parse", "--is-inside-work-tree"]).returncode != 0:
        errors.append({"code": "not-git-repo", "message": f"{repo} is not a Git repository."})
        return {"errors": errors, "warnings": warnings, "info": info}

    tracked = list_git_files(repo, [])
    untracked = list_git_files(repo, ["--others", "--exclude-standard"])
    all_scan_files = sorted(
        {p for p in (*tracked, *untracked) if not is_excluded(p)}
    )

    # 1. Tracked .env* files (ERROR)
    for rel in tracked:
        if is_forbidden_env_path(rel):
            errors.append(
                {
                    "code": "tracked-env",
                    "path": rel,
                    "message": f"Environment secret file is tracked by Git: {rel}",
                }
            )

    # 2. .gitignore protection for .env (ERROR)
    gitignore_path = repo / ".gitignore"
    if not gitignore_path.is_file():
        errors.append(
            {"code": "missing-gitignore", "message": "Repository root is missing .gitignore."}
        )
    else:
        ignore_check = run_git(repo, ["check-ignore", "-q", ".env"])
        if ignore_check.returncode != 0:
            errors.append(
                {
                    "code": "env-not-ignored",
                    "path": ".gitignore",
                    "message": ".env is not ignored by .gitignore (verified via `git check-ignore`).",
                }
            )

    # 3. Tracked junk / temporary artifacts (ERROR)
    for rel in tracked:
        if is_excluded(rel):
            continue
        if is_junk_path(rel):
            errors.append(
                {
                    "code": "tracked-junk",
                    "path": rel,
                    "message": f"Tracked build/cache/temporary artifact: {rel}",
                }
            )

    # 4. Scan file contents for breakpoints (ERROR), secrets (ERROR), and prints (WARNING)
    for rel in all_scan_files:
        full = repo / rel
        if not full.is_file() or is_binary_file(full):
            continue

        ext = full.suffix.lower()
        bp_rules = BREAKPOINT_RULES.get(ext, [])
        print_rule = PRINT_WARNING_RULES.get(ext)
        scan_secrets = ext != ".md" and full.name.lower() != ".env.example"

        try:
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for lineno, line in enumerate(text.splitlines(), start=1):
            for code, pattern in bp_rules:
                if pattern.search(line):
                    errors.append(
                        {
                            "code": code,
                            "path": f"{rel}:{lineno}",
                            "message": f"Debug breakpoint found at {rel}:{lineno}",
                        }
                    )

            if scan_secrets:
                for code, pattern in SECRET_PATTERNS:
                    match = pattern.search(line)
                    if not match:
                        continue
                    if code == "hardcoded-credential" and is_placeholder_value(match.group(1)):
                        continue
                    errors.append(
                        {
                            "code": f"secret-{code}",
                            "path": f"{rel}:{lineno}",
                            "message": f"Potential hardcoded secret ({code}) at {rel}:{lineno}",
                        }
                    )

            if print_rule and print_rule.search(line):
                warnings.append(
                    {
                        "code": "console-print",
                        "path": f"{rel}:{lineno}",
                        "message": f"Review output/debug print at {rel}:{lineno}",
                    }
                )

    # 5. Optional gitleaks check (ERROR if leaks found; honest metadata if absent)
    gitleaks_bin = shutil.which("gitleaks")
    if gitleaks_bin:
        gl = subprocess.run(
            [gitleaks_bin, "detect", "--source", str(repo), "--no-banner", "--redact", "--exit-code", "1"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        info["gitleaks"] = "clean" if gl.returncode == 0 else "findings"
        if gl.returncode != 0:
            errors.append(
                {
                    "code": "gitleaks",
                    "message": "gitleaks detected potential secrets in repository/history.",
                }
            )
    else:
        info["gitleaks"] = "not_installed"

    # 6. Check local .githooks activation (WARNING)
    if (repo / ".githooks" / "pre-commit").is_file():
        hooks_path = run_git(repo, ["config", "--get", "core.hooksPath"]).stdout.strip()
        info["coreHooksPath"] = hooks_path or None
        if hooks_path != ".githooks":
            warnings.append(
                {
                    "code": "githooks-inactive",
                    "message": "Local Git hooks are not activated. Run: git config core.hooksPath .githooks",
                }
            )

    # 7. Check dirty working tree (WARNING)
    status_proc = run_git(repo, ["status", "--short"])
    dirty_lines = [ln for ln in status_proc.stdout.splitlines() if ln.strip()]
    if dirty_lines:
        warnings.append(
            {
                "code": "dirty-working-tree",
                "message": f"Working tree has {len(dirty_lines)} uncommitted change(s).",
            }
        )

    # 8. Template files reminder (WARNING)
    present_template = [name for name in TEMPLATE_FILES if (repo / name).exists()]
    if present_template:
        warnings.append(
            {
                "code": "template-files-present",
                "message": (
                    "Workflow/template files present "
                    f"({', '.join(present_template)}): confirm with user whether to keep or exclude for submission."
                ),
            }
        )

    # 9. Missing .env.example if local .env exists (WARNING)
    if (repo / ".env").is_file() and not (repo / ".env.example").is_file():
        warnings.append(
            {
                "code": "missing-env-example",
                "message": "Local .env exists without a corresponding .env.example.",
            }
        )

    info["scannedFiles"] = len(all_scan_files)
    return {"errors": errors, "warnings": warnings, "info": info}


def format_text(result: dict[str, Any]) -> str:
    errors = result["errors"]
    warnings = result["warnings"]
    info = result["info"]
    lines = [
        (
            f"Preflight summary: {len(errors)} ERROR(s), {len(warnings)} WARNING(s) "
            f"(scanned={info.get('scannedFiles', 0)}, gitleaks={info.get('gitleaks', 'n/a')})"
        )
    ]
    if errors:
        lines.append("\nERRORS (blocking):")
        for item in errors:
            lines.append(f"  - [{item['code']}] {item['message']}")
    if warnings:
        lines.append("\nWARNINGS (review):")
        for item in warnings:
            lines.append(f"  - [{item['code']}] {item['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic pre-submission repository audit.")
    parser.add_argument("--cwd", default=".", help="Repository path to inspect (default: .)")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    args = parser.parse_args(argv)

    repo = Path(args.cwd).resolve()
    result = scan_repo(repo)
    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(format_text(result) + "\n")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
