#!/usr/bin/env python3
"""Unified verification runner (CLI + SessionStart + PreInvocation + Stop hooks)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_REL = Path(".agents") / "verify.json"
DEFAULT_TAIL_LINES, DEFAULT_STEP_TIMEOUT_SECONDS = 40, 60
DEFAULT_STOP_BUDGET_SECONDS, DEFAULT_MAX_CONTINUATIONS = 150, 2
MAX_TAIL_CHARS, MAX_UNTRACKED_FOR_FINGERPRINT = 4000, 500
NON_CODE_EXTS = {".md", ".txt", ".rst", ".adoc", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".docx", ".pptx", ".odt", ".drawio"}
VENDOR_DIR_PARTS = {".venv", "venv", "node_modules", "dist", "build", "target", ".tox", ".gradle", ".git", "__pycache__", ".pytest_cache"}
NON_APP_PREFIXES = (".agents/", ".githooks/", ".github/")
NON_APP_ROOT_FILES = {"agents.md", "rubric_checklist.md", "readme.md", "license", "license.md", ".gitignore", ".gitattributes", ".env.example", ".editorconfig"}


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def tail_output(text: str, max_lines: int) -> str:
    lines = text.splitlines()
    if not lines:
        return "(no output)"
    body = "\n".join(lines[-max_lines:] if len(lines) > max_lines else lines)
    if len(body) > MAX_TAIL_CHARS:
        return "...[truncated]\n" + body[-MAX_TAIL_CHARS:]
    return f"... ({len(lines) - max_lines} earlier line(s) omitted)\n{body}" if len(lines) > max_lines else body


def _run_shell_command(command: str, cwd: Path, timeout_s: float) -> tuple[int, str, bool]:
    kw: dict[str, Any] = {"shell": True, "cwd": str(cwd), "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, "encoding": "utf-8", "errors": "replace"}
    kw["creationflags" if os.name == "nt" else "start_new_session"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else True
    proc = subprocess.Popen(command, **kw)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return proc.returncode, out or "", False
    except subprocess.TimeoutExpired as exc:
        if proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False, timeout=5) if os.name == "nt" else os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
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
    if not isinstance(data, dict) or not isinstance(data.get("steps", []), list):
        return None, f"Invalid config in {config_path}: root must be an object with list 'steps'."
    tail_lines, timeout_s = data.get("tailLines", DEFAULT_TAIL_LINES), data.get("timeoutSeconds", DEFAULT_STEP_TIMEOUT_SECONDS)
    total_to, max_cont = data.get("totalTimeoutSeconds"), data.get("maxContinuations", DEFAULT_MAX_CONTINUATIONS)
    if not _is_int(tail_lines) or tail_lines <= 0 or not _is_num(timeout_s) or timeout_s <= 0 or (total_to is not None and (not _is_num(total_to) or total_to <= 0)) or not _is_int(max_cont) or max_cont < 0:
        return None, f"Invalid numeric settings in {config_path}."
    steps: list[dict[str, Any]] = []
    for idx, entry in enumerate(data.get("steps", [])):
        if isinstance(entry, str) and entry.strip():
            cmd = entry.strip()
            steps.append({"name": cmd.split()[0], "command": cmd, "cwd": None, "timeoutSeconds": timeout_s})
        elif isinstance(entry, dict) and isinstance(entry.get("command"), str) and entry["command"].strip():
            name = entry.get("name")
            step_name = name.strip() if isinstance(name, str) and name.strip() else f"step-{idx + 1}"
            step_cwd, step_to = entry.get("cwd"), entry.get("timeoutSeconds", timeout_s)
            if (step_cwd is not None and not isinstance(step_cwd, str)) or not _is_num(step_to) or step_to <= 0:
                return None, f"Invalid step '{step_name}' in {config_path}."
            steps.append({"name": step_name, "command": entry["command"].strip(), "cwd": step_cwd, "timeoutSeconds": step_to})
        else:
            return None, f"Invalid step #{idx + 1} in {config_path}: expected string or object with 'command'."
    return {"steps": steps, "tailLines": tail_lines, "timeoutSeconds": timeout_s, "totalTimeoutSeconds": total_to, "maxContinuations": max_cont, "runWhenClean": bool(data.get("runWhenClean", False))}, None


def run_verification(repo: Path, config: dict[str, Any], *, tail_override: int | None = None, total_budget: float | None = None) -> dict[str, Any]:
    steps, tail_lines = config["steps"], tail_override or config["tailLines"]
    if not steps:
        return {"status": "skipped", "reason": "No verification steps configured in .agents/verify.json.", "results": []}
    budget, overall_start, results = (total_budget if total_budget is not None else config.get("totalTimeoutSeconds")), time.monotonic(), []
    for step in steps:
        step_to = float(step["timeoutSeconds"])
        if budget is not None:
            rem = float(budget) - (time.monotonic() - overall_start)
            if rem <= 0.1:
                entry = {"name": step["name"], "command": step["command"], "returncode": 124, "elapsedSeconds": round(time.monotonic() - overall_start, 2), "passed": False, "tail": f"Total verification timeout budget ({budget}s) exceeded before step '{step['name']}'."}
                return {"status": "failed", "failedStep": entry, "results": [*results, entry]}
            step_to = min(step_to, rem)
        step_cwd, start = ((repo / step["cwd"]).resolve() if step["cwd"] else repo), time.monotonic()
        try:
            rc, out, timed_out = _run_shell_command(step["command"], step_cwd, step_to)
            passed = rc == 0 and not timed_out
            entry = {"name": step["name"], "command": step["command"], "returncode": rc, "elapsedSeconds": round(time.monotonic() - start, 2), "passed": passed}
            if timed_out or not passed:
                entry["tail"] = (f"Step timed out after {round(step_to, 2)}s.\n" if timed_out else "") + tail_output(out, tail_lines)
                return {"status": "failed", "failedStep": entry, "results": [*results, entry]}
            results.append(entry)
        except OSError as exc:
            entry = {"name": step["name"], "command": step["command"], "returncode": 127, "elapsedSeconds": round(time.monotonic() - start, 2), "passed": False, "tail": str(exc)}
            return {"status": "failed", "failedStep": entry, "results": [*results, entry]}
    return {"status": "passed", "results": results}


def _run_git(repo: Path, args: list[str], *, timeout: int = 10) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(["git", "-C", str(repo), "-c", "core.quotePath=false", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:16]


def _state_dir() -> Path:
    raw = os.environ.get("PLUGIN_DATA", "").strip()
    root = Path(raw) if raw else (Path(tempfile.gettempdir()) / "dev-harness")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _pass_cache_paths(repo: Path) -> list[Path]:
    proc = _run_git(repo, ["rev-parse", "--show-toplevel"], timeout=5)
    canon = Path(proc.stdout.strip()).resolve() if proc and proc.returncode == 0 and proc.stdout.strip() else repo.resolve()
    name = f"pass-{_short_hash(str(canon))}.json"
    primary, fallback = _state_dir() / name, Path(tempfile.gettempdir()) / "dev-harness" / name
    return [primary] if primary.resolve() == fallback.resolve() else [primary, fallback]


def has_application_code(repo: Path) -> bool:
    proc = _run_git(repo, ["ls-files", "-z"])
    if proc is None or proc.returncode != 0:
        return False
    for p in proc.stdout.split("\x00"):
        norm = p.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if norm and not any(norm.startswith(pre) for pre in NON_APP_PREFIXES) and norm.lower() not in NON_APP_ROOT_FILES and Path(norm).suffix.lower() not in NON_CODE_EXTS:
            return True
    return False


def has_non_doc_changes(repo: Path) -> bool:
    inside = _run_git(repo, ["rev-parse", "--is-inside-work-tree"], timeout=5)
    st = _run_git(repo, ["status", "--porcelain"], timeout=10) if inside and inside.returncode == 0 else None
    if st is None or st.returncode != 0:
        return True
    for line in st.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        raw = (raw.split(" -> ", 1)[1].strip() if " -> " in raw else raw).strip('"')
        if raw.endswith("/"):
            root = repo / raw.rstrip("/")
            if root.is_dir():
                for _, dnames, fnames in os.walk(root):
                    dnames[:] = [d for d in dnames if d.lower() not in VENDOR_DIR_PARTS]
                    if any(Path(n).suffix.lower() not in NON_CODE_EXTS for n in fnames):
                        return True
        elif Path(raw).suffix.lower() not in NON_CODE_EXTS:
            return True
    return False


def _expand_untracked(repo: Path, rel: str, out: list[str]) -> bool:
    clean = rel.replace("\\", "/")
    if any(part.lower() in VENDOR_DIR_PARTS for part in clean.rstrip("/").split("/")):
        return True
    target = repo / clean.rstrip("/")
    if clean.endswith("/") or target.is_dir():
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in dirnames if d.lower() not in VENDOR_DIR_PARTS]
            for name in filenames:
                if Path(name).suffix.lower() not in NON_CODE_EXTS:
                    out.append((Path(dirpath) / name).relative_to(repo).as_posix())
                    if len(out) > MAX_UNTRACKED_FOR_FINGERPRINT:
                        return False
    elif target.is_file() and Path(clean).suffix.lower() not in NON_CODE_EXTS:
        out.append(clean)
        if len(out) > MAX_UNTRACKED_FOR_FINGERPRINT:
            return False
    return True


def repo_fingerprint(repo: Path, config_path: Path) -> str | None:
    """Commit-invariant SHA-256 of tracked/dirty/untracked code blobs + verify.json."""
    ls_proc, st_proc = _run_git(repo, ["ls-files", "-s", "-z"]), _run_git(repo, ["status", "--porcelain", "-z"])
    if ls_proc is None or st_proc is None or ls_proc.returncode != 0 or st_proc.returncode != 0:
        return None
    blobs: dict[str, str] = {}
    for entry in ls_proc.stdout.split("\x00"):
        if "\t" in entry:
            meta, rel = entry.split("\t", 1)
            rel, parts = rel.replace("\\", "/"), meta.split()
            if len(parts) >= 2 and Path(rel).suffix.lower() not in NON_CODE_EXTS:
                blobs[rel] = parts[1]
    dirty_paths: list[str] = []
    items, i = st_proc.stdout.split("\x00"), 0
    while i < len(items):
        entry = items[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, rel = entry[:2], entry[3:].replace("\\", "/")
        if (xy[0] in ("R", "C") or xy[1] in ("R", "C")) and i < len(items):
            blobs.pop(items[i].replace("\\", "/"), None)
            i += 1
        if xy == "??":
            if not _expand_untracked(repo, rel, dirty_paths):
                return None
        elif (repo / rel).is_file():
            if Path(rel).suffix.lower() not in NON_CODE_EXTS:
                dirty_paths.append(rel)
        else:
            blobs.pop(rel, None)
    unique_dirty = sorted({p for p in dirty_paths if "\n" not in p})
    if unique_dirty:
        try:
            ho = subprocess.run(["git", "-C", str(repo), "hash-object", "--stdin-paths"], input="\n".join(unique_dirty) + "\n", capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=10)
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


def _record_verified_pass(repo: Path, config_path: Path, fp: str | None = None) -> None:
    if (resolved := fp or repo_fingerprint(repo, config_path)) is not None:
        _write_json_atomic(_pass_cache_paths(repo)[0], {"fingerprint": resolved})


def _repo_from_payload(payload: dict[str, Any]) -> Path:
    wp = payload.get("workspacePaths")
    return Path(str(payload.get("cwd") or (wp[0] if isinstance(wp, list) and wp else os.getcwd()))).resolve()


def _turn_snapshot_path(payload: dict[str, Any]) -> Path | None:
    conv = payload.get("conversationId")
    return (_state_dir() / f"turn-{_short_hash(conv)}.json") if isinstance(conv, str) and conv.strip() else None


def handle_session_start(config_override: Path | None = None) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        repo = _repo_from_payload(payload if isinstance(payload, dict) else {})
        reminders: list[str] = []
        if (repo / ".githooks" / "pre-commit").is_file():
            proc = _run_git(repo, ["config", "--get", "core.hooksPath"], timeout=5)
            hp = proc.stdout.strip() if proc and proc.returncode == 0 else ""
            configured = (Path(hp) if Path(hp).is_absolute() else (repo / hp)).resolve() if hp else None
            if configured != (repo / ".githooks").resolve():
                reminders.append("Local Git hooks are inactive. Run: `git config core.hooksPath .githooks`.")
        config, err = load_config(config_override or (repo / DEFAULT_CONFIG_REL))
        if err:
            reminders.append(f"Verification config error: {err}")
        elif (config is None or not config["steps"]) and has_application_code(repo):
            reminders.append("Repository has application code but `.agents/verify.json` has no steps configured.")
        emit_json({"injectSteps": [{"systemMessage": {"systemMessage": "Harness setup check:\n" + "\n".join(f"- {r}" for r in reminders)}}]} if reminders else {})
    except BaseException:  # noqa: BLE001
        emit_json({})
    return 0


def handle_snapshot_turn(config_override: Path | None = None) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        snap_path = _turn_snapshot_path(payload) if isinstance(payload, dict) else None
        if isinstance(payload, dict) and snap_path is not None:
            initial_steps, existing = payload.get("initialNumSteps"), _read_json(snap_path)
            if not (existing is not None and "initialNumSteps" in existing and existing["initialNumSteps"] == initial_steps):
                repo = _repo_from_payload(payload)
                _write_json_atomic(snap_path, {"initialNumSteps": initial_steps, "fingerprint": repo_fingerprint(repo, config_override or (repo / DEFAULT_CONFIG_REL))})
        emit_json({})
    except BaseException:  # noqa: BLE001
        emit_json({})
    return 0


def handle_stop_hook(config_override: Path | None = None) -> int:
    def _stop(snap: Path | None, *, clear: bool = True) -> int:
        if clear and snap is not None:
            try:
                snap.unlink(missing_ok=True)
            except OSError:
                pass
        emit_json({"decision": "stop"})
        return 0

    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        if not isinstance(payload, dict):
            return _stop(None, clear=False)
        snap_path = _turn_snapshot_path(payload)
        if payload.get("terminationReason") not in (None, "", "NO_TOOL_CALL"):
            return _stop(snap_path)
        if payload.get("fullyIdle") is False:
            return _stop(snap_path, clear=False)

        repo = _repo_from_payload(payload)
        cfg_path = config_override or (repo / DEFAULT_CONFIG_REL)
        config, err = load_config(cfg_path)
        exec_num, max_cont = payload.get("executionNum"), (config["maxContinuations"] if config else DEFAULT_MAX_CONTINUATIONS)
        if (_is_int(exec_num) and exec_num >= max_cont) or (not _is_int(exec_num) and payload.get("continuationActive")):
            return _stop(snap_path)
        if err:
            emit_json({"decision": "continue", "reason": f"Verification config error: {err}"})
            return 0
        if not config or not config["steps"]:
            return _stop(snap_path)

        current_fp = repo_fingerprint(repo, cfg_path)
        if not config["runWhenClean"] and not payload.get("continuationActive"):
            snap = _read_json(snap_path) if snap_path is not None else None
            if snap is not None and "fingerprint" in snap:
                if current_fp == snap["fingerprint"]:
                    return _stop(snap_path)
            elif not has_non_doc_changes(repo):
                return _stop(snap_path)

        if current_fp is not None and any((c := _read_json(p)) is not None and c.get("fingerprint") == current_fp for p in _pass_cache_paths(repo)):
            return _stop(snap_path)

        budget = config["totalTimeoutSeconds"] or DEFAULT_STOP_BUDGET_SECONDS
        report = run_verification(repo, config, total_budget=min(float(budget), float(DEFAULT_STOP_BUDGET_SECONDS)))
        if report["status"] == "failed":
            failed = report["failedStep"]
            note = f" [attempt {exec_num + 1}/{max_cont}]" + (" (final automatic retry — if still blocked, report clearly to the user)" if exec_num + 1 == max_cont else "") if _is_int(exec_num) else ""
            emit_json({"decision": "continue", "reason": f"Verification failed on step '{failed['name']}' (exit {failed['returncode']}, {failed['elapsedSeconds']}s){note}.\nCommand: {failed['command']}\nFix the errors below and re-run verification before finishing:\n\n{failed['tail']}"})
            return 0
        if report["status"] == "passed":
            _record_verified_pass(repo, cfg_path, repo_fingerprint(repo, cfg_path) or current_fp)
        return _stop(snap_path)
    except BaseException:  # noqa: BLE001
        return _stop(None, clear=False)


def format_text(report: dict[str, Any]) -> str:
    if report["status"] in ("skipped", "error"):
        return report["reason"] if report["status"] == "skipped" else f"ERROR: {report['error']}"
    lines: list[str] = []
    for r in report.get("results", []):
        tag = "PASS" if r["passed"] else f"FAIL (exit {r['returncode']})"
        lines.append(f"[{tag}] {r['name']} ({r['elapsedSeconds']}s)")
        if not r["passed"] and r.get("tail"):
            lines.append(r["tail"])
    return "\n".join(lines) if lines else report.get("reason", "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run project verification steps from .agents/verify.json.")
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--config", default=None)
    parser.add_argument("--tail", type=int, default=None)
    parser.add_argument("--require-steps-if-code", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--stop-hook", action="store_true")
    parser.add_argument("--snapshot-turn", action="store_true")
    parser.add_argument("--session-start", action="store_true")
    args = parser.parse_args(argv)
    cfg_override = Path(args.config).resolve() if args.config else None
    if args.stop_hook:
        return handle_stop_hook(cfg_override)
    if args.snapshot_turn:
        return handle_snapshot_turn(cfg_override)
    if args.session_start:
        return handle_session_start(cfg_override)

    repo = Path(args.cwd).resolve()
    cfg_path = cfg_override or (repo / DEFAULT_CONFIG_REL)
    config, err = load_config(cfg_path)
    if err:
        emit_json({"status": "error", "error": err}) if args.json else sys.stderr.write(f"ERROR: {err}\n")
        return 1
    if config is None or not config["steps"]:
        report = {"status": "failed", "reason": "Application code detected, but `.agents/verify.json` has no steps configured.", "results": []} if (args.require_steps_if_code and has_application_code(repo)) else {"status": "skipped", "reason": f"No verification steps configured at {cfg_path} (skipped).", "results": []}
    else:
        report = run_verification(repo, config, tail_override=args.tail)
        if report["status"] == "passed":
            _record_verified_pass(repo, cfg_path)
    emit_json(report) if args.json else sys.stdout.write(format_text(report) + "\n")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
