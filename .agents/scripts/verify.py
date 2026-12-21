#!/usr/bin/env python3
"""Unified verification runner (CLI + CI + Antigravity Stop / SessionStart hooks).

Reads project verification commands (`build -> lint -> test`) from
`.agents/verify.json`, executes them in order (fail-fast), enforces a bounded
timeout budget with process-tree cleanup, and returns only a short output tail
on failure to keep agent context clean.

Usage:
- CLI / CI:      python3 .agents/scripts/verify.py [--cwd DIR] [--require-steps-if-code] [--json]
- Stop hook:     python3 scripts/verify.py --stop-hook       (reads Stop JSON on stdin)
- PostToolUse:   python3 scripts/verify.py --mark-edited     (reads PostToolUse JSON on stdin)
- SessionStart:  python3 scripts/verify.py --session-start   (reads SessionStart JSON on stdin)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_REL = Path(".agents") / "verify.json"
DEFAULT_TAIL_LINES = 40
DEFAULT_STEP_TIMEOUT_SECONDS = 60
DEFAULT_STOP_BUDGET_SECONDS = 150
DEFAULT_MAX_CONTINUATIONS = 2
MAX_TAIL_CHARS = 4000
MAX_UNTRACKED_FOR_FINGERPRINT = 500
VERIFY_CACHE_FILE = "workflow-verify-ok"
TURN_EDITED_FILE = "workflow-turn-edited"

NON_CODE_EXTS = {
    ".md", ".txt", ".rst", ".adoc", ".pdf",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
    ".docx", ".pptx", ".odt", ".drawio",
}
VENDOR_DIR_PARTS = {
    ".venv", "venv", "node_modules", "dist", "build",
    "target", ".tox", ".gradle", ".git", "__pycache__",
}
NON_APP_PREFIXES = (".agents/", ".githooks/", ".github/")
NON_APP_ROOT_FILES = {
    "agents.md",
    "rubric_checklist.md",
    "readme.md",
    "license",
    "license.md",
    ".gitignore",
    ".gitattributes",
    ".env.example",
    ".editorconfig",
}


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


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


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=5,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _run_shell_command(command: str, cwd: Path, timeout_s: float) -> tuple[int, str, bool]:
    """Run a shell command with timeout and clean process-tree termination."""
    kwargs: dict[str, Any] = {
        "shell": True,
        "cwd": str(cwd),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return proc.returncode, out or "", False
    except subprocess.TimeoutExpired as exc:
        _kill_process_tree(proc)
        try:
            out, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            raw = exc.output
            out = raw if isinstance(raw, str) else (raw.decode("utf-8", "replace") if raw else "")
        return 124, out or "", True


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
    timeout_s = data.get("timeoutSeconds", DEFAULT_STEP_TIMEOUT_SECONDS)
    total_timeout_s = data.get("totalTimeoutSeconds")
    max_continuations = data.get("maxContinuations", DEFAULT_MAX_CONTINUATIONS)

    if not _is_int(tail_lines) or tail_lines <= 0:
        return None, f"Invalid config in {config_path}: 'tailLines' must be a positive integer."
    if not _is_number(timeout_s) or timeout_s <= 0:
        return None, f"Invalid config in {config_path}: 'timeoutSeconds' must be positive."
    if total_timeout_s is not None and (not _is_number(total_timeout_s) or total_timeout_s <= 0):
        return None, f"Invalid config in {config_path}: 'totalTimeoutSeconds' must be positive."
    if not _is_int(max_continuations) or max_continuations < 0:
        return None, f"Invalid config in {config_path}: 'maxContinuations' must be a non-negative integer."

    steps: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_steps):
        if isinstance(entry, str) and entry.strip():
            cmd = entry.strip()
            steps.append({"name": cmd.split()[0], "command": cmd, "cwd": None, "timeoutSeconds": timeout_s})
        elif isinstance(entry, dict) and isinstance(entry.get("command"), str) and entry["command"].strip():
            name = entry.get("name")
            step_name = name.strip() if isinstance(name, str) and name.strip() else f"step-{idx + 1}"
            step_cwd = entry.get("cwd")
            if step_cwd is not None and not isinstance(step_cwd, str):
                return None, f"Invalid config in {config_path}: step '{step_name}' cwd must be a string."
            step_to = entry.get("timeoutSeconds", timeout_s)
            if not _is_number(step_to) or step_to <= 0:
                return None, f"Invalid config in {config_path}: step '{step_name}' timeoutSeconds must be positive."
            steps.append(
                {"name": step_name, "command": entry["command"].strip(), "cwd": step_cwd, "timeoutSeconds": step_to}
            )
        else:
            return None, f"Invalid step #{idx + 1} in {config_path}: expected string or object with 'command'."

    return {
        "steps": steps,
        "tailLines": tail_lines,
        "timeoutSeconds": timeout_s,
        "totalTimeoutSeconds": total_timeout_s,
        "maxContinuations": max_continuations,
        "runWhenClean": bool(data.get("runWhenClean", False)),
    }, None


def run_verification(
    repo: Path,
    config: dict[str, Any],
    *,
    tail_override: int | None = None,
    total_budget: float | None = None,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = config["steps"]
    tail_lines = tail_override or config["tailLines"]
    if not steps:
        return {"status": "skipped", "reason": "No verification steps configured in .agents/verify.json.", "results": []}

    effective_budget = total_budget if total_budget is not None else config.get("totalTimeoutSeconds")
    overall_start = time.monotonic()
    results: list[dict[str, Any]] = []

    for step in steps:
        step_timeout = float(step["timeoutSeconds"])
        if effective_budget is not None:
            remaining = float(effective_budget) - (time.monotonic() - overall_start)
            if remaining <= 0.1:
                entry: dict[str, Any] = {
                    "name": step["name"],
                    "command": step["command"],
                    "returncode": 124,
                    "elapsedSeconds": round(time.monotonic() - overall_start, 2),
                    "passed": False,
                    "tail": f"Total verification timeout budget ({effective_budget}s) exceeded before step '{step['name']}'.",
                }
                results.append(entry)
                return {"status": "failed", "failedStep": entry, "results": results}
            step_timeout = min(step_timeout, remaining)

        step_cwd = (repo / step["cwd"]).resolve() if step["cwd"] else repo
        start = time.monotonic()
        try:
            rc, out, timed_out = _run_shell_command(step["command"], step_cwd, step_timeout)
            elapsed = round(time.monotonic() - start, 2)
            passed = rc == 0 and not timed_out
            entry = {
                "name": step["name"],
                "command": step["command"],
                "returncode": rc,
                "elapsedSeconds": elapsed,
                "passed": passed,
            }
            if timed_out:
                entry["tail"] = f"Step timed out after {round(step_timeout, 2)}s.\n" + tail_output(out, tail_lines)
                results.append(entry)
                return {"status": "failed", "failedStep": entry, "results": results}
            if not passed:
                entry["tail"] = tail_output(out, tail_lines)
                results.append(entry)
                return {"status": "failed", "failedStep": entry, "results": results}
            results.append(entry)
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


def _run_git(repo: Path, args: list[str], *, timeout: int = 10) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _is_application_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return False
    if any(norm.startswith(prefix) for prefix in NON_APP_PREFIXES):
        return False
    if norm.lower() in NON_APP_ROOT_FILES:
        return False
    return Path(norm).suffix.lower() not in NON_CODE_EXTS


def has_application_code(repo: Path) -> bool:
    """Return True if tracked repository files include non-template, non-doc files."""
    proc = _run_git(repo, ["ls-files", "-z"])
    if proc is None or proc.returncode != 0:
        return False
    return any(_is_application_file(p) for p in proc.stdout.split("\x00") if p)


def _dir_has_code_file(root: Path) -> bool:
    if not root.is_dir():
        return False
    for _dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in VENDOR_DIR_PARTS]
        for name in filenames:
            if Path(name).suffix.lower() not in NON_CODE_EXTS:
                return True
    return False


def has_non_doc_changes(repo: Path) -> bool:
    """Return True if working tree has modified/untracked non-doc files (or if not a git repo)."""
    inside = _run_git(repo, ["rev-parse", "--is-inside-work-tree"], timeout=5)
    if inside is None or inside.returncode != 0:
        return True
    st = _run_git(repo, ["status", "--porcelain"], timeout=10)
    if st is None or st.returncode != 0:
        return True

    for line in st.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        raw = raw.strip('"')
        if raw.endswith("/"):
            if _dir_has_code_file(repo / raw.rstrip("/")):
                return True
        elif Path(raw).suffix.lower() not in NON_CODE_EXTS:
            return True
    return False


def _git_dir(repo: Path) -> Path | None:
    proc = _run_git(repo, ["rev-parse", "--git-dir"], timeout=5)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return None
    raw = Path(proc.stdout.strip())
    return raw if raw.is_absolute() else (repo / raw).resolve()


def _read_state_json(git_dir: Path | None, filename: str) -> dict[str, Any] | None:
    if git_dir is None:
        return None
    path = git_dir / filename
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_state_json(git_dir: Path | None, filename: str, data: dict[str, Any]) -> None:
    if git_dir is None:
        return
    try:
        (git_dir / filename).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _clear_state_file(git_dir: Path | None, filename: str) -> None:
    if git_dir is None:
        return
    try:
        (git_dir / filename).unlink(missing_ok=True)
    except OSError:
        pass


def _turn_key(payload: dict[str, Any]) -> str | None:
    conv = payload.get("conversationId")
    user_input = payload.get("lastUserInput")
    if not isinstance(conv, str) or not conv:
        return None
    raw = f"{conv}\x00{user_input if isinstance(user_input, str) else ''}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def _expand_untracked(repo: Path, rel: str, out: list[str]) -> bool:
    """Append non-vendor untracked files under `rel` to `out`; returns False if cap exceeded."""
    clean = rel.replace("\\", "/")
    if any(part.lower() in VENDOR_DIR_PARTS for part in clean.rstrip("/").split("/")):
        return True
    target = repo / clean.rstrip("/")
    if clean.endswith("/") or target.is_dir():
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in dirnames if d.lower() not in VENDOR_DIR_PARTS]
            for name in filenames:
                rel_file = (Path(dirpath) / name).relative_to(repo).as_posix()
                out.append(rel_file)
                if len(out) > MAX_UNTRACKED_FOR_FINGERPRINT:
                    return False
    elif target.is_file():
        out.append(clean)
        if len(out) > MAX_UNTRACKED_FOR_FINGERPRINT:
            return False
    return True


def repo_fingerprint(repo: Path, config_path: Path) -> str | None:
    """Compute a commit-invariant content fingerprint of the repository + verify.json."""
    ls_proc = _run_git(repo, ["ls-files", "-s", "-z"], timeout=10)
    st_proc = _run_git(repo, ["status", "--porcelain", "-z"], timeout=10)
    if ls_proc is None or st_proc is None or ls_proc.returncode != 0 or st_proc.returncode != 0:
        return None

    blobs: dict[str, str] = {}
    for entry in ls_proc.stdout.split("\x00"):
        if not entry or "\t" not in entry:
            continue
        meta, rel = entry.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 2:
            blobs[rel.replace("\\", "/")] = parts[1]

    dirty_paths: list[str] = []
    status_items = st_proc.stdout.split("\x00")
    i = 0
    while i < len(status_items):
        entry = status_items[i]
        i += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        rel = entry[3:].replace("\\", "/")
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            if i < len(status_items):
                blobs.pop(status_items[i].replace("\\", "/"), None)
                i += 1
        if xy == "??":
            if not _expand_untracked(repo, rel, dirty_paths):
                return None
        elif (repo / rel).is_file():
            dirty_paths.append(rel)
        else:
            blobs.pop(rel, None)

    unique_dirty = sorted({p for p in dirty_paths if "\n" not in p})
    if unique_dirty:
        try:
            ho = subprocess.run(
                ["git", "-C", str(repo), "hash-object", "--stdin-paths"],
                input="\n".join(unique_dirty) + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        hashes = ho.stdout.splitlines()
        if ho.returncode != 0 or len(hashes) != len(unique_dirty):
            return None
        for rel, sha in zip(unique_dirty, hashes, strict=True):
            blobs[rel] = sha.strip()

    digest = hashlib.sha256()
    if config_path.is_file():
        try:
            digest.update(b"CFG\x00" + config_path.read_bytes() + b"\x00")
        except OSError:
            pass
    for rel in sorted(blobs):
        digest.update(f"{rel}\x00{blobs[rel]}\n".encode("utf-8", errors="replace"))
    return digest.hexdigest()


def _record_verified_pass(repo: Path, config_path: Path) -> None:
    git_dir = _git_dir(repo)
    fp = repo_fingerprint(repo, config_path)
    if git_dir is not None and fp is not None:
        _write_state_json(git_dir, VERIFY_CACHE_FILE, {"fingerprint": fp})


def _is_already_verified(repo: Path, config_path: Path) -> bool:
    git_dir = _git_dir(repo)
    cached = _read_state_json(git_dir, VERIFY_CACHE_FILE)
    if not cached or not isinstance(cached.get("fingerprint"), str):
        return False
    current = repo_fingerprint(repo, config_path)
    return current is not None and current == cached["fingerprint"]


def handle_mark_edited() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        if not isinstance(payload, dict) or payload.get("error"):
            emit_json({})
            return 0

        tool_call = payload.get("toolCall")
        args = tool_call.get("args") if isinstance(tool_call, dict) else None
        target = None
        if isinstance(args, dict):
            for key in ("Path", "path", "TargetFile", "targetFile", "FilePath", "filePath"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    target = val.strip()
                    break

        if target and Path(target).suffix.lower() in NON_CODE_EXTS:
            emit_json({})
            return 0

        tkey = _turn_key(payload)
        if tkey:
            repo = _repo_from_payload(payload)
            _write_state_json(_git_dir(repo), TURN_EDITED_FILE, {"turnKey": tkey})
        emit_json({})
        return 0
    except BaseException:  # noqa: BLE001 — never disrupt tool execution
        emit_json({})
        return 0


def _repo_from_payload(payload: dict[str, Any]) -> Path:
    wp = payload.get("workspacePaths")
    base = payload.get("cwd") or (
        wp[0] if isinstance(wp, list) and wp else str(Path(__file__).resolve().parents[2])
    )
    return Path(str(base)).resolve()


def _githooks_inactive(repo: Path) -> bool:
    if not (repo / ".githooks" / "pre-commit").is_file():
        return False
    proc = _run_git(repo, ["config", "--get", "core.hooksPath"], timeout=5)
    hooks_path = proc.stdout.strip() if proc and proc.returncode == 0 else ""
    if not hooks_path:
        return True
    expected = (repo / ".githooks").resolve()
    configured = (Path(hooks_path) if Path(hooks_path).is_absolute() else (repo / hooks_path)).resolve()
    return configured != expected


def handle_session_start(config_override: Path | None = None) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            emit_json({})
            return 0

        repo = _repo_from_payload(payload)
        reminders: list[str] = []

        if _githooks_inactive(repo):
            reminders.append("Local Git hooks are inactive. Run: `git config core.hooksPath .githooks`.")

        cfg_path = config_override or (repo / DEFAULT_CONFIG_REL)
        config, err = load_config(cfg_path)
        if err:
            reminders.append(f"Verification config error: {err}")
        elif (config is None or not config["steps"]) and has_application_code(repo):
            reminders.append(
                "Repository has application code but `.agents/verify.json` has no steps configured; "
                "add build/lint/test commands so Stop hook and CI can verify changes."
            )

        if not reminders:
            emit_json({})
            return 0

        msg = "Workflow setup check:\n" + "\n".join(f"- {item}" for item in reminders)
        emit_json({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]})
        return 0
    except BaseException:  # noqa: BLE001 — never block session startup
        emit_json({})
        return 0


def handle_stop_hook(config_override: Path | None = None) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        if not isinstance(payload, dict):
            emit_json({"decision": "stop"})
            return 0

        reason = payload.get("terminationReason")
        if reason not in (None, "", "NO_TOOL_CALL"):
            emit_json({"decision": "stop"})
            return 0
        if payload.get("fullyIdle") is False:
            emit_json({"decision": "stop"})
            return 0

        repo = _repo_from_payload(payload)
        git_dir = _git_dir(repo)
        cfg_path = config_override or (repo / DEFAULT_CONFIG_REL)
        config, err = load_config(cfg_path)

        exec_num = payload.get("executionNum")
        max_cont = config["maxContinuations"] if config else DEFAULT_MAX_CONTINUATIONS
        if _is_int(exec_num):
            if exec_num >= max_cont:
                _clear_state_file(git_dir, TURN_EDITED_FILE)
                emit_json({"decision": "stop"})
                return 0
        elif payload.get("continuationActive"):
            _clear_state_file(git_dir, TURN_EDITED_FILE)
            emit_json({"decision": "stop"})
            return 0

        if err:
            emit_json({"decision": "continue", "reason": f"Verification config error: {err}"})
            return 0
        if not config or not config["steps"]:
            _clear_state_file(git_dir, TURN_EDITED_FILE)
            emit_json({"decision": "stop"})
            return 0

        if not config["runWhenClean"]:
            tkey = _turn_key(payload)
            if tkey is not None:
                turn_state = _read_state_json(git_dir, TURN_EDITED_FILE)
                turn_edited = isinstance(turn_state, dict) and turn_state.get("turnKey") == tkey
                if not turn_edited and not payload.get("continuationActive"):
                    emit_json({"decision": "stop"})
                    return 0
            elif not has_non_doc_changes(repo):
                emit_json({"decision": "stop"})
                return 0

        if _is_already_verified(repo, cfg_path):
            _clear_state_file(git_dir, TURN_EDITED_FILE)
            emit_json({"decision": "stop"})
            return 0

        budget = config["totalTimeoutSeconds"] or DEFAULT_STOP_BUDGET_SECONDS
        report = run_verification(repo, config, total_budget=min(float(budget), float(DEFAULT_STOP_BUDGET_SECONDS)))
        if report["status"] == "failed":
            failed = report["failedStep"]
            attempt_note = ""
            if _is_int(exec_num):
                attempt_note = f" [attempt {exec_num + 1}/{max_cont}]"
                if exec_num + 1 == max_cont:
                    attempt_note += " (final automatic retry — if still blocked, report clearly to the user)"
            msg = (
                f"Verification failed on step '{failed['name']}' "
                f"(exit {failed['returncode']}, {failed['elapsedSeconds']}s){attempt_note}.\n"
                f"Command: {failed['command']}\n"
                f"Fix the errors below and re-run verification before finishing:\n\n"
                f"{failed['tail']}"
            )
            emit_json({"decision": "continue", "reason": msg})
            return 0
        if report["status"] == "passed":
            _record_verified_pass(repo, cfg_path)
        _clear_state_file(git_dir, TURN_EDITED_FILE)
        emit_json({"decision": "stop"})
        return 0
    except BaseException:  # noqa: BLE001 — never trap the agent in an infinite Stop loop
        emit_json({"decision": "stop"})
        return 0


def format_text(report: dict[str, Any]) -> str:
    if report["status"] == "skipped":
        return report["reason"]
    if report["status"] == "error":
        return f"ERROR: {report['error']}"
    lines = []
    for r in report.get("results", []):
        tag = "PASS" if r["passed"] else f"FAIL (exit {r['returncode']})"
        lines.append(f"[{tag}] {r['name']} ({r['elapsedSeconds']}s)")
        if not r["passed"] and r.get("tail"):
            lines.append(r["tail"])
    if not lines and report.get("reason"):
        lines.append(report["reason"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run project verification steps from .agents/verify.json.")
    parser.add_argument("--cwd", default=".", help="Repository root directory (default: .)")
    parser.add_argument("--config", default=None, help="Path to verify.json (default: <cwd>/.agents/verify.json)")
    parser.add_argument("--tail", type=int, default=None, help="Override maximum output lines shown on failure.")
    parser.add_argument(
        "--require-steps-if-code",
        action="store_true",
        help="Fail (exit 1) when application code exists in the repo but .agents/verify.json has no steps.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    parser.add_argument("--stop-hook", action="store_true", help="Run as an Antigravity Stop hook (stdin/stdout JSON).")
    parser.add_argument(
        "--mark-edited",
        action="store_true",
        help="Run as an Antigravity PostToolUse hook to record code edits for the current turn.",
    )
    parser.add_argument(
        "--session-start",
        action="store_true",
        help="Run as an Antigravity SessionStart hook (stdin/stdout JSON).",
    )
    args = parser.parse_args(argv)

    cfg_override = Path(args.config).resolve() if args.config else None
    if args.stop_hook:
        return handle_stop_hook(cfg_override)
    if args.mark_edited:
        return handle_mark_edited()
    if args.session_start:
        return handle_session_start(cfg_override)

    repo = Path(args.cwd).resolve()
    cfg_path = cfg_override or (repo / DEFAULT_CONFIG_REL)
    config, err = load_config(cfg_path)
    if err:
        if args.json:
            emit_json({"status": "error", "error": err})
        else:
            sys.stderr.write(f"ERROR: {err}\n")
        return 1

    if config is None or not config["steps"]:
        if args.require_steps_if_code and has_application_code(repo):
            report: dict[str, Any] = {
                "status": "failed",
                "reason": (
                    "Application code detected, but `.agents/verify.json` has no verification steps configured. "
                    "Add your build/lint/test commands to `.agents/verify.json`."
                ),
                "results": [],
            }
        else:
            reason = (
                f"No verification config found at {cfg_path} (skipped)."
                if config is None
                else "No verification steps configured in .agents/verify.json (skipped)."
            )
            report = {"status": "skipped", "reason": reason, "results": []}
    else:
        report = run_verification(repo, config, tail_override=args.tail)
        if report["status"] == "passed":
            _record_verified_pass(repo, cfg_path)

    if args.json:
        emit_json(report)
    else:
        sys.stdout.write(format_text(report) + "\n")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
