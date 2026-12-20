#!/usr/bin/env python3
"""Deterministic pre-submission audit for academic repositories.

Separates findings strictly into:
- ERROR (exit code 1): tracked .env*, .env/.env.local/.env.production not ignored
  by the repository's local .gitignore, tracked junk/artifacts (including under
  .agents/), debug breakpoints (AST-aware for Python, stateful comment-stripped
  for JS/TS/Rust/Ruby), high-confidence secrets (+ gitleaks if installed).
- WARNING (exit code 0): local .githooks not enabled, dirty working tree,
  stdout/console prints (capped at 10 + total count), template files present.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

EXCLUDED_CONTENT_PREFIXES = (".agents/", ".githooks/", ".git/")
REQUIRED_IGNORED_ENV_SAMPLES = (".env", ".env.local", ".env.production")
MAX_PRINT_WARNINGS = 10
MAX_GITLEAKS_EXCERPT_LINES = 8

JUNK_DIR_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "venv"}
# Dependency/build output dirs: never content-scanned when untracked (avoids reading thousands of files).
VENDOR_DIR_PARTS = {".venv", "venv", "node_modules", "dist", "build", "target", ".tox", ".gradle"}
TEST_DIR_PARTS = {"test", "tests", "__tests__", "spec", "specs"}
JUNK_FILENAMES = {".ds_store", "thumbs.db"}
JUNK_EXTENSIONS = {".pyc", ".pyo", ".tmp", ".bak", ".swp", ".orig", ".log"}

BREAKPOINT_RULES: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    ".py": [("python-breakpoint", re.compile(r"\b(?:i?pdb\.set_trace|breakpoint)\s*\("))],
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

SLASH_COMMENT_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".rs", ".go", ".java", ".kt"}
BACKTICK_STRING_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go"}
HASH_COMMENT_EXTS = {".py", ".rb"}

HIGH_CONFIDENCE_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("api-sk-token", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_-]{20,}|sk_live_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{24,})\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
]

GENERIC_CREDENTIAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "hardcoded-credential",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|db_pass)\b"
            r"\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]"
        ),
    ),
]

PLACEHOLDER_SUBSTRINGS = (
    "changeme", "example", "your_", "your-", "dummy",
    "placeholder", "replace_me", "<", "${", "{{", "xxxx",
)
TEMPLATE_FILES = ("AGENTS.md", ".agents", "RUBRIC_CHECKLIST.md")


def run_git(repo: Path, args: list[str], *, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            args=["git", *args],
            returncode=124,
            stdout="",
            stderr=f"git {' '.join(args)} timed out after {timeout}s",
        )
    except OSError as exc:
        return subprocess.CompletedProcess(
            args=["git", *args], returncode=127, stdout="", stderr=str(exc)
        )


def is_excluded_for_content(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    return any(norm == p.rstrip("/") or norm.startswith(p) for p in EXCLUDED_CONTENT_PREFIXES)


def is_forbidden_env_path(rel_path: str) -> bool:
    base = os.path.basename(rel_path.replace("\\", "/")).lower()
    return base != ".env.example" and (base == ".env" or base.startswith(".env."))


def is_junk_path(rel_path: str) -> bool:
    parts = [p.lower() for p in rel_path.replace("\\", "/").split("/")]
    if any(part in JUNK_DIR_PARTS for part in parts[:-1]):
        return True
    base = parts[-1]
    return base in JUNK_FILENAMES or os.path.splitext(base)[1] in JUNK_EXTENSIONS


def vendor_dir_of(rel_path: str) -> str | None:
    parts = rel_path.replace("\\", "/").split("/")
    for i, part in enumerate(parts[:-1]):
        if part.lower() in VENDOR_DIR_PARTS:
            return "/".join(parts[: i + 1]) + "/"
    return None


def is_test_path(rel_path: str) -> bool:
    """Heuristic for unit-test files, where fake credentials are expected fixtures."""
    parts = rel_path.replace("\\", "/").split("/")
    if any(p.lower() in TEST_DIR_PARTS for p in parts[:-1]):
        return True
    name = parts[-1]
    stem = name.split(".", 1)[0]
    low = name.lower()
    return (
        low.startswith("test_")
        or stem.lower().endswith("_test")
        or ".test." in low
        or ".spec." in low
        or stem.endswith(("Test", "Tests"))
    )


def list_git_files(repo: Path, extra_args: list[str]) -> list[str]:
    proc = run_git(repo, ["ls-files", "-z", *extra_args])
    return [p for p in proc.stdout.split("\x00") if p] if proc.returncode == 0 else []


def is_binary_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(8192)
    except OSError:
        return True


def is_placeholder_value(val: str) -> bool:
    low = val.lower()
    return any(marker in low for marker in PLACEHOLDER_SUBSTRINGS)


def strip_comments_by_line(text: str, ext: str) -> list[str]:
    """Strip single-line and multi-line comments while tracking `/* ... */` state across lines."""
    lines = text.splitlines()
    if ext not in SLASH_COMMENT_EXTS and ext not in HASH_COMMENT_EXTS:
        return lines

    out: list[str] = []
    in_block = in_backtick = False
    is_slash = ext in SLASH_COMMENT_EXTS
    has_backtick = ext in BACKTICK_STRING_EXTS
    backtick_escapes = ext != ".go"  # Go raw strings have no escapes

    for line in lines:
        buf: list[str] = []
        in_single = in_double = escaped = False
        i, n = 0, len(line)
        while i < n:
            ch = line[i]
            if is_slash and in_block:
                if ch == "*" and i + 1 < n and line[i + 1] == "/":
                    in_block = False
                    i += 2
                else:
                    i += 1
                continue
            if in_backtick:
                # Template-literal / raw-string content is data, never code: blank it out.
                if escaped:
                    escaped = False
                elif ch == "\\" and backtick_escapes:
                    escaped = True
                elif ch == "`":
                    in_backtick = False
                    buf.append(ch)
                i += 1
                continue
            if escaped:
                buf.append(ch)
                escaped = False
                i += 1
                continue
            if ch == "\\" and (in_single or in_double):
                buf.append(ch)
                escaped = True
                i += 1
                continue
            if has_backtick and ch == "`" and not in_single and not in_double:
                in_backtick = True
                buf.append(ch)
                i += 1
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                buf.append(ch)
                i += 1
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                buf.append(ch)
                i += 1
                continue
            if not in_single and not in_double:
                if is_slash and ch == "/" and i + 1 < n and line[i + 1] == "/":
                    break
                if is_slash and ch == "/" and i + 1 < n and line[i + 1] == "*":
                    in_block = True
                    i += 2
                    continue
                if not is_slash and ch == "#":
                    break
            buf.append(ch)
            i += 1
        out.append("".join(buf))
    return out


def analyze_python_ast(text: str) -> tuple[list[tuple[int, str]], list[int]] | None:
    """Use Python AST to find real breakpoints and print() calls without comment/docstring FPs."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None

    breakpoints: set[tuple[int, str]] = set()
    prints: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            if func.id == "breakpoint":
                breakpoints.add((node.lineno, "python-breakpoint"))
            elif func.id == "print":
                prints.add(node.lineno)
        elif (
            isinstance(func, ast.Attribute)
            and func.attr == "set_trace"
            and isinstance(func.value, ast.Name)
            and func.value.id in {"pdb", "ipdb"}
        ):
            breakpoints.add((node.lineno, "python-breakpoint"))
    return sorted(breakpoints), sorted(prints)


def is_ignored_by_local_gitignore(repo: Path, sample: str) -> bool:
    """Verify sample is ignored by the repository's own .gitignore (immune to global excludes)."""
    proc = run_git(repo, ["-c", "core.excludesFile=", "check-ignore", "-v", "--no-index", sample])
    if proc.returncode != 0:
        return False
    first = proc.stdout.splitlines()[0] if proc.stdout.splitlines() else ""
    return first.startswith(".gitignore:")


def scan_repo(repo: Path) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    info: dict[str, Any] = {}

    inside = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    if inside.returncode == 124:
        errors.append({"code": "git-timeout", "message": inside.stderr})
        return {"errors": errors, "warnings": warnings, "info": info}
    if inside.returncode != 0:
        errors.append({"code": "not-git-repo", "message": f"{repo} is not a Git repository."})
        return {"errors": errors, "warnings": warnings, "info": info}

    tracked = list_git_files(repo, [])
    untracked_all = list_git_files(repo, ["--others", "--exclude-standard"])
    untracked = [p for p in untracked_all if vendor_dir_of(p) is None]
    unignored_vendor = sorted({d for p in untracked_all if (d := vendor_dir_of(p))})
    if unignored_vendor:
        shown = ", ".join(unignored_vendor[:5]) + (" ..." if len(unignored_vendor) > 5 else "")
        warnings.append(
            {
                "code": "vendor-dir-not-ignored",
                "path": ".gitignore",
                "message": f"Dependency/build directories are not in .gitignore (skipped from scan): {shown}",
            }
        )
    content_files = sorted({p for p in (*tracked, *untracked) if not is_excluded_for_content(p)})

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

    # 2. Local .gitignore protection for .env, .env.local, and .env.production (ERROR)
    if not (repo / ".gitignore").is_file():
        errors.append({"code": "missing-gitignore", "message": "Repository root is missing .gitignore."})
    else:
        missing = [s for s in REQUIRED_IGNORED_ENV_SAMPLES if not is_ignored_by_local_gitignore(repo, s)]
        if missing:
            errors.append(
                {
                    "code": "env-not-ignored",
                    "path": ".gitignore",
                    "message": (
                        f"Environment file pattern(s) not ignored by repository .gitignore: "
                        f"{', '.join(missing)} (verified with global excludes disabled)."
                    ),
                }
            )

    # 3. Tracked junk / temporary artifacts across ALL tracked files, including .agents/ (ERROR)
    for rel in tracked:
        if is_junk_path(rel):
            errors.append(
                {
                    "code": "tracked-junk",
                    "path": rel,
                    "message": f"Tracked build/cache/temporary artifact: {rel}",
                }
            )

    # 4. Scan file contents for breakpoints (ERROR), secrets (ERROR), and prints (WARNING)
    print_hits: list[str] = []
    for rel in content_files:
        full = repo / rel
        if not full.is_file() or is_binary_file(full):
            continue

        ext = full.suffix.lower()
        bp_rules = BREAKPOINT_RULES.get(ext, [])
        print_rule = PRINT_WARNING_RULES.get(ext)
        scan_generic_creds = ext != ".md" and full.name.lower() != ".env.example" and not is_test_path(rel)

        try:
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        py_ast = analyze_python_ast(text) if ext == ".py" else None
        if py_ast is not None:
            for lineno, code in py_ast[0]:
                errors.append({"code": code, "path": f"{rel}:{lineno}", "message": f"Debug breakpoint found at {rel}:{lineno}"})
            print_hits.extend(f"{rel}:{lineno}" for lineno in py_ast[1])

        stripped_lines = strip_comments_by_line(text, ext) if (py_ast is None and (bp_rules or print_rule)) else []

        for idx, line in enumerate(text.splitlines()):
            lineno = idx + 1
            for code, pattern in HIGH_CONFIDENCE_SECRET_PATTERNS:
                if pattern.search(line):
                    errors.append(
                        {
                            "code": f"secret-{code}",
                            "path": f"{rel}:{lineno}",
                            "message": f"Potential hardcoded secret ({code}) at {rel}:{lineno}",
                        }
                    )
            if scan_generic_creds:
                for code, pattern in GENERIC_CREDENTIAL_PATTERNS:
                    match = pattern.search(line)
                    if match and not is_placeholder_value(match.group(1)):
                        errors.append(
                            {
                                "code": f"secret-{code}",
                                "path": f"{rel}:{lineno}",
                                "message": f"Potential hardcoded secret ({code}) at {rel}:{lineno}",
                            }
                        )
            if stripped_lines:
                code_line = stripped_lines[idx]
                if code_line:
                    for code, pattern in bp_rules:
                        if pattern.search(code_line):
                            errors.append(
                                {
                                    "code": code,
                                    "path": f"{rel}:{lineno}",
                                    "message": f"Debug breakpoint found at {rel}:{lineno}",
                                }
                            )
                    if print_rule and print_rule.search(code_line):
                        print_hits.append(f"{rel}:{lineno}")

    info["consolePrintCount"] = len(print_hits)
    for hit in print_hits[:MAX_PRINT_WARNINGS]:
        warnings.append({"code": "console-print", "path": hit, "message": f"Review output/debug print at {hit}"})
    if len(print_hits) > MAX_PRINT_WARNINGS:
        warnings.append(
            {
                "code": "console-print-truncated",
                "message": (
                    f"... and {len(print_hits) - MAX_PRINT_WARNINGS} more output/debug print(s) omitted "
                    f"(total: {len(print_hits)})."
                ),
            }
        )

    # 5. Optional gitleaks check (with timeout handling and real excerpt on error/findings)
    gitleaks_bin = shutil.which("gitleaks")
    if gitleaks_bin:
        try:
            gl = subprocess.run(
                [gitleaks_bin, "detect", "--source", str(repo), "--no-banner", "--redact", "--exit-code", "1"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=60,
            )
            if gl.returncode == 0:
                info["gitleaks"] = "clean"
            else:
                raw_lines = [ln.strip() for ln in (gl.stdout + "\n" + gl.stderr).splitlines() if ln.strip()]
                excerpt = " | ".join(raw_lines[:MAX_GITLEAKS_EXCERPT_LINES])[:600]
                if gl.returncode == 1:
                    info["gitleaks"] = "findings"
                    msg = "gitleaks detected potential secrets in repository/history."
                    if excerpt:
                        msg += f" Details: {excerpt}"
                    errors.append({"code": "gitleaks", "message": msg})
                else:
                    info["gitleaks"] = "error"
                    msg = f"gitleaks exited with code {gl.returncode}."
                    if excerpt:
                        msg += f" Details: {excerpt}"
                    errors.append({"code": "gitleaks-error", "message": msg})
        except subprocess.TimeoutExpired:
            info["gitleaks"] = "timeout"
            errors.append({"code": "gitleaks-timeout", "message": "gitleaks timed out after 60s."})
    else:
        info["gitleaks"] = "not_installed"

    # 6. Local .githooks activation (WARNING, path-normalized)
    if (repo / ".githooks" / "pre-commit").is_file():
        hooks_path = run_git(repo, ["config", "--get", "core.hooksPath"]).stdout.strip()
        info["coreHooksPath"] = hooks_path or None
        expected = (repo / ".githooks").resolve()
        configured = (
            (Path(hooks_path) if Path(hooks_path).is_absolute() else (repo / hooks_path)).resolve()
            if hooks_path
            else None
        )
        if configured != expected:
            warnings.append(
                {
                    "code": "githooks-inactive",
                    "message": "Local Git hooks are not activated. Run: git config core.hooksPath .githooks",
                }
            )

    # 7. Dirty working tree (WARNING)
    dirty_lines = [ln for ln in run_git(repo, ["status", "--short"]).stdout.splitlines() if ln.strip()]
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
                    f"Workflow/template files present ({', '.join(present_template)}): "
                    "confirm with user whether to keep or exclude for submission."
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

    info["scannedFiles"] = len(content_files)
    return {"errors": errors, "warnings": warnings, "info": info}


def format_text(result: dict[str, Any]) -> str:
    errors, warnings, info = result["errors"], result["warnings"], result["info"]
    lines = [
        f"Preflight summary: {len(errors)} ERROR(s), {len(warnings)} WARNING(s) "
        f"(scanned={info.get('scannedFiles', 0)}, gitleaks={info.get('gitleaks', 'n/a')})"
    ]
    if errors:
        lines.append("\nERRORS (blocking):")
        lines.extend(f"  - [{item['code']}] {item['message']}" for item in errors)
    if warnings:
        lines.append("\nWARNINGS (review):")
        lines.extend(f"  - [{item['code']}] {item['message']}" for item in warnings)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic pre-submission repository audit.")
    parser.add_argument("--cwd", default=".", help="Repository path to inspect (default: .)")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    args = parser.parse_args(argv)

    result = scan_repo(Path(args.cwd).resolve())
    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(format_text(result) + "\n")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
