#!/usr/bin/env python3
"""Lightweight PreToolUse speed-bump (hard enforcement: GitHub Rulesets + .githooks/)."""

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
SEG_RE = re.compile(r"""(&&|\|\||;|\n)(?=(?:[^'"]|'[^']*'|"[^"]*")*$)""")


def emit(decision: str, reason: str | None = None) -> None:
    sys.stdout.write(json.dumps({"decision": decision, **({"reason": reason} if reason else {})}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def is_env_file(path_str: str) -> bool:
    base = os.path.basename(path_str.replace("\\", "/").rstrip("/")).lower()
    return base != ".env.example" and (base == ".env" or base.startswith(".env."))


def current_branch(cwd: str) -> str | None:
    try:
        p = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=5)
        return p.stdout.strip() or None if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _commit_no_verify(args: list[str]) -> bool:
    skip = False
    for t in args:
        if t == "--":
            return False
        if skip:
            skip = False
        elif t == "--no-verify":
            return True
        elif t.startswith("-") and not t.startswith("--"):
            for j, ch in enumerate(t[1:]):
                if ch == "n":
                    return True
                if ch in "mFCctuS":
                    skip = j == len(t) - 2
                    break
    return False


def _push_hits_protected(args: list[str], branch: str | None) -> bool:
    pos = [t for i, t in enumerate(args) if not t.startswith("-") and (i == 0 or args[i - 1] not in {"-o", "--push-option", "--repo", "--receive-pack", "--exec"})]
    if not pos[1:]:
        return branch in PROTECTED and not any(t in {"--tags", "--all", "--delete", "-d"} for t in args)
    return any((d := s.lstrip("+").split(":", 1)[-1]) in PROTECTED or (d.startswith("refs/heads/") and d[11:] in PROTECTED) or (d == "HEAD" and branch in PROTECTED) for s in pos[1:])


def _check_git(args: list[str], env_keys: set[str], cwd: str) -> tuple[str | None, str | None]:
    if any(k in {"GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"} or k.startswith("GIT_CONFIG_KEY_") for k in env_keys):
        return "Injecting Git config via `GIT_CONFIG_*` is blocked.", None
    j, sub, sargs = 0, "", []
    while j < len(args):
        a = args[j]
        if not a.startswith("-"):
            sub, sargs = a, args[j + 1 :]
            break
        if a == "-C" and j + 1 < len(args):
            p = Path(args[j + 1])
            cwd, j = str(p if p.is_absolute() else Path(cwd) / p), j + 2
        else:
            spec = args[j + 1] if a in {"-c", "--config-env"} and j + 1 < len(args) else (a.split("=", 1)[1] if a.startswith("--config-env=") else a[2:] if a.startswith("-c") else "")
            if spec.split("=", 1)[0].strip().lower() == "core.hookspath":
                return "Overriding `core.hooksPath` via `git -c` / `--config-env` is blocked.", None
            j += 2 if a in {"-c", "--config-env"} else 1
    if sub == "config":
        pos, fl = [x for x in sargs if not x.startswith("-")], {x.split("=", 1)[0] for x in sargs if x.startswith("-")}
        pos = pos[1:] if pos[:1] in (["set"], ["unset"]) else pos
        if pos and pos[0].lower() == "core.hookspath" and (bool(fl & {"--unset", "--unset-all", "--replace-all", "--add"}) or "unset" in sargs or (not (fl & {"--get", "--get-all", "--get-regexp", "-l", "--list"}) and len(pos) >= 2 and pos[1] not in ALLOWED_HOOKS)):
            return "Changing or unsetting `core.hooksPath` is blocked.", None
    elif sub == "push":
        if "--no-verify" in sargs:
            return "Bypassing hooks with `git push --no-verify` is blocked.", None
        if "--mirror" in sargs or _push_hits_protected(sargs, current_branch(cwd)):
            return "Pushing directly to `main`/`master` is blocked. Push a feature branch and open a PR.", None
        return None, "`git push` requires explicit user confirmation."
    elif sub == "add" and (bad := [x for x in sargs if x != "--" and not x.startswith("-") and is_env_file(x)]):
        return f"Staging forbidden env file(s) is blocked: {', '.join(bad)}.", None
    elif sub in MUTATIONS and not (sub != "commit" and any(f in sargs for f in ("--abort", "--quit"))) and not (sub == "pull" and "--ff-only" in sargs):
        if sub == "commit" and _commit_no_verify(sargs):
            return "Bypassing hooks with `git commit --no-verify` / `-n` is blocked.", None
        if sub == "commit" and (bad := [x for x in sargs if x != "--" and not x.startswith("-") and is_env_file(x)]):
            return f"Committing forbidden env file(s) is blocked: {', '.join(bad)}.", None
        if (br := current_branch(cwd)) in PROTECTED:
            return f"Direct `git {sub}` on protected branch `{br}` is blocked.", None
    return None, None


def evaluate_command(command_line: str, base_cwd: str, *, is_windows: bool | None = None) -> tuple[str, str | None]:
    win, denies, asks = ((os.name == "nt") if is_windows is None else is_windows), [], []
    for seg in (p.strip() for p in SEG_RE.split(command_line) if p.strip() not in {"", "&&", "||", ";"}):
        try:
            raw = shlex.split(seg, posix=not win)
        except ValueError:
            raw = seg.split()
        toks = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in {'"', "'"} else t for t in raw]
        env_keys, i = set(), 0
        while i < len(toks):
            t = toks[i]
            if "=" in t and not t.startswith("-") and t.split("=", 1)[0].isidentifier():
                env_keys.add(t.split("=", 1)[0].upper())
                i += 1
                continue
            exe = os.path.basename(t.replace("\\", "/")).lower()
            exe = exe[:-4] if exe.endswith(".exe") else exe
            if exe in {"env", "command", "sudo"}:
                i += 1
                continue
            d, a = _check_git(toks[i + 1 :], env_keys, base_cwd) if exe == "git" else (None, None)
            if exe == "gh" and [x for k, x in enumerate(toks[i + 1 :]) if not x.startswith("-") and (k == 0 or toks[i + k] not in {"-R", "--repo", "--hostname"})][:2] in (["pr", "create"], ["pr", "merge"]):
                a = "`gh pr create/merge` requires explicit user confirmation."
            if d and d not in denies:
                denies.append(d)
            if a and a not in asks:
                asks.append(a)
            break
    return ("deny", " ".join(denies)) if denies else ("force_ask", " ".join(asks)) if asks else ("ask", None)


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
        args = payload.get("toolCall", {}).get("args") if isinstance(payload, dict) and isinstance(payload.get("toolCall"), dict) else None
        cmd = (args.get("CommandLine") or args.get("commandLine") or args.get("command")) if isinstance(args, dict) else None
        if not isinstance(cmd, str) or not cmd.strip():
            emit("ask", "guard.py received empty or malformed hook payload; confirm command manually.")
            return 0
        wp = payload.get("workspacePaths")
        base = payload.get("cwd") or (wp[0] if isinstance(wp, list) and wp else str(Path(__file__).resolve().parents[2]))
        if isinstance(arg_cwd := (args.get("Cwd") or args.get("cwd")), str) and arg_cwd.strip():
            p = Path(arg_cwd)
            base = str(p if p.is_absolute() else Path(base) / p)
        emit(*evaluate_command(cmd, str(base)))
    except BaseException as exc:  # noqa: BLE001 — fail safe to ask
        emit("ask", f"guard.py internal error ({type(exc).__name__}): confirm command manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
