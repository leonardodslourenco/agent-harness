#!/usr/bin/env python3
"""Unified verification runner (CLI + CI + Antigravity Stop hook).

Reads project verification commands (`build -> lint -> test`) from
`.agents/verify.json`, executes them in order (fail-fast), and returns only a
short tail of output on failure to keep agent context clean.

Usage:
- CLI / CI:  python3 .agents/scripts/verify.py [--cwd DIR] [--config PATH] [--json]
- Stop hook: python3 scripts/verify.py --stop-hook   (reads Stop JSON on stdin)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_REL = Path(".agents") / "verify.json"
DEFAULT_TAIL_LINES = 40
DEFAULT_TIMEOUT_SECONDS = 180
MAX_TAIL_CHARS = 4000
DOC_ONLY_EXTS = {".md", ".txt", ".rst"}


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def tail_output(text: str, max_lines: int) -> str:
    lines = text.splitlines()
    if not lines:
        return "(no output)"
    clipped = lines[-max_lines:] if len(lines) > max_lines else lines
    body = "\n".join(clipped)
    if len(body) > MAX_TAIL_CHARS:
        body = "...[truncated]\n" + body[-MAX_TAIL_CHARS:]
    elif len(lines) > max_lines:
        body = f"... ({len(lines) - max_lines} earlier line(s) omitted)\n" + body
    return body


def load_config(config_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not config_path.is_file():
        return None, None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Failed to parse {config_path}: {exc}"
    if not isinstance(data, dict):
        return None, f"Invalid config in {config_path}: root must be a JSON object."

    raw_steps = data.get("steps", [])
    if not isinstance(raw_steps, list):
        return None, f"Invalid config in {config_path}: 'steps' must be a list."

    tail_lines = data.get("tailLines", DEFAULT_TAIL_LINES)
    timeout_s = data.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)
    if not isinstance(tail_lines, int) or tail_lines <= 0:
        return None, f"Invalid config in {config_path}: 'tailLines' must be a positive integer."
    if not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        return None, f"Invalid config in {config_path}: 'timeoutSeconds' must be positive."

    steps: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_steps):
        if isinstance(entry, str) and entry.strip():
            steps.append({"name": entry.strip().split()[0], "command": entry.strip(), "cwd": None, "timeoutSeconds": timeout_s})
        elif isinstance(entry, dict) and isinstance(entry.get("command"), str) and entry["command"].strip():
            name = entry.get("name")
            step_name = name.strip() if isinstance(name, str) and name.strip() else f"step-{idx + 1}"
            step_cwd = entry.get("cwd")
            if step_cwd is not None and not isinstance(step_cwd, str):
                return None, f"Invalid config in {config_path}: step '{step_name}' cwd must be a string."
            step_to = entry.get("timeoutSeconds", timeout_s)
            if not isinstance(step_to, (int, float)) or step_to <= 0:
                return None, f"Invalid config in {config_path}: step '{step_name}' timeoutSeconds must be positive."
            steps.append({"name": step_name, "command": entry["command"].strip(), "cwd": step_cwd, "timeoutSeconds": step_to})
        else:
            return None, f"Invalid step #{idx + 1} in {config_path}: expected string or object with 'command'."

    return {
        "steps": steps,
        "tailLines": tail_lines,
        "timeoutSeconds": timeout_s,
        "runWhenClean": bool(data.get("runWhenClean", False)),
    }, None


def run_verification(repo: Path, config: dict[str, Any], *, tail_override: int | None = None) -> dict[str, Any]:
    steps: list[dict[str, Any]] = config["steps"]
    tail_lines = tail_override or config["tailLines"]
    if not steps:
        return {"status": "skipped", "reason": "No verification steps configured in .agents/verify.json.", "results": []}

    results: list[dict[str, Any]] = []
    for step in steps:
        step_cwd = (repo / step["cwd"]).resolve() if step["cwd"] else repo
        start = time.monotonic()
        try:
            proc = subprocess.run(
                step["command"],
                shell=True,
                cwd=str(step_cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=step["timeoutSeconds"],
            )
            elapsed = round(time.monotonic() - start, 2)
            passed = proc.returncode == 0
            entry: dict[str, Any] = {
                "name": step["name"],
                "command": step["command"],
                "returncode": proc.returncode,
                "elapsedSeconds": elapsed,
                "passed": passed,
            }
            if not passed:
                entry["tail"] = tail_output(proc.stdout or "", tail_lines)
                results.append(entry)
                return {"status": "failed", "failedStep": entry, "results": results}
            results.append(entry)
        except subprocess.TimeoutExpired as exc:
            elapsed = round(time.monotonic() - start, 2)
            raw_out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", "replace") if exc.stdout else "")
            entry = {
                "name": step["name"],
                "command": step["command"],
                "returncode": 124,
                "elapsedSeconds": elapsed,
                "passed": False,
                "tail": f"Step timed out after {step['timeoutSeconds']}s.\n" + tail_output(raw_out, tail_lines),
            }
            results.append(entry)
            return {"status": "failed", "failedStep": entry, "results": results}
        except OSError as exc:
            elapsed = round(time.monotonic() - start, 2)
            entry = {
                "name": step["name"],
                "command": step["command"],
                "returncode": 127,
                "elapsedSeconds": elapsed,
                "passed": False,
                "tail": str(exc),
            }
            results.append(entry)
            return {"status": "failed", "failedStep": entry, "results": results}

    return {"status": "passed", "results": results}


def has_non_doc_changes(repo: Path) -> bool:
    """Return True if working tree has modified/untracked non-doc files (or if not a git repo)."""
    try:
        inside = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=5,
        )
        if inside.returncode != 0:
            return True
        st = subprocess.run(
            ["git", "-C", str(repo), "-c", "core.quotePath=false", "status", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=10,
        )
        if st.returncode != 0:
            return True
    except (OSError, subprocess.TimeoutExpired):
        return True

    for line in st.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        raw = raw.strip('"')
        if Path(raw).suffix.lower() not in DOC_ONLY_EXTS:
            return True
    return False


def handle_stop_hook(config_override: Path | None = None) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        if not isinstance(payload, dict):
            emit_json({"decision": "stop"})
            return 0

        # Only enforce on normal turn completion, when idle, and at most once per turn.
        reason = payload.get("terminationReason")
        if reason not in (None, "", "NO_TOOL_CALL"):
            emit_json({"decision": "stop"})
            return 0
        if payload.get("continuationActive"):
            emit_json({"decision": "stop"})
            return 0
        if payload.get("fullyIdle") is False:
            emit_json({"decision": "stop"})
            return 0

        wp = payload.get("workspacePaths")
        base = payload.get("cwd") or (wp[0] if isinstance(wp, list) and wp else str(Path(__file__).resolve().parents[2]))
        repo = Path(str(base)).resolve()
        cfg_path = config_override or (repo / DEFAULT_CONFIG_REL)
        config, err = load_config(cfg_path)
        if err:
            emit_json({"decision": "continue", "reason": f"Verification config error: {err}"})
            return 0
        if not config or not config["steps"]:
            emit_json({"decision": "stop"})
            return 0
        if not config["runWhenClean"] and not has_non_doc_changes(repo):
            emit_json({"decision": "stop"})
            return 0

        report = run_verification(repo, config)
        if report["status"] == "failed":
            failed = report["failedStep"]
            msg = (
                f"Verification failed on step '{failed['name']}' "
                f"(exit {failed['returncode']}, {failed['elapsedSeconds']}s).\n"
                f"Command: {failed['command']}\n"
                f"Fix the errors below and re-run verification before finishing:\n\n"
                f"{failed['tail']}"
            )
            emit_json({"decision": "continue", "reason": msg})
            return 0
        emit_json({"decision": "stop"})
        return 0
    except BaseException:  # noqa: BLE001 — never trap the agent in an infinite Stop loop
        emit_json({"decision": "stop"})
        return 0


def format_text(report: dict[str, Any]) -> str:
    if report["status"] == "skipped":
        return report["reason"]
    lines = []
    for r in report["results"]:
        tag = "PASS" if r["passed"] else f"FAIL (exit {r['returncode']})"
        lines.append(f"[{tag}] {r['name']} ({r['elapsedSeconds']}s)")
        if not r["passed"] and r.get("tail"):
            lines.append(r["tail"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run project verification steps from .agents/verify.json.")
    parser.add_argument("--cwd", default=".", help="Repository root directory (default: .)")
    parser.add_argument("--config", default=None, help="Path to verify.json (default: <cwd>/.agents/verify.json)")
    parser.add_argument("--tail", type=int, default=None, help="Override maximum output lines shown on failure.")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    parser.add_argument("--stop-hook", action="store_true", help="Run as an Antigravity Stop hook (stdin/stdout JSON).")
    args = parser.parse_args(argv)

    cfg_override = Path(args.config).resolve() if args.config else None
    if args.stop_hook:
        return handle_stop_hook(cfg_override)

    repo = Path(args.cwd).resolve()
    cfg_path = cfg_override or (repo / DEFAULT_CONFIG_REL)
    config, err = load_config(cfg_path)
    if err:
        if args.json:
            emit_json({"status": "error", "error": err})
        else:
            sys.stderr.write(f"ERROR: {err}\n")
        return 1

    if config is None:
        report: dict[str, Any] = {
            "status": "skipped",
            "reason": f"No verification config found at {cfg_path} (skipped).",
            "results": [],
        }
    else:
        report = run_verification(repo, config, tail_override=args.tail)

    if args.json:
        emit_json(report)
    else:
        sys.stdout.write(format_text(report) + "\n")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
