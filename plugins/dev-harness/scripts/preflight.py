#!/usr/bin/env python3
"""Deterministic pre-submission repository hygiene audit (delegates secrets to gitleaks)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REQUIRED_IGNORED_ENV_SAMPLES = (".env", ".env.local", ".env.production")
JUNK_DIR_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "venv"}
JUNK_FILENAMES = {".ds_store", "thumbs.db"}
JUNK_EXTENSIONS = {".pyc", ".pyo", ".tmp", ".bak", ".swp", ".orig", ".log"}
TEMPLATE_FILES = ("AGENTS.md", ".agents", ".githooks", "RUBRIC_CHECKLIST.md")


def run_git(repo: Path, args: list[str], *, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git", "-c", "core.quotePath=false", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["git", *args], 124, "", f"git {' '.join(args)} timed out after {timeout}s")
    except OSError as exc:
        return subprocess.CompletedProcess(["git", *args], 127, "", str(exc))


def is_forbidden_env_path(rel_path: str) -> bool:
    base = os.path.basename(rel_path.replace("\\", "/")).lower()
    return base != ".env.example" and (base == ".env" or base.startswith(".env."))


def is_junk_path(rel_path: str) -> bool:
    parts = [p.lower() for p in rel_path.replace("\\", "/").split("/")]
    return any(p in JUNK_DIR_PARTS for p in parts[:-1]) or parts[-1] in JUNK_FILENAMES or os.path.splitext(parts[-1])[1] in JUNK_EXTENSIONS


def is_ignored_by_local_gitignore(repo: Path, sample: str) -> bool:
    proc = run_git(repo, ["-c", "core.excludesFile=", "check-ignore", "-v", "--no-index", sample])
    if proc.returncode != 0 or not proc.stdout.splitlines():
        return False
    source = proc.stdout.splitlines()[0].split(":", 1)[0].replace("\\", "/")
    return source == ".gitignore" or source.endswith("/.gitignore")


def scan_repo(repo: Path) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    info: dict[str, Any] = {}

    inside = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    if inside.returncode != 0:
        errors.append({"code": "git-timeout" if inside.returncode == 124 else "not-git-repo", "message": inside.stderr or f"{repo} is not a Git repository."})
        return {"errors": errors, "warnings": warnings, "info": info}

    ls_proc = run_git(repo, ["ls-files", "-z"])
    tracked = [p for p in ls_proc.stdout.split("\x00") if p] if ls_proc.returncode == 0 else []
    info["trackedFiles"] = len(tracked)

    for rel in tracked:
        if is_forbidden_env_path(rel):
            errors.append({"code": "tracked-env", "path": rel, "message": f"Environment secret file is tracked by Git: {rel}"})
        if is_junk_path(rel):
            errors.append({"code": "tracked-junk", "path": rel, "message": f"Tracked build/cache/temporary artifact: {rel}"})

    missing = [s for s in REQUIRED_IGNORED_ENV_SAMPLES if not is_ignored_by_local_gitignore(repo, s)]
    if missing:
        if not (repo / ".gitignore").is_file() and len(missing) == len(REQUIRED_IGNORED_ENV_SAMPLES):
            errors.append({"code": "missing-gitignore", "message": "No repository .gitignore covers .env files."})
        else:
            errors.append({"code": "env-not-ignored", "path": ".gitignore", "message": f"Not ignored by local .gitignore: {', '.join(missing)}."})

    if gitleaks_bin := shutil.which("gitleaks"):
        try:
            gl = subprocess.run([gitleaks_bin, "git", str(repo), "--no-banner", "--redact", "--exit-code", "1"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60)
            if gl.returncode == 0:
                info["gitleaks"] = "clean"
            else:
                excerpt = " | ".join(ln.strip() for ln in (gl.stdout + "\n" + gl.stderr).splitlines() if ln.strip())[:600]
                is_find = gl.returncode == 1
                info["gitleaks"] = "findings" if is_find else "error"
                msg = "gitleaks detected potential secrets in repository/history." if is_find else f"gitleaks exited with code {gl.returncode}."
                errors.append({"code": "gitleaks" if is_find else "gitleaks-error", "message": f"{msg} Details: {excerpt}" if excerpt else msg})
        except subprocess.TimeoutExpired:
            info["gitleaks"] = "timeout"
            errors.append({"code": "gitleaks-timeout", "message": "gitleaks timed out after 60s."})
    else:
        info["gitleaks"] = "not_installed"
        warnings.append({"code": "gitleaks-not-installed", "message": "gitleaks is not installed; git-history secret scan skipped."})

    if (repo / ".githooks" / "pre-commit").is_file():
        hp = run_git(repo, ["config", "--get", "core.hooksPath"]).stdout.strip()
        info["coreHooksPath"] = hp or None
        configured = (Path(hp) if Path(hp).is_absolute() else (repo / hp)).resolve() if hp else None
        if configured != (repo / ".githooks").resolve():
            warnings.append({"code": "githooks-inactive", "message": "Local Git hooks inactive. Run: git config core.hooksPath .githooks"})

    if dirty := [ln for ln in run_git(repo, ["status", "--short"]).stdout.splitlines() if ln.strip()]:
        warnings.append({"code": "dirty-working-tree", "message": f"Working tree has {len(dirty)} uncommitted change(s)."})
    if present := [n for n in TEMPLATE_FILES if (repo / n).exists()]:
        warnings.append({"code": "template-files-present", "message": f"Workflow/template files present ({', '.join(present)}): confirm keep/exclude for submission."})
    if (repo / ".env").is_file() and not (repo / ".env.example").is_file():
        warnings.append({"code": "missing-env-example", "message": "Local .env exists without a corresponding .env.example."})
    return {"errors": errors, "warnings": warnings, "info": info}


def format_text(result: dict[str, Any]) -> str:
    errors, warnings, info = result["errors"], result["warnings"], result["info"]
    lines = [f"Preflight: {len(errors)} ERROR(s), {len(warnings)} WARNING(s) (tracked={info.get('trackedFiles', 0)}, gitleaks={info.get('gitleaks', 'n/a')})"]
    if errors:
        lines.extend(["\nERRORS (blocking):", *(f"  - [{e['code']}] {e['message']}" for e in errors)])
    if warnings:
        lines.extend(["\nWARNINGS (review):", *(f"  - [{w['code']}] {w['message']}" for w in warnings)])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic pre-submission repository hygiene audit.")
    parser.add_argument("--cwd", default=".", help="Repository path to inspect (default: .)")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    args = parser.parse_args(argv)
    result = scan_repo(Path(args.cwd).resolve())
    sys.stdout.write((json.dumps(result, indent=2, ensure_ascii=False) if args.json else format_text(result)) + "\n")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
