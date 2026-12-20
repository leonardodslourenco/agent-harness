#!/usr/bin/env python3
"""Antigravity PreToolUse guard for run_command.

Enforces deterministic Git/GitHub safety rules while deferring all other
commands to Antigravity's normal permission policy (`decision="ask"`):
- deny: direct commit/merge/rebase/cherry-pick/revert/am/pull (non ff-only) on main/master
- deny: pushing to main/master (explicit refspec or current branch) and `git push --mirror`
- deny: bypassing Git hooks via `--no-verify`/`-n`, `-c core.hooksPath=...`,
  `GIT_CONFIG_*` env overrides, or `git config core.hooksPath <other>` / `--unset`
- deny: staging or committing `.env` / `.env.*` (except `.env.example`)
- force_ask: other `git push`, `gh pr create`, `gh pr merge`
- ask (default / fail-safe): all other commands and malformed payloads
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

PROTECTED = {"main", "master"}
MUTATION_SUBS = {"commit", "merge", "rebase", "cherry-pick", "revert", "am", "pull"}
ALLOWED_HOOKS_PATHS = {".githooks", "./.githooks", ".githooks/", "./.githooks/"}
PUSH_VAL_OPTS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
ABORT_FLAGS = {"--abort", "--quit"}
WRAPPERS = {"env", "command", "sudo", "nohup", "time", "exec"}
CD_CMDS = {"cd", "chdir", "set-location", "sl", "push-location", "pushd"}
POSIX_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
PS_EXES = {"powershell", "pwsh"}
GIT_ARG_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--exec-path"}
GH_ARG_OPTS = {"-R", "--repo", "--hostname"}
COMMIT_LONG_VAL_OPTS = {"--message", "--file", "--author", "--date", "--template", "--reuse-message", "--reedit-message", "--fixup", "--squash"}
COMMIT_SHORT_VAL_CHARS = {"m", "F", "C", "c", "t", "u", "S"}
WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
MAX_DEPTH = 3


def emit(decision: str, reason: str | None = None) -> None:
    payload: dict[str, Any] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def is_forbidden_env_path(path_str: str) -> bool:
    base = os.path.basename(path_str.replace("\\", "/").rstrip("/")).lower()
    return base != ".env.example" and (base == ".env" or base.startswith(".env."))


def _unquote(tok: str) -> str:
    return tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"} else tok


def _join_path(base: str, target: str, win: bool) -> str:
    if (win and WIN_ABS_RE.match(target)) or Path(target).is_absolute():
        return target
    return str(Path(base) / target)


def split_segments(command_line: str, *, is_windows: bool | None = None) -> list[tuple[str | None, str]]:
    """Split shell command line into (preceding_operator, segment) pairs."""
    win = (os.name == "nt") if is_windows is None else is_windows
    segments: list[tuple[str | None, str]] = []
    buf: list[str] = []
    pending_op: str | None = None
    in_single = in_double = escaped = False
    i, n = 0, len(command_line)

    while i < n:
        ch = command_line[i]
        if escaped:
            buf.append(ch)
            escaped = False
        elif not in_single and ((not win and ch == "\\") or (win and ch == "`")):
            buf.append(ch)
            escaped = True
        elif ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double and ch in ";\n&|":
            seg = "".join(buf).strip()
            if seg:
                segments.append((pending_op, seg))
            buf = []
            if ch in "&|" and i + 1 < n and command_line[i + 1] == ch:
                pending_op = ch + ch
                i += 1
            else:
                pending_op = ch
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        segments.append((pending_op, tail))
    return segments


def tokenize(segment: str, *, is_windows: bool | None = None) -> list[str]:
    win = (os.name == "nt") if is_windows is None else is_windows
    stripped = segment.lstrip("(").rstrip(")").strip()
    if not stripped:
        return []
    try:
        if win:
            return [_unquote(t) for t in shlex.split(stripped, posix=False)]
        return shlex.split(stripped, posix=True)
    except ValueError:
        return [_unquote(t) for t in stripped.split()]


def unwrap_command(tokens: list[str], env: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Strip wrappers and `VAR=VAL` prefixes; collected assignments go into `env`."""
    idx, n = 0, len(tokens)
    while idx < n:
        tok = tokens[idx]
        if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
            if env is not None:
                key, val = tok.split("=", 1)
                env[key.upper()] = _unquote(val)
            idx += 1
            continue
        base = os.path.basename(tok.replace("\\", "/")).lower()
        if base.endswith(".exe"):
            base = base[:-4]
        if base in WRAPPERS:
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                idx += 1
            continue
        return base, tokens[idx + 1 :]
    return "", []


def extract_nested_shell(exe: str, args: list[str]) -> tuple[str | None, bool]:
    if exe in POSIX_SHELLS:
        for i, tok in enumerate(args):
            if tok == "--":
                break
            if tok == "-c" or (tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:]):
                return (args[i + 1] if i + 1 < len(args) else None), False
    elif exe in PS_EXES:
        for i, tok in enumerate(args):
            if tok.lower() in {"-c", "-cmd", "-command", "/c", "/command"}:
                rest = args[i + 1 :]
                return (rest[0] if len(rest) == 1 else " ".join(rest) if rest else None), True
    elif exe == "cmd":
        for i, tok in enumerate(args):
            if tok.lower() in {"/c", "/k"}:
                rest = args[i + 1 :]
                return (rest[0] if len(rest) == 1 else " ".join(rest) if rest else None), True
    return None, False


def _overrides_hooks_path(config_spec: str) -> bool:
    key = config_spec.split("=", 1)[0].strip().lower()
    return key == "core.hookspath"


def env_overrides_git_config(env: dict[str, str]) -> bool:
    """True when env assignments inject Git config (GIT_CONFIG_PARAMETERS / GIT_CONFIG_COUNT...)."""
    return any(k == "GIT_CONFIG_PARAMETERS" or k == "GIT_CONFIG_COUNT" or k.startswith("GIT_CONFIG_KEY_") for k in env)


def env_git_opts(env: dict[str, str]) -> list[str]:
    opts: list[str] = []
    if env.get("GIT_DIR"):
        opts.append(f"--git-dir={env['GIT_DIR']}")
    if env.get("GIT_WORK_TREE"):
        opts.append(f"--work-tree={env['GIT_WORK_TREE']}")
    return opts


def config_changes_hooks_path(sub_args: list[str]) -> bool:
    """Detect `git config` writes/unsets of core.hooksPath to anything except `.githooks`."""
    positionals = [t for t in sub_args if not t.startswith("-")]
    flags = {t.split("=", 1)[0] for t in sub_args if t.startswith("-")}
    if not positionals or positionals[0].lower() != "core.hookspath":
        if positionals[:1] in (["set"], ["unset"]) and len(positionals) > 1 and positionals[1].lower() == "core.hookspath":
            return positionals[0] == "unset" or len(positionals) < 3 or positionals[2] not in ALLOWED_HOOKS_PATHS
        return False
    if flags & {"--unset", "--unset-all", "--replace-all", "--add"}:
        return True
    if flags & {"--get", "--get-all", "--get-regexp", "-l", "--list"} or len(positionals) < 2:
        return False
    return positionals[1] not in ALLOWED_HOOKS_PATHS


def push_targets_protected(sub_args: list[str], current: set[str]) -> bool:
    """True if `git push` would update refs/heads/main|master on the remote."""
    positionals: list[str] = []
    skip = False
    for tok in sub_args:
        if skip:
            skip = False
            continue
        if tok in PUSH_VAL_OPTS:
            skip = True
        elif not tok.startswith("-"):
            positionals.append(tok)
    refspecs = positionals[1:]
    if not refspecs:
        return bool(current & PROTECTED) and not any(t in {"--tags", "--all", "--delete", "-d"} for t in sub_args)
    for spec in refspecs:
        spec = spec.lstrip("+")
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        dst = dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst
        if dst in PROTECTED or (dst == "HEAD" and current & PROTECTED):
            return True
    return False


def parse_git_invocation(
    args: list[str], base_cwd: str, *, is_windows: bool
) -> tuple[str, list[str], str, list[str], bool]:
    """Return (subcommand, sub_args, effective_cwd, extra_git_opts, overrides_hooks_path)."""
    cwd, extra_opts, hooks_override = base_cwd, [], False
    idx, n = 0, len(args)
    while idx < n:
        tok = args[idx]
        if tok == "--":
            break
        if not tok.startswith("-"):
            return tok, args[idx + 1 :], cwd, extra_opts, hooks_override
        if tok == "-C" and idx + 1 < n:
            cwd = _join_path(cwd, args[idx + 1], is_windows)
            idx += 2
        elif tok.startswith("-C") and len(tok) > 2:
            cwd = _join_path(cwd, tok[2:], is_windows)
            idx += 1
        elif tok == "-c" and idx + 1 < n:
            if _overrides_hooks_path(args[idx + 1]):
                hooks_override = True
            idx += 2
        elif tok.startswith("-c") and len(tok) > 2:
            if _overrides_hooks_path(tok[2:]):
                hooks_override = True
            idx += 1
        elif tok == "--config-env" and idx + 1 < n:
            if _overrides_hooks_path(args[idx + 1]):
                hooks_override = True
            idx += 2
        elif tok.startswith("--config-env="):
            if _overrides_hooks_path(tok.split("=", 1)[1]):
                hooks_override = True
            idx += 1
        elif tok in GIT_ARG_OPTS and idx + 1 < n:
            if tok in {"--git-dir", "--work-tree"}:
                extra_opts.extend([tok, args[idx + 1]])
            idx += 2
        elif any(tok.startswith(f"{opt}=") for opt in GIT_ARG_OPTS):
            if tok.startswith(("--git-dir=", "--work-tree=")):
                extra_opts.append(tok)
            idx += 1
        else:
            idx += 1
    return "", [], cwd, extra_opts, hooks_override


def parse_gh_subcommands(args: list[str]) -> list[str]:
    pos: list[str] = []
    idx, n = 0, len(args)
    while idx < n and len(pos) < 2:
        tok = args[idx]
        if tok in GH_ARG_OPTS:
            idx += 2
        elif tok.startswith("-"):
            idx += 1
        else:
            pos.append(tok)
            idx += 1
    return pos


def run_git(cwd: str, extra_opts: list[str], git_args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-c", "core.quotePath=false", "-C", cwd, *extra_opts, *git_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(args=git_args, returncode=1, stdout="", stderr="")


def _git_lines(cwd: str, extra_opts: list[str], git_args: list[str]) -> list[str]:
    proc = run_git(cwd, extra_opts, git_args)
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()] if proc.returncode == 0 else []


def get_current_branch(cwd: str, extra_opts: list[str]) -> str | None:
    lines = _git_lines(cwd, extra_opts, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    return lines[0] if lines else None


def get_candidate_env_files_for_add(cwd: str, extra_opts: list[str], force: bool) -> list[str]:
    args = ["status", "--porcelain", "-uall", *(["--ignored=matching"] if force else [])]
    proc = run_git(cwd, extra_opts, args)
    if proc.returncode != 0:
        return []
    hits: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        raw = raw.strip('"')
        if is_forbidden_env_path(raw):
            hits.append(raw)
    return hits


def filter_add_candidates(
    candidates: list[str], path_args: list[str], repo_cwd: str, extra_opts: list[str]
) -> list[str]:
    if not path_args:
        return candidates
    top_lines = _git_lines(repo_cwd, extra_opts, ["rev-parse", "--show-toplevel"])
    toplevel = Path(top_lines[0]).resolve() if top_lines else None
    base_dir = Path(repo_cwd).resolve()
    prefixes: list[str] = []
    globs: list[str] = []

    for raw_p in path_args:
        norm_p = raw_p.replace("\\", "/")
        if norm_p.startswith(":/"):
            return candidates
        if any(ch in norm_p for ch in "*?["):
            if norm_p == "*" and (toplevel is None or base_dir == toplevel):
                return candidates
            if toplevel is not None:
                try:
                    cwd_rel = base_dir.relative_to(toplevel).as_posix()
                except ValueError:
                    return candidates
                globs.append(norm_p if cwd_rel in {"", "."} else f"{cwd_rel}/{norm_p}")
            else:
                globs.append(norm_p)
            continue

        if toplevel is not None:
            abs_p = (base_dir / raw_p).resolve()
            if abs_p == toplevel or abs_p in toplevel.parents:
                return candidates
            try:
                prefixes.append(abs_p.relative_to(toplevel).as_posix().rstrip("/"))
            except ValueError:
                return candidates
        elif norm_p.rstrip("/") in {".", ".."}:
            return candidates
        else:
            prefixes.append(norm_p.rstrip("/"))

    return [
        c
        for c in candidates
        if any(
            c.replace("\\", "/") == p or c.replace("\\", "/").startswith(p + "/") for p in prefixes
        )
        or any(fnmatch.fnmatch(c.replace("\\", "/"), g) for g in globs)
    ]


def parse_commit_flags_and_paths(sub_args: list[str]) -> tuple[set[str], set[str], list[str]]:
    """Parse git commit options accurately, including attached values like `-m"fix: clean"`."""
    long_flags: set[str] = set()
    short_chars: set[str] = set()
    paths: list[str] = []
    skip_next = after_dd = False

    for tok in sub_args:
        if skip_next:
            skip_next = False
            continue
        if after_dd:
            paths.append(tok)
            continue
        if tok == "--":
            after_dd = True
        elif tok.startswith("--"):
            name = tok.split("=", 1)[0]
            long_flags.add(name)
            if "=" not in tok and name in COMMIT_LONG_VAL_OPTS:
                skip_next = True
        elif tok.startswith("-") and len(tok) > 1:
            chars = tok[1:]
            for j, ch in enumerate(chars):
                short_chars.add(ch)
                if ch in COMMIT_SHORT_VAL_CHARS:
                    if j == len(chars) - 1:
                        skip_next = True
                    # Remaining characters in the same token are the option's attached value.
                    break
        else:
            paths.append(tok)
    return long_flags, short_chars, paths


def extract_branch_switch(sub: str, sub_args: list[str]) -> tuple[str | None, bool]:
    """Return (target_branch, is_definite_branch_switch).

    For `git checkout`, only `-b`/`-B` guarantees switching off a protected branch;
    bare positionals like `git checkout .` or `git checkout app.py` restore files
    and must NEVER clear a protected branch.
    """
    if sub == "checkout":
        for i, tok in enumerate(sub_args):
            if tok in {"-b", "-B"} and i + 1 < len(sub_args):
                return sub_args[i + 1], True
        if "--" not in sub_args:
            for tok in sub_args:
                if tok.startswith("-"):
                    continue
                leaf = tok.split("/")[-1]
                if tok in PROTECTED or leaf in PROTECTED:
                    return leaf, False
        return None, False

    if sub == "switch":
        for i, tok in enumerate(sub_args):
            if tok in {"-c", "-C"} and i + 1 < len(sub_args):
                return sub_args[i + 1], True
        track = any(t in {"-t", "--track"} or t.startswith("--track=") for t in sub_args)
        for tok in sub_args:
            if not tok.startswith("-"):
                target = tok.split("/")[-1] if track and "/" in tok else tok
                return target, True
    return None, False


def _add_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _eval_inner(
    command_line: str, base_cwd: str, *, is_windows: bool, depth: int
) -> tuple[list[str], list[str]]:
    denies: list[str] = []
    force_asks: list[str] = []
    cwds: list[str] = [base_cwd]
    branches_map: dict[str, set[str]] = {}
    staged_envs: dict[str, list[str]] = {}
    pending_cd: tuple[list[str], list[str]] | None = None
    pending_sw: list[tuple[str, str, bool, set[str]]] = []

    for op, seg in split_segments(command_line, is_windows=is_windows):
        if pending_cd is not None:
            prev_c, next_c = pending_cd
            cwds = next_c if op == "&&" else prev_c if op == "||" else list(dict.fromkeys(prev_c + next_c))
            pending_cd = None
        if pending_sw:
            for rkey, new_b, definite, prev_bs in pending_sw:
                if op == "&&" and definite:
                    branches_map[rkey] = {new_b}
                elif op == "||":
                    branches_map[rkey] = set(prev_bs)
                else:
                    branches_map[rkey] = set(prev_bs) | {new_b}
            pending_sw = []

        tokens = tokenize(seg, is_windows=is_windows)
        if not tokens:
            continue
        env: dict[str, str] = {}
        exe, args = unwrap_command(tokens, env)
        if not exe:
            continue

        nested, nested_win = extract_nested_shell(exe, args)
        if nested and depth < MAX_DEPTH:
            for cwd in cwds:
                sub_d, sub_f = _eval_inner(nested, cwd, is_windows=nested_win, depth=depth + 1)
                for r in sub_d:
                    _add_unique(denies, r)
                for r in sub_f:
                    _add_unique(force_asks, r)
            continue

        if exe in CD_CMDS:
            target = next((a for a in args if not a.startswith("-")), None)
            if target and target != "-":
                pending_cd = (list(cwds), list(dict.fromkeys(_join_path(c, target, is_windows) for c in cwds)))
            continue

        if exe == "gh":
            subs = parse_gh_subcommands(args)
            if subs[:2] == ["pr", "create"]:
                _add_unique(force_asks, "Creating a GitHub Pull Request (`gh pr create`) requires explicit user confirmation.")
            elif subs[:2] == ["pr", "merge"]:
                _add_unique(force_asks, "Merging a GitHub Pull Request (`gh pr merge`) requires explicit user confirmation.")
            continue

        if exe != "git":
            continue
        if env_overrides_git_config(env):
            _add_unique(denies, "Injecting Git config via `GIT_CONFIG_*` environment variables is blocked.")

        for cwd in cwds:
            sub, sub_args, repo_cwd, extra_opts, hooks_override = parse_git_invocation(
                args, cwd, is_windows=is_windows
            )
            extra_opts = env_git_opts(env) + extra_opts
            if hooks_override:
                _add_unique(denies, "Overriding `core.hooksPath` via `git -c` / `--config-env` is blocked.")
            if not sub:
                continue
            rpath = Path(repo_cwd)
            rkey = str(rpath.resolve()) if rpath.exists() else repo_cwd

            def cur_branches(_k: str = rkey, _c: str = repo_cwd, _e: list[str] = extra_opts) -> set[str]:
                if _k in branches_map:
                    return set(branches_map[_k])
                b = get_current_branch(_c, _e)
                return {b} if b else set()

            if sub in {"checkout", "switch"}:
                target_b, definite = extract_branch_switch(sub, sub_args)
                if target_b:
                    pending_sw.append((rkey, target_b, definite, cur_branches()))
            elif sub == "config":
                if config_changes_hooks_path(sub_args):
                    _add_unique(denies, "Changing or unsetting `core.hooksPath` (other than `.githooks`) is blocked.")
            elif sub == "push":
                if "--no-verify" in sub_args:
                    _add_unique(denies, "Bypassing Git hooks with `git push --no-verify` is blocked.")
                elif "--mirror" in sub_args or push_targets_protected(sub_args, cur_branches()):
                    _add_unique(denies, "Pushing directly to protected branch `main`/`master` is blocked. Push a feature branch and open a Pull Request.")
                else:
                    _add_unique(force_asks, "Pushing to a remote repository (`git push`) requires explicit user confirmation.")
            elif sub == "add":
                s_chars = {c for t in sub_args if t.startswith("-") and not t.startswith("--") for c in t[1:]}
                force = "--force" in sub_args or "f" in s_chars
                broad = any(t in {"-A", "--all", "-u", "--update"} for t in sub_args) or "A" in s_chars or "u" in s_chars
                path_args = [t for t in sub_args if t != "--" and not t.startswith("-")]
                direct_env = [p for p in path_args if is_forbidden_env_path(p)]
                if direct_env:
                    _add_unique(denies, f"Staging environment secret file(s) is blocked: {', '.join(direct_env)}.")
                    staged_envs.setdefault(rkey, []).extend(direct_env)
                elif broad or any(
                    p.replace("\\", "/") in {".", "./", "..", "../", "*"}
                    or any(c in p for c in "*?[")
                    or (Path(repo_cwd) / p).is_dir()
                    for p in path_args
                ):
                    cands = get_candidate_env_files_for_add(repo_cwd, extra_opts, force=force)
                    if not broad and path_args:
                        cands = filter_add_candidates(cands, path_args, repo_cwd, extra_opts)
                    if cands:
                        _add_unique(denies, f"Broad `git add` would stage forbidden env file(s): {', '.join(cands)}.")
                        staged_envs.setdefault(rkey, []).extend(cands)
            elif sub in MUTATION_SUBS:
                if sub != "commit" and any(f in sub_args for f in ABORT_FLAGS):
                    continue
                if sub == "pull" and "--ff-only" in sub_args:
                    continue
                protected_hits = sorted(b for b in cur_branches() if b in PROTECTED)
                if protected_hits:
                    bstr = "/".join(protected_hits)
                    _add_unique(
                        denies,
                        f"Direct `git {sub}` on protected branch `{bstr}` is blocked. Use a dedicated branch and Pull Request"
                        + (" (to update the base branch use `git pull --ff-only`)." if sub == "pull" else "."),
                    )
                if sub == "commit":
                    l_flags, s_chars, exp_paths = parse_commit_flags_and_paths(sub_args)
                    if "--no-verify" in l_flags or "n" in s_chars:
                        _add_unique(denies, "Bypassing Git hooks with `git commit --no-verify` / `-n` is blocked.")
                    staged = _git_lines(repo_cwd, extra_opts, ["diff", "--cached", "--name-only", "--diff-filter=ACMR"])
                    forbidden = [p for p in staged if is_forbidden_env_path(p)] + staged_envs.get(rkey, [])
                    if "--all" in l_flags or "a" in s_chars:
                        forbidden.extend(
                            p for p in _git_lines(repo_cwd, extra_opts, ["diff", "--name-only"]) if is_forbidden_env_path(p)
                        )
                    forbidden.extend(p for p in exp_paths if is_forbidden_env_path(p))
                    if forbidden:
                        _add_unique(denies, f"Committing forbidden environment file(s) is blocked: {', '.join(sorted(set(forbidden)))}.")

    return denies, force_asks


def evaluate_command(
    command_line: str, base_cwd: str, *, is_windows: bool | None = None
) -> tuple[str, str | None]:
    win = (os.name == "nt") if is_windows is None else is_windows
    denies, force_asks = _eval_inner(command_line, base_cwd, is_windows=win, depth=0)
    if denies:
        return "deny", " ".join(denies)
    if force_asks:
        return "force_ask", " ".join(force_asks)
    return "ask", None


def resolve_base_cwd(payload: dict[str, Any]) -> str:
    wp = payload.get("workspacePaths")
    fallback = wp[0] if isinstance(wp, list) and wp else str(Path(__file__).resolve().parents[2])
    top = payload.get("cwd")
    base = top if isinstance(top, str) and top.strip() else fallback
    tc = payload.get("toolCall")
    if isinstance(tc, dict) and isinstance(tc.get("args"), dict):
        arg_cwd = tc["args"].get("Cwd") or tc["args"].get("cwd")
        if isinstance(arg_cwd, str) and arg_cwd.strip():
            p = Path(arg_cwd)
            return str(p if p.is_absolute() else (Path(base) / p))
    return base


def main() -> int:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            emit("ask", "guard.py received empty hook payload; confirm command manually.")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            emit("ask", "guard.py received non-object hook payload; confirm command manually.")
            return 0
        tc = payload.get("toolCall")
        args = tc.get("args") if isinstance(tc, dict) else None
        cmd = (args.get("CommandLine") or args.get("commandLine") or args.get("command")) if isinstance(args, dict) else None
        if not isinstance(cmd, str) or not cmd.strip():
            emit("ask", "guard.py received incomplete hook payload; confirm command manually.")
            return 0
        decision, reason = evaluate_command(cmd, resolve_base_cwd(payload))
        emit(decision, reason)
        return 0
    except BaseException as exc:  # noqa: BLE001 — fail safe to ask, never crash or auto-allow
        emit("ask", f"guard.py internal error ({type(exc).__name__}): confirm command manually.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
