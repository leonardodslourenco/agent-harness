#!/usr/bin/env python3
"""Deterministic pre-submission repository audit (`preflight.py`).

Focuses on repository hygiene and secret-leak checks that project linters do not
cover (breakpoints and print/console rules belong in project linters configured
via `.agents/verify.json`).

Exit codes:
- 0: no blocking ERRORs (may still report non-blocking WARNINGs).
- 1: one or more blocking ERRORs detected.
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

EXCLUDED_CONTENT_PREFIXES = (".agents/", ".githooks/", ".git/")
REQUIRED_IGNORED_ENV_SAMPLES = (".env", ".env.local", ".env.production")
MAX_GITLEAKS_EXCERPT_LINES = 8

JUNK_DIR_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "venv"}
VENDOR_DIR_PARTS = {".venv", "venv", "node_modules", "dist", "build", "target", ".tox", ".gradle"}
TEST_DIR_PARTS = {"test", "tests", "__tests__", "spec", "specs"}
JUNK_FILENAMES = {".ds_store", "thumbs.db"}
JUNK_EXTENSIONS = {".pyc", ".pyo", ".tmp", ".bak", ".swp", ".orig", ".log"}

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
TEMPLATE_FILES = ("AGENTS.md", ".agents", ".githooks", "RUBRIC_CHECKLIST.md")


def run_git(repo: Path, args: list[str], *, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-c", "core.quotePath=false", "-C", str(repo), *args],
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
        return subprocess.CompletedProcess(args=["git", *args], returncode=127, stdout="", stderr=str(exc))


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
    """Heuristic for test files, where fake credentials are expected fixtures."""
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


def is_ignored_by_local_gitignore(repo: Path, sample: str) -> bool:
    """Verify sample is ignored by a repo-tracked `.gitignore` (immune to global excludes, supports monorepo subdirs)."""
    proc = run_git(repo, ["-c", "core.excludesFile=", "check-ignore", "-v", "--no-index", sample])
    if proc.returncode != 0:
        return False
    first = proc.stdout.splitlines()[0] if proc.stdout.splitlines() else ""
    source = first.split(":", 1)[0].replace("\\", "/")
    return source == ".gitignore" or source.endswith("/.gitignore")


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
    missing = [s for s in REQUIRED_IGNORED_ENV_SAMPLES if not is_ignored_by_local_gitignore(repo, s)]
    if missing:
        if not (repo / ".gitignore").is_file() and len(missing) == len(REQUIRED_IGNORED_ENV_SAMPLES):
            errors.append({"code": "missing-gitignore", "message": "No repository .gitignore covers .env files."})
        else:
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

    # 4. Scan file contents for hardcoded secrets (ERROR)
    for rel in content_files:
        full = repo / rel
        if not full.is_file() or is_binary_file(full):
            continue

        ext = full.suffix.lower()
        scan_generic_creds = ext != ".md" and full.name.lower() != ".env.example" and not is_test_path(rel)

        try:
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for idx, line in enumerate(text.splitlines(), start=1):
            for code, pattern in HIGH_CONFIDENCE_SECRET_PATTERNS:
                if pattern.search(line):
                    errors.append(
                        {
                            "code": f"secret-{code}",
                            "path": f"{rel}:{idx}",
                            "message": f"Potential hardcoded secret ({code}) at {rel}:{idx}",
                        }
                    )
            if scan_generic_creds:
                for code, pattern in GENERIC_CREDENTIAL_PATTERNS:
                    match = pattern.search(line)
                    if match and not is_placeholder_value(match.group(1)):
                        errors.append(
                            {
                                "code": f"secret-{code}",
                                "path": f"{rel}:{idx}",
                                "message": f"Potential hardcoded secret ({code}) at {rel}:{idx}",
                            }
                        )

    # 5. Optional gitleaks full-history scan (ERROR on findings/timeout/error)
    gitleaks_bin = shutil.which("gitleaks")
    if gitleaks_bin:
        try:
            gl = subprocess.run(
                [gitleaks_bin, "git", str(repo), "--no-banner", "--redact", "--exit-code", "1"],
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
                    errors.append({"code": "gitleaks", "message": f"{msg} Details: {excerpt}" if excerpt else msg})
                else:
                    info["gitleaks"] = "error"
                    msg = f"gitleaks exited with code {gl.returncode}."
                    errors.append({"code": "gitleaks-error", "message": f"{msg} Details: {excerpt}" if excerpt else msg})
        except subprocess.TimeoutExpired:
            info["gitleaks"] = "timeout"
            errors.append({"code": "gitleaks-timeout", "message": "gitleaks timed out after 60s."})
    else:
        info["gitleaks"] = "not_installed"
        warnings.append(
            {
                "code": "gitleaks-not-installed",
                "message": "gitleaks is not installed; full git-history secret scan was skipped.",
            }
        )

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
