#!/usr/bin/env python3
"""Lightweight PreToolUse speed-bump (hard enforcement: GitHub Rulesets + .githooks/).

Denies obvious local Git footguns (protected branch mutations/pushes, hook
bypasses, direct `.env*` staging/commits), enforces `force_ask` on remote
pushes and PR create/merge, and delegates all other commands to `ask` (never
auto-allowing arbitrary commands).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

PROTECTED = {"main", "master"}
MUTATIONS = {"commit", "merge", "rebase", "cherry-pick", "revert", "am", "pull"}
ALLOWED_HOOKS = {".githooks", "./.githooks", ".githooks/", "./.githooks/"}
PUSH_VALUE_FLAGS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
COMMIT_VALUE_FLAGS = {
    "--message", "--file", "--reuse-message", "--reedit-message",
    "--fixup", "--squash", "--template", "--author", "--date",
    "--cleanup", "--pathspec-from-file", "--trailer",
}
GH_VALUE_FLAGS = {"-R", "--repo", "--hostname"}
SEG_RE = re.compile(r"""(&&|\|\||;|\||\n)(?=(?:[^'"]|'[^']*'|"[^"]*")*$)""")


def emit(decision: str, reason: str | None = None) -> None:
    payload: dict[str, str] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def is_env_file(path_str: str) -> bool:
    base = os.path.basename(path_str.replace("\\", "/").rstrip("/")).lower()
    return base != ".env.example" and (base == ".env" or base.startswith(".env."))


def current_branch(cwd: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
        return proc.stdout.strip() or None if proc.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _has_forbidden_git_env(env_keys: set[str]) -> bool:
    return any(
        k in {"GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"} or k.startswith("GIT_CONFIG_KEY_")
        for k in env_keys
    )


def _commit_uses_no_verify(args: list[str]) -> bool:
    skip_next = False
    for token in args:
        if token == "--":
            return False
        if skip_next:
            skip_next = False
            continue
        if token == "--no-verify":
            return True
        if token.startswith("-") and not token.startswith("--"):
            for idx, ch in enumerate(token[1:]):
                if ch == "n":
                    return True
                if ch in "mFCctuS":
                    skip_next = idx == len(token) - 2
                    break
    return False


def _commit_pathspecs(args: list[str]) -> list[str]:
    """Return positional path arguments to `git commit`, skipping flag values (e.g. `-m`)."""
    paths: list[str] = []
    after_ddash = False
    skip_next = False
    for token in args:
        if after_ddash:
            paths.append(token)
            continue
        if token == "--":
            after_ddash = True
            continue
        if skip_next:
            skip_next = False
            continue
        if token.startswith("--"):
            if token in COMMIT_VALUE_FLAGS:
                skip_next = True
            continue
        if token.startswith("-") and len(token) > 1:
            for idx, ch in enumerate(token[1:]):
                if ch in "mFCct":
                    skip_next = idx == len(token) - 2
                    break
            continue
        paths.append(token)
    return paths


def _push_targets_protected(args: list[str], branch: str | None) -> bool:
    positionals = [
        tok
        for i, tok in enumerate(args)
        if not tok.startswith("-") and (i == 0 or args[i - 1] not in PUSH_VALUE_FLAGS)
    ]
    refspecs = positionals[1:]
    if not refspecs:
        return branch in PROTECTED and not any(t in {"--tags", "--delete", "-d"} for t in args)
    for spec in refspecs:
        dest = spec.lstrip("+").split(":", 1)[-1]
        if dest in PROTECTED:
            return True
        if dest.startswith("refs/heads/") and dest[len("refs/heads/") :] in PROTECTED:
            return True
        if dest == "HEAD" and branch in PROTECTED:
            return True
    return False


def _is_forbidden_hooks_config(sub_args: list[str]) -> bool:
    positionals = [x for x in sub_args if not x.startswith("-")]
    flags = {x.split("=", 1)[0] for x in sub_args if x.startswith("-")}
    if positionals[:1] in (["set"], ["unset"]):
        positionals = positionals[1:]
    if not positionals or positionals[0].lower() != "core.hookspath":
        return False
    if flags & {"--unset", "--unset-all", "--replace-all", "--add"} or "unset" in sub_args:
        return True
    if flags & {"--get", "--get-all", "--get-regexp", "-l", "--list"}:
        return False
    return len(positionals) >= 2 and positionals[1] not in ALLOWED_HOOKS


def _extract_config_key(args: list[str], idx: int) -> tuple[str, int]:
    token = args[idx]
    if token in {"-c", "--config-env"} and idx + 1 < len(args):
        return args[idx + 1].split("=", 1)[0].strip().lower(), 2
    if token.startswith("--config-env="):
        return token.split("=", 1)[1].split("=", 1)[0].strip().lower(), 1
    if token.startswith("-c") and len(token) > 2:
        return token[2:].split("=", 1)[0].strip().lower(), 1
    return "", 1


def _check_git(args: list[str], env_keys: set[str], cwd: str) -> tuple[str | None, str | None]:
    if _has_forbidden_git_env(env_keys):
        return "Injecting Git config via `GIT_CONFIG_*` is blocked.", None

    idx = 0
    sub = ""
    sub_args: list[str] = []
    while idx < len(args):
        token = args[idx]
        if not token.startswith("-"):
            sub = token
            sub_args = args[idx + 1 :]
            break
        if token == "-C" and idx + 1 < len(args):
            target = Path(args[idx + 1])
            cwd = str(target if target.is_absolute() else Path(cwd) / target)
            idx += 2
            continue
        key, step = _extract_config_key(args, idx)
        if key == "core.hookspath":
            return "Overriding `core.hooksPath` via `git -c` / `--config-env` is blocked.", None
        idx += step

    if sub == "config":
        if _is_forbidden_hooks_config(sub_args):
            return "Changing or unsetting `core.hooksPath` is blocked.", None
        return None, None

    if sub == "push":
        if "--no-verify" in sub_args:
            return "Bypassing hooks with `git push --no-verify` is blocked.", None
        if "--mirror" in sub_args or "--all" in sub_args or _push_targets_protected(sub_args, current_branch(cwd)):
            return "Pushing directly to `main`/`master` is blocked. Push a feature branch and open a PR.", None
        return None, "`git push` requires explicit user confirmation."

    if sub == "add":
        bad = [x for x in sub_args if x != "--" and not x.startswith("-") and is_env_file(x)]
        if bad:
            return f"Staging forbidden env file(s) is blocked: {', '.join(bad)}.", None
        return None, None

    if sub in MUTATIONS:
        if sub != "commit" and any(flag in sub_args for flag in ("--abort", "--quit")):
            return None, None
        if sub == "pull" and "--ff-only" in sub_args:
            return None, None
        if sub == "commit":
            if _commit_uses_no_verify(sub_args):
                return "Bypassing hooks with `git commit --no-verify` / `-n` is blocked.", None
            bad = [x for x in _commit_pathspecs(sub_args) if is_env_file(x)]
            if bad:
                return f"Committing forbidden env file(s) is blocked: {', '.join(bad)}.", None
        branch = current_branch(cwd)
        if branch in PROTECTED:
            return f"Direct `git {sub}` on protected branch `{branch}` is blocked.", None

    return None, None


def _is_gh_pr_mutating(args: list[str]) -> bool:
    positionals = [
        tok
        for i, tok in enumerate(args)
        if not tok.startswith("-") and (i == 0 or args[i - 1] not in GH_VALUE_FLAGS)
    ]
    return positionals[:2] in (["pr", "create"], ["pr", "merge"])


def _tokenize(segment: str, *, is_windows: bool) -> list[str]:
    try:
        raw = shlex.split(segment, posix=not is_windows)
    except ValueError:
        raw = segment.split()
    return [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in {'"', "'"} else t for t in raw]


def evaluate_command(command_line: str, base_cwd: str, *, is_windows: bool | None = None) -> tuple[str, str | None]:
    win = (os.name == "nt") if is_windows is None else is_windows
    denies: list[str] = []
    asks: list[str] = []
    shared_env_keys: set[str] = set()

    segments = [p.strip() for p in SEG_RE.split(command_line) if p.strip() not in {"", "&&", "||", ";", "|"}]
    for seg in segments:
        toks = _tokenize(seg, is_windows=win)
        if not toks:
            continue

        # Track PowerShell `$env:VAR=...` assignments across `;`-separated segments.
        if toks[0].lower().startswith("$env:") and ("=" in toks[0] or (len(toks) >= 2 and toks[1] == "=")):
            ps_key = toks[0][5:].split("=", 1)[0].strip().upper()
            if ps_key:
                shared_env_keys.add(ps_key)
            continue

        env_keys = set(shared_env_keys)
        idx = 0
        while idx < len(toks):
            tok = toks[idx]
            if tok == "&":
                idx += 1
                continue
            if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
                env_keys.add(tok.split("=", 1)[0].upper())
                idx += 1
                continue

            exe = os.path.basename(tok.replace("\\", "/")).lower()
            if exe.endswith(".exe"):
                exe = exe[:-4]
            if exe in {"env", "command", "sudo"}:
                idx += 1
                continue

            deny_msg: str | None = None
            ask_msg: str | None = None
            if exe == "git":
                deny_msg, ask_msg = _check_git(toks[idx + 1 :], env_keys, base_cwd)
            elif exe == "gh" and _is_gh_pr_mutating(toks[idx + 1 :]):
                ask_msg = "`gh pr create/merge` requires explicit user confirmation."

            if deny_msg and deny_msg not in denies:
                denies.append(deny_msg)
            if ask_msg and ask_msg not in asks:
                asks.append(ask_msg)
            break

    if denies:
        return "deny", " ".join(denies)
    if asks:
        return "force_ask", " ".join(asks)
    return "ask", None


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        tool_call = payload.get("toolCall") if isinstance(payload, dict) else None
        args = tool_call.get("args") if isinstance(tool_call, dict) else None
        cmd = (args.get("CommandLine") or args.get("commandLine") or args.get("command")) if isinstance(args, dict) else None
        if not isinstance(cmd, str) or not cmd.strip():
            emit("ask", "guard.py received empty or malformed hook payload; confirm command manually.")
            return 0

        wp = payload.get("workspacePaths")
        base = payload.get("cwd") or (
            wp[0] if isinstance(wp, list) and wp else str(Path(__file__).resolve().parents[2])
        )
        arg_cwd = args.get("Cwd") or args.get("cwd")
        if isinstance(arg_cwd, str) and arg_cwd.strip():
            target = Path(arg_cwd)
            base = str(target if target.is_absolute() else Path(base) / target)

        decision, reason = evaluate_command(cmd, str(base))
        emit(decision, reason)
    except BaseException as exc:  # noqa: BLE001 — fail safe to ask
        emit("ask", f"guard.py internal error ({type(exc).__name__}): confirm command manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
