#!/usr/bin/env python3
"""Antigravity PreToolUse guard for run_command.

Enforces deterministic Git safety rules:
- deny: committing directly to main/master
- deny: staging or committing .env / .env.* (except .env.example)
- force_ask: git push or gh pr create

Contract (Antigravity hooks.md):
- Reads a single camelCase JSON payload from stdin.
- Writes ONLY a single valid PreToolUse JSON object to stdout and exits 0.
- On parse/internal error, fails safe to decision="ask" with a clear reason.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

PROTECTED_BRANCHES = {"main", "master"}
WRAPPERS = {"env", "command", "sudo", "nohup", "time", "exec"}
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


def split_segments(command_line: str) -> list[str]:
    """Split a shell command line into segments on unquoted separators."""
    segments: list[str] = []
    buf: list[str] = []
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

        if ch == "\\" and not in_single:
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
                    segments.append(seg)
                buf = []
                i += 1
                continue
            if ch in "&|":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                if i + 1 < n and command_line[i + 1] == ch:
                    i += 2
                else:
                    i += 1
                continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def tokenize(segment: str) -> list[str]:
    stripped = segment.lstrip("(").rstrip(")").strip()
    if not stripped:
        return []
    try:
        return shlex.split(stripped, posix=True)
    except ValueError:
        try:
            return shlex.split(stripped, posix=False)
        except ValueError:
            return stripped.split()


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


def parse_git_invocation(
    args: list[str], base_cwd: str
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
                target = args[idx + 1]
                cwd = str(Path(cwd) / target) if not Path(target).is_absolute() else target
                idx += 2
                continue
        elif tok.startswith("-C") and len(tok) > 2:
            target = tok[2:]
            cwd = str(Path(cwd) / target) if not Path(target).is_absolute() else target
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


def run_git(cwd: str, extra_opts: list[str], git_args: list[str]) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", cwd, *extra_opts, *git_args]
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=5)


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


def evaluate_command(command_line: str, base_cwd: str) -> tuple[str, str | None]:
    """Evaluate a command line and return (decision, reason)."""
    deny_reasons: list[str] = []
    force_ask_reasons: list[str] = []
    simulated_branches: dict[str, str] = {}
    simulated_staged_envs: dict[str, list[str]] = {}
    current_cwd = base_cwd

    for segment in split_segments(command_line):
        tokens = tokenize(segment)
        if not tokens:
            continue
        exe, args = unwrap_command(tokens)
        if not exe:
            continue

        if exe == "cd" and args:
            target = args[0]
            if target != "-":
                p = Path(target)
                current_cwd = str(p if p.is_absolute() else (Path(current_cwd) / p))
            continue

        if exe == "gh":
            subs = parse_gh_subcommands(args)
            if len(subs) >= 2 and subs[0] == "pr" and subs[1] == "create":
                force_ask_reasons.append(
                    "Creating a GitHub Pull Request (`gh pr create`) requires explicit user confirmation."
                )
            continue

        if exe != "git":
            continue

        sub, sub_args, repo_cwd, extra_opts = parse_git_invocation(args, current_cwd)
        if not sub:
            continue
        repo_key = str(Path(repo_cwd).resolve()) if Path(repo_cwd).exists() else repo_cwd

        if sub in {"checkout", "switch"}:
            switched = extract_branch_switch(sub, sub_args)
            if switched:
                simulated_branches[repo_key] = switched
            continue

        if sub == "push":
            force_ask_reasons.append(
                "Pushing to a remote repository (`git push`) requires explicit user confirmation."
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
                deny_reasons.append(
                    f"Staging environment secret file(s) is blocked: {', '.join(direct_env)}."
                )
                simulated_staged_envs.setdefault(repo_key, []).extend(direct_env)
            else:
                has_dir_or_glob = any(
                    p in {".", "./", "*"}
                    or any(c in p for c in "*?[")
                    or (Path(repo_cwd) / p).is_dir()
                    for p in path_args
                )
                if broad or has_dir_or_glob:
                    candidates = get_candidate_env_files_for_add(repo_cwd, extra_opts, force=force)
                    if not broad and path_args and not any(p in {".", "./", "*"} for p in path_args):
                        prefixes = [p.replace("\\", "/").rstrip("/") for p in path_args]
                        candidates = [
                            c
                            for c in candidates
                            if any(
                                c == pref
                                or c.startswith(pref + "/")
                                or any(ch in pref for ch in "*?[")
                                for pref in prefixes
                            )
                        ]
                    if candidates:
                        deny_reasons.append(
                            f"Broad `git add` would stage forbidden env file(s): {', '.join(candidates)}."
                        )
                        simulated_staged_envs.setdefault(repo_key, []).extend(candidates)
            continue

        if sub == "commit":
            branch = simulated_branches.get(repo_key) or get_current_branch(repo_cwd, extra_opts)
            if branch in PROTECTED_BRANCHES:
                deny_reasons.append(
                    f"Direct commit to protected branch `{branch}` is blocked. "
                    "Create a dedicated branch first (e.g. feat/<name>, fix/<name>, docs/<name>)."
                )

            staged = get_staged_files(repo_cwd, extra_opts)
            forbidden_staged = [p for p in staged if is_forbidden_env_path(p)]
            forbidden_staged.extend(simulated_staged_envs.get(repo_key, []))

            short_chars = {
                ch
                for t in sub_args
                if t.startswith("-") and not t.startswith("--") and len(t) > 1
                for ch in t[1:]
            }
            if "--all" in sub_args or "a" in short_chars:
                for p in get_modified_tracked_files(repo_cwd, extra_opts):
                    if is_forbidden_env_path(p):
                        forbidden_staged.append(p)

            # Check explicit file paths passed to git commit (skipping option values)
            skip_next = False
            value_opts = {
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
            for tok in sub_args:
                if skip_next:
                    skip_next = False
                    continue
                if tok in value_opts or (
                    tok.startswith("-")
                    and not tok.startswith("--")
                    and len(tok) > 1
                    and tok[-1] in {"m", "F", "C", "c", "t"}
                ):
                    skip_next = True
                    continue
                if tok.startswith("-") or tok == "--":
                    continue
                if is_forbidden_env_path(tok):
                    forbidden_staged.append(tok)

            if forbidden_staged:
                unique = sorted(set(forbidden_staged))
                deny_reasons.append(
                    f"Committing forbidden environment file(s) is blocked: {', '.join(unique)}."
                )

    if deny_reasons:
        return "deny", " ".join(deny_reasons)
    if force_ask_reasons:
        return "force_ask", " ".join(force_ask_reasons)
    return "allow", None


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
            emit("allow")
            return 0

        args = tool_call.get("args")
        if not isinstance(args, dict):
            emit("allow")
            return 0

        command_line = args.get("CommandLine") or args.get("commandLine") or args.get("command")
        if not isinstance(command_line, str) or not command_line.strip():
            emit("allow")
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
