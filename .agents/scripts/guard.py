#!/usr/bin/env python3
"""Antigravity PreToolUse guard for run_command.

Enforces deterministic Git/GitHub safety rules without ever auto-approving
arbitrary commands:
- deny: commit, merge, rebase, cherry-pick, or revert directly on main/master
- deny: bypassing Git hooks via `git commit --no-verify` / `-n`
- deny: staging or committing `.env` / `.env.*` (except `.env.example`)
- force_ask: `git push`, `gh pr create`, or `gh pr merge`
- ask (default / fail-safe): all other commands and malformed payloads defer
  to Antigravity's normal permission policy / Always Allow cache.

Contract (Antigravity hooks.md):
- Reads a single camelCase JSON payload from stdin.
- Writes ONLY a single valid PreToolUse JSON object to stdout and exits 0.
- Never returns "allow"; fails safe to decision="ask".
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

PROTECTED_BRANCHES = {"main", "master"}
PROTECTED_BRANCH_MUTATION_SUBS = {"commit", "merge", "rebase", "cherry-pick", "revert"}
ABORT_FLAGS = {"--abort", "--quit"}
WRAPPERS = {"env", "command", "sudo", "nohup", "time", "exec"}
CD_COMMANDS = {"cd", "chdir", "set-location", "sl", "push-location", "pushd"}
POSIX_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
POWERSHELL_EXES = {"powershell", "pwsh"}
GIT_OPTS_WITH_ARG = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
    "--exec-path",
}
GH_OPTS_WITH_ARG = {"-R", "--repo", "--hostname"}
ADD_BROAD_FLAGS = {"-A", "--all", "-u", "--update"}
COMMIT_VALUE_OPTS = {
    "-m",
    "--message",
    "-F",
    "--file",
    "-C",
    "-c",
    "--author",
    "--date",
    "-t",
    "--template",
}
WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
MAX_WRAPPER_DEPTH = 3


def emit(decision: str, reason: str | None = None) -> None:
    payload: dict[str, Any] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def is_forbidden_env_path(path_str: str) -> bool:
    normalized = path_str.replace("\\", "/").rstrip("/")
    base = os.path.basename(normalized).lower()
    if base == ".env.example":
        return False
    return base == ".env" or base.startswith(".env.")


def _strip_outer_quotes(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in {'"', "'"}:
        return token[1:-1]
    return token


def _is_abs_path(path_str: str, is_windows: bool) -> bool:
    if is_windows and WIN_ABS_RE.match(path_str):
        return True
    return Path(path_str).is_absolute()


def _join_path(base: str, target: str, is_windows: bool) -> str:
    if _is_abs_path(target, is_windows):
        return target
    return str(Path(base) / target)


def split_segments(
    command_line: str, *, is_windows: bool | None = None
) -> list[tuple[str | None, str]]:
    """Split a shell command line into (preceding_operator, segment) tuples."""
    win = (os.name == "nt") if is_windows is None else is_windows
    segments: list[tuple[str | None, str]] = []
    buf: list[str] = []
    pending_op: str | None = None
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command_line)

    while i < n:
        ch = command_line[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue

        # In POSIX shells backslash escapes; in PowerShell backtick escapes.
        if not win and ch == "\\" and not in_single:
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if win and ch == "`" and not in_single:
            buf.append(ch)
            escaped = True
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
            if ch in ";\n":
                seg = "".join(buf).strip()
                if seg:
                    segments.append((pending_op, seg))
                buf = []
                pending_op = ch
                i += 1
                continue
            if ch in "&|":
                seg = "".join(buf).strip()
                if seg:
                    segments.append((pending_op, seg))
                buf = []
                if i + 1 < n and command_line[i + 1] == ch:
                    pending_op = ch + ch
                    i += 2
                else:
                    pending_op = ch
                    i += 1
                continue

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
    if win:
        try:
            return [_strip_outer_quotes(t) for t in shlex.split(stripped, posix=False)]
        except ValueError:
            return [_strip_outer_quotes(t) for t in stripped.split()]
    try:
        return shlex.split(stripped, posix=True)
    except ValueError:
        try:
            return [_strip_outer_quotes(t) for t in shlex.split(stripped, posix=False)]
        except ValueError:
            return [_strip_outer_quotes(t) for t in stripped.split()]


def unwrap_command(tokens: list[str]) -> tuple[str, list[str]]:
    """Strip leading env assignments and wrapper binaries; return (exe, args)."""
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
            idx += 1
            continue
        base = os.path.basename(tok.replace("\\", "/")).lower().removesuffix(".exe")
        if base in WRAPPERS:
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                idx += 1
            continue
        return base, tokens[idx + 1 :]
    return "", []


def extract_nested_shell_command(exe: str, args: list[str]) -> tuple[str | None, bool]:
    """Extract inner command string from shell wrappers (sh/bash/powershell/cmd).

    Returns (nested_command, nested_is_windows).
    """
    if exe in POSIX_SHELLS:
        for i, tok in enumerate(args):
            if tok == "--":
                break
            if tok == "-c" or (
                tok.startswith("-") and not tok.startswith("--") and len(tok) > 1 and "c" in tok[1:]
            ):
                if i + 1 < len(args):
                    return args[i + 1], False
                return None, False
        return None, False

    if exe in POWERSHELL_EXES:
        for i, tok in enumerate(args):
            low = tok.lower()
            if low in {"-c", "-cmd", "-command", "/c", "/command"}:
                rest = args[i + 1 :]
                if not rest:
                    return None, True
                return (rest[0] if len(rest) == 1 else " ".join(rest)), True
        return None, True

    if exe == "cmd":
        for i, tok in enumerate(args):
            if tok.lower() in {"/c", "/k"}:
                rest = args[i + 1 :]
                if not rest:
                    return None, True
                return (rest[0] if len(rest) == 1 else " ".join(rest)), True
        return None, True

    return None, False


def parse_git_invocation(
    args: list[str], base_cwd: str, *, is_windows: bool
) -> tuple[str, list[str], str, list[str]]:
    """Parse git global options before subcommand.

    Returns (subcommand, sub_args, effective_cwd, extra_git_opts).
    """
    cwd = base_cwd
    extra_opts: list[str] = []
    idx = 0
    n = len(args)

    while idx < n:
        tok = args[idx]
        if tok == "--":
            idx += 1
            break
        if not tok.startswith("-"):
            return tok, args[idx + 1 :], cwd, extra_opts

        if tok == "-C":
            if idx + 1 < n:
                cwd = _join_path(cwd, args[idx + 1], is_windows)
                idx += 2
                continue
        elif tok.startswith("-C") and len(tok) > 2:
            cwd = _join_path(cwd, tok[2:], is_windows)
            idx += 1
            continue
        elif tok in GIT_OPTS_WITH_ARG:
            if idx + 1 < n:
                if tok in {"--git-dir", "--work-tree"}:
                    extra_opts.extend([tok, args[idx + 1]])
                idx += 2
                continue
        elif any(tok.startswith(f"{opt}=") for opt in GIT_OPTS_WITH_ARG):
            if tok.startswith(("--git-dir=", "--work-tree=")):
                extra_opts.append(tok)
            idx += 1
            continue

        idx += 1

    return "", [], cwd, extra_opts


def parse_gh_subcommands(args: list[str]) -> list[str]:
    """Extract positional subcommands from a gh invocation."""
    positionals: list[str] = []
    idx = 0
    n = len(args)
    while idx < n and len(positionals) < 2:
        tok = args[idx]
        if tok in GH_OPTS_WITH_ARG:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        positionals.append(tok)
        idx += 1
    return positionals


def run_git(
    cwd: str, extra_opts: list[str], git_args: list[str]
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", cwd, *extra_opts, *git_args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=5,
    )


def get_repo_toplevel(cwd: str, extra_opts: list[str]) -> Path | None:
    proc = run_git(cwd, extra_opts, ["rev-parse", "--show-toplevel"])
    if proc.returncode == 0:
        out = proc.stdout.strip()
        if out:
            return Path(out).resolve()
    return None


def get_current_branch(cwd: str, extra_opts: list[str]) -> str | None:
    proc = run_git(cwd, extra_opts, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    if proc.returncode == 0:
        branch = proc.stdout.strip()
        return branch or None
    return None


def get_staged_files(cwd: str, extra_opts: list[str]) -> list[str]:
    proc = run_git(cwd, extra_opts, ["diff", "--cached", "--name-only", "--diff-filter=ACMR"])
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def get_modified_tracked_files(cwd: str, extra_opts: list[str]) -> list[str]:
    proc = run_git(cwd, extra_opts, ["diff", "--name-only"])
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def get_candidate_env_files_for_add(
    cwd: str, extra_opts: list[str], force: bool
) -> list[str]:
    args = ["status", "--porcelain", "-uall"]
    if force:
        args.append("--ignored=matching")
    proc = run_git(cwd, extra_opts, args)
    if proc.returncode != 0:
        return []
    hits: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        raw_path = raw_path.strip('"')
        if is_forbidden_env_path(raw_path):
            hits.append(raw_path)
    return hits


def resolve_base_cwd(payload: dict[str, Any]) -> str:
    top_cwd = payload.get("cwd")
    workspace_paths = payload.get("workspacePaths")
    fallback = (
        workspace_paths[0]
        if isinstance(workspace_paths, list) and workspace_paths
        else str(Path(__file__).resolve().parents[2])
    )
    base = top_cwd if isinstance(top_cwd, str) and top_cwd.strip() else fallback

    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        args = tool_call.get("args")
        if isinstance(args, dict):
            arg_cwd = args.get("Cwd") or args.get("cwd")
            if isinstance(arg_cwd, str) and arg_cwd.strip():
                p = Path(arg_cwd)
                return str(p if p.is_absolute() else (Path(base) / p))
    return base


def extract_branch_switch(sub: str, sub_args: list[str]) -> str | None:
    """Detect branch target in git checkout / git switch within a chained command."""
    if sub == "checkout":
        for i, tok in enumerate(sub_args):
            if tok in {"-b", "-B"} and i + 1 < len(sub_args):
                return sub_args[i + 1]
        positionals = [t for t in sub_args if not t.startswith("-")]
        if positionals and "--" not in sub_args:
            return positionals[0]
    elif sub == "switch":
        for i, tok in enumerate(sub_args):
            if tok in {"-c", "-C"} and i + 1 < len(sub_args):
                return sub_args[i + 1]
        positionals = [t for t in sub_args if not t.startswith("-")]
        if positionals:
            return positionals[0]
    return None


def parse_commit_flags_and_paths(sub_args: list[str]) -> tuple[set[str], set[str], list[str]]:
    """Parse git commit options cleanly so values (e.g. `-m "-n"`) are not mistaken for flags."""
    long_flags: set[str] = set()
    short_chars: set[str] = set()
    explicit_paths: list[str] = []
    skip_next = False
    after_double_dash = False

    for tok in sub_args:
        if skip_next:
            skip_next = False
            continue
        if after_double_dash:
            explicit_paths.append(tok)
            continue
        if tok == "--":
            after_double_dash = True
            continue
        if tok in COMMIT_VALUE_OPTS:
            if tok.startswith("--"):
                long_flags.add(tok)
            else:
                short_chars.update(tok[1:])
            skip_next = True
            continue
        if tok.startswith("--"):
            long_flags.add(tok.split("=", 1)[0])
            continue
        if tok.startswith("-") and len(tok) > 1:
            chars = tok[1:]
            short_chars.update(chars)
            if chars[-1] in {"m", "F", "C", "c", "t"}:
                skip_next = True
            continue
        explicit_paths.append(tok)

    return long_flags, short_chars, explicit_paths


def filter_add_candidates_by_paths(
    candidates: list[str],
    path_args: list[str],
    repo_cwd: str,
    extra_opts: list[str],
) -> list[str]:
    """Filter repo-root-relative candidate env files against `git add` path args."""
    if not path_args:
        return candidates

    toplevel = get_repo_toplevel(repo_cwd, extra_opts)
    base_dir = Path(repo_cwd).resolve()
    prefixes: list[str] = []
    glob_patterns: list[str] = []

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
                pat = norm_p if cwd_rel in {"", "."} else f"{cwd_rel}/{norm_p}"
                glob_patterns.append(pat)
            else:
                glob_patterns.append(norm_p)
            continue

        if toplevel is not None:
            abs_p = (base_dir / raw_p).resolve()
            if abs_p == toplevel or abs_p in toplevel.parents:
                # Covers the entire repository (e.g., `git add .` at root or `git add ..` from repo/sub)
                return candidates
            try:
                rel = abs_p.relative_to(toplevel).as_posix().rstrip("/")
                prefixes.append(rel)
            except ValueError:
                return candidates
        else:
            if norm_p.rstrip("/") in {".", ".."}:
                return candidates
            prefixes.append(norm_p.rstrip("/"))

    matched: list[str] = []
    for cand in candidates:
        cand_norm = cand.replace("\\", "/")
        if any(cand_norm == pref or cand_norm.startswith(pref + "/") for pref in prefixes):
            matched.append(cand)
        elif any(fnmatch.fnmatch(cand_norm, pat) for pat in glob_patterns):
            matched.append(cand)
    return matched


def _dedupe_append(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _evaluate_command_inner(
    command_line: str,
    base_cwd: str,
    *,
    is_windows: bool,
    depth: int,
) -> tuple[list[str], list[str]]:
    deny_reasons: list[str] = []
    force_ask_reasons: list[str] = []

    possible_cwds: list[str] = [base_cwd]
    possible_branches: dict[str, set[str]] = {}
    simulated_staged_envs: dict[str, list[str]] = {}

    pending_cd: tuple[list[str], list[str]] | None = None
    pending_switch: list[tuple[str, str, set[str]]] = []

    for op, segment in split_segments(command_line, is_windows=is_windows):
        # Resolve pending cwd transitions from the previous segment using the actual separator.
        if pending_cd is not None:
            prev_cwds, next_cwds = pending_cd
            if op == "&&":
                possible_cwds = next_cwds
            elif op == "||":
                possible_cwds = prev_cwds
            else:
                # `;`, newline, `&`, `|`: previous cd may have succeeded OR failed.
                merged = list(prev_cwds)
                for c in next_cwds:
                    _dedupe_append(merged, c)
                possible_cwds = merged
            pending_cd = None

        # Resolve pending branch switches using the actual separator.
        if pending_switch:
            for rkey, new_branch, prev_branches in pending_switch:
                if op == "&&":
                    possible_branches[rkey] = {new_branch}
                elif op == "||":
                    possible_branches[rkey] = set(prev_branches)
                else:
                    # `;`, newline, `&`, `|`: checkout/switch may have failed (e.g. existing branch).
                    possible_branches[rkey] = set(prev_branches) | {new_branch}
            pending_switch = []

        tokens = tokenize(segment, is_windows=is_windows)
        if not tokens:
            continue
        exe, args = unwrap_command(tokens)
        if not exe:
            continue

        # Recursively inspect shell wrappers (sh -c, bash -c, powershell -c, cmd /c).
        nested_cmd, nested_win = extract_nested_shell_command(exe, args)
        if nested_cmd and depth < MAX_WRAPPER_DEPTH:
            for cwd in possible_cwds:
                sub_deny, sub_force = _evaluate_command_inner(
                    nested_cmd, cwd, is_windows=nested_win, depth=depth + 1
                )
                for r in sub_deny:
                    _dedupe_append(deny_reasons, r)
                for r in sub_force:
                    _dedupe_append(force_ask_reasons, r)
            continue

        if exe in CD_COMMANDS:
            target = next((a for a in args if not a.startswith("-")), None)
            if target and target != "-":
                next_cwds: list[str] = []
                for cwd in possible_cwds:
                    _dedupe_append(next_cwds, _join_path(cwd, target, is_windows))
                pending_cd = (list(possible_cwds), next_cwds)
            continue

        if exe == "gh":
            subs = parse_gh_subcommands(args)
            if len(subs) >= 2 and subs[0] == "pr" and subs[1] == "create":
                _dedupe_append(
                    force_ask_reasons,
                    "Creating a GitHub Pull Request (`gh pr create`) requires explicit user confirmation.",
                )
            elif len(subs) >= 2 and subs[0] == "pr" and subs[1] == "merge":
                _dedupe_append(
                    force_ask_reasons,
                    "Merging a GitHub Pull Request (`gh pr merge`) requires explicit user confirmation.",
                )
            continue

        if exe != "git":
            continue

        for cwd in possible_cwds:
            sub, sub_args, repo_cwd, extra_opts = parse_git_invocation(
                args, cwd, is_windows=is_windows
            )
            if not sub:
                continue
            repo_path = Path(repo_cwd)
            repo_key = str(repo_path.resolve()) if repo_path.exists() else repo_cwd

            def current_possible_branches(
                _rkey: str = repo_key,
                _rcwd: str = repo_cwd,
                _eopts: list[str] = extra_opts,
            ) -> set[str]:
                if _rkey in possible_branches:
                    return set(possible_branches[_rkey])
                b = get_current_branch(_rcwd, _eopts)
                return {b} if b else set()

            if sub in {"checkout", "switch"}:
                switched = extract_branch_switch(sub, sub_args)
                if switched:
                    pending_switch.append((repo_key, switched, current_possible_branches()))
                continue

            if sub == "push":
                _dedupe_append(
                    force_ask_reasons,
                    "Pushing to a remote repository (`git push`) requires explicit user confirmation.",
                )
                continue

            if sub == "add":
                short_chars = {
                    ch
                    for t in sub_args
                    if t.startswith("-") and not t.startswith("--") and len(t) > 1
                    for ch in t[1:]
                }
                force = "--force" in sub_args or "f" in short_chars
                broad = (
                    any(t in ADD_BROAD_FLAGS for t in sub_args)
                    or "A" in short_chars
                    or "u" in short_chars
                )
                path_args = [t for t in sub_args if t != "--" and not t.startswith("-")]
                direct_env = [p for p in path_args if is_forbidden_env_path(p)]
                if direct_env:
                    _dedupe_append(
                        deny_reasons,
                        f"Staging environment secret file(s) is blocked: {', '.join(direct_env)}.",
                    )
                    simulated_staged_envs.setdefault(repo_key, []).extend(direct_env)
                else:
                    has_dir_or_glob = any(
                        p.replace("\\", "/") in {".", "./", "..", "../", "*"}
                        or any(c in p for c in "*?[")
                        or (Path(repo_cwd) / p).is_dir()
                        for p in path_args
                    )
                    if broad or has_dir_or_glob:
                        candidates = get_candidate_env_files_for_add(
                            repo_cwd, extra_opts, force=force
                        )
                        if not broad and path_args:
                            candidates = filter_add_candidates_by_paths(
                                candidates, path_args, repo_cwd, extra_opts
                            )
                        if candidates:
                            _dedupe_append(
                                deny_reasons,
                                f"Broad `git add` would stage forbidden env file(s): {', '.join(candidates)}.",
                            )
                            simulated_staged_envs.setdefault(repo_key, []).extend(candidates)
                continue

            if sub in PROTECTED_BRANCH_MUTATION_SUBS:
                if sub != "commit" and any(flag in sub_args for flag in ABORT_FLAGS):
                    continue

                branches = current_possible_branches()
                protected_hits = sorted(b for b in branches if b in PROTECTED_BRANCHES)
                if protected_hits:
                    branch_str = "/".join(protected_hits)
                    if sub == "commit":
                        _dedupe_append(
                            deny_reasons,
                            f"Direct commit to protected branch `{branch_str}` is blocked. "
                            "Create a dedicated branch first (e.g. feat/<name>, fix/<name>, docs/<name>).",
                        )
                    else:
                        _dedupe_append(
                            deny_reasons,
                            f"Direct `git {sub}` on protected branch `{branch_str}` is blocked. "
                            "Use a dedicated branch and Pull Request instead.",
                        )

                if sub == "commit":
                    long_flags, short_chars, explicit_paths = parse_commit_flags_and_paths(sub_args)
                    if "--no-verify" in long_flags or "n" in short_chars:
                        _dedupe_append(
                            deny_reasons,
                            "Bypassing Git hooks with `git commit --no-verify` / `-n` is blocked.",
                        )

                    staged = get_staged_files(repo_cwd, extra_opts)
                    forbidden_staged = [p for p in staged if is_forbidden_env_path(p)]
                    forbidden_staged.extend(simulated_staged_envs.get(repo_key, []))

                    if "--all" in long_flags or "a" in short_chars:
                        for p in get_modified_tracked_files(repo_cwd, extra_opts):
                            if is_forbidden_env_path(p):
                                forbidden_staged.append(p)

                    for tok in explicit_paths:
                        if is_forbidden_env_path(tok):
                            forbidden_staged.append(tok)

                    if forbidden_staged:
                        unique = sorted(set(forbidden_staged))
                        _dedupe_append(
                            deny_reasons,
                            f"Committing forbidden environment file(s) is blocked: {', '.join(unique)}.",
                        )

    return deny_reasons, force_ask_reasons


def evaluate_command(
    command_line: str, base_cwd: str, *, is_windows: bool | None = None
) -> tuple[str, str | None]:
    """Evaluate a command line and return (decision, reason).

    Never returns "allow": non-blocked commands return "ask" so Antigravity's
    normal permission policy / Always Allow cache remains intact.
    """
    win = (os.name == "nt") if is_windows is None else is_windows
    deny_reasons, force_ask_reasons = _evaluate_command_inner(
        command_line, base_cwd, is_windows=win, depth=0
    )
    if deny_reasons:
        return "deny", " ".join(deny_reasons)
    if force_ask_reasons:
        return "force_ask", " ".join(force_ask_reasons)
    return "ask", None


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

        tool_call = payload.get("toolCall")
        if not isinstance(tool_call, dict):
            emit("ask", "guard.py received payload without valid toolCall; confirm command manually.")
            return 0

        args = tool_call.get("args")
        if not isinstance(args, dict):
            emit("ask", "guard.py received payload without valid toolCall.args; confirm command manually.")
            return 0

        command_line = args.get("CommandLine") or args.get("commandLine") or args.get("command")
        if not isinstance(command_line, str) or not command_line.strip():
            emit("ask", "guard.py received payload without CommandLine; confirm command manually.")
            return 0

        base_cwd = resolve_base_cwd(payload)
        decision, reason = evaluate_command(command_line, base_cwd)
        emit(decision, reason)
        return 0
    except BaseException as exc:  # noqa: BLE001 — fail safe to ask, never crash or silently allow
        emit("ask", f"guard.py internal error ({type(exc).__name__}): confirm command manually.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
