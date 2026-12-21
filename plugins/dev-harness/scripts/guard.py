#!/usr/bin/env python3
"""Minimal PreToolUse speed-bump (strong guards: .githooks/ & Rulesets)."""
import json
import os
import re
import shlex
import sys

ALLOWED_HOOKS, GH_VAL = {".githooks", "./.githooks", ".githooks/", "./.githooks/"}, {"-R", "--repo", "--hostname"}
COMMIT_VAL = {"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--template", "--author", "--date", "--cleanup", "--pathspec-from-file", "--trailer"}
SEG_RE = re.compile(r"""(?:&&|\|\||;|\||\n)(?=(?:[^'"]|'[^']*'|"[^"]*")*$)""")

def is_env_file(p: str) -> bool:
    return (b := os.path.basename(p.replace("\\", "/").rstrip("/")).lower()) != ".env.example" and (b == ".env" or b.startswith(".env."))

def _parse_commit(args: list[str]) -> tuple[bool, list[str]]:
    nv, paths, dd, skip = False, [], False, False
    for tok in args:
        if dd or (not skip and not tok.startswith("-")):
            paths.append(tok)
        elif skip:
            skip = False
        elif tok.startswith("--"):
            dd, nv, skip = dd or (tok == "--"), nv or (tok == "--no-verify"), tok in COMMIT_VAL
        elif len(tok) > 1:
            for i, ch in enumerate(tok[1:]):
                if ch in "mFCctuS":
                    skip = ch in "mFCct" and i == len(tok) - 2
                    break
                nv = nv or (ch == "n")
    return nv, paths

def _commit_pathspecs(args: list[str]) -> list[str]:
    return _parse_commit(args)[1]

def _check_git(args: list[str]) -> tuple[str | None, str | None]:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        val = args[i + 1] if args[i] in {"-c", "--config-env"} and i + 1 < len(args) else (args[i].split("=", 1)[1] if args[i].startswith("--config-env=") else (args[i][2:] if args[i].startswith("-c") else ""))
        if val.split("=", 1)[0].strip().lower() == "core.hookspath":
            return "Overriding `core.hooksPath` is blocked.", None
        i += 2 if args[i] in {"-c", "--config-env", "-C", "--git-dir", "--work-tree"} and i + 1 < len(args) else 1
    sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
    if sub == "config":
        pos, flags = [x for x in rest if not x.startswith("-")], {x.split("=", 1)[0] for x in rest if x.startswith("-")}
        pos = pos[1:] if pos[:1] in (["set"], ["unset"]) else pos
        if pos and pos[0].lower() == "core.hookspath" and not (flags & {"--get", "--get-all", "--get-regexp", "-l", "--list"}) and ((flags & {"--unset", "--unset-all", "--replace-all", "--add"}) or "unset" in rest or (len(pos) >= 2 and pos[1] not in ALLOWED_HOOKS)):
            return "Changing or unsetting `core.hooksPath` is blocked.", None
    elif sub == "push":
        return ("Bypassing hooks with `git push --no-verify` is blocked.", None) if "--no-verify" in rest else (None, "`git push` requires explicit user confirmation.")
    elif sub == "add" and (bad := [x for x in rest if x != "--" and not x.startswith("-") and is_env_file(x)]):
        return f"Staging forbidden env file(s) is blocked: {', '.join(bad)}.", None
    elif sub == "commit":
        nv, paths = _parse_commit(rest)
        if nv or (bad := [x for x in paths if is_env_file(x)]):
            return ("Bypassing hooks with `git commit --no-verify` / `-n` is blocked." if nv else f"Committing forbidden env file(s) is blocked: {', '.join(bad)}."), None
    return None, None

def evaluate_command(command_line: str, *, is_windows: bool | None = None) -> tuple[str, str | None]:
    win, ask_msg = ((os.name == "nt") if is_windows is None else is_windows), None
    for seg in SEG_RE.split(command_line):
        toks = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in {'"', "'"} else t for t in (shlex.split(seg, posix=not win) if seg.count('"') % 2 == 0 and seg.count("'") % 2 == 0 else seg.split())]
        if toks and toks[0].lower().startswith("$env:") and ("=" in toks[0] or (len(toks) >= 2 and toks[1] == "=")) and ((k := toks[0][5:].split("=", 1)[0].strip().upper()) in {"GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"} or k.startswith("GIT_CONFIG_KEY_")):
            return "deny", "Injecting Git config via `GIT_CONFIG_*` is blocked."
        while toks and (toks[0] == "&" or ("=" in toks[0] and not toks[0].startswith("-") and toks[0].split("=", 1)[0].isidentifier()) or os.path.basename(toks[0].replace("\\", "/")).lower().removesuffix(".exe") in {"env", "command", "sudo"}):
            if "=" in toks[0] and ((k := toks[0].split("=", 1)[0].upper()) in {"GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"} or k.startswith("GIT_CONFIG_KEY_")):
                return "deny", "Injecting Git config via `GIT_CONFIG_*` is blocked."
            toks.pop(0)
        exe = os.path.basename(toks[0].replace("\\", "/")).lower().removesuffix(".exe") if toks else ""
        if exe == "git":
            d_msg, a_msg = _check_git(toks[1:])
            if d_msg:
                return "deny", d_msg
            ask_msg = ask_msg or a_msg
        elif exe == "gh" and [t for j, t in enumerate(toks[1:]) if not t.startswith("-") and (j == 0 or toks[j] not in GH_VAL)][:2] in (["pr", "create"], ["pr", "merge"]):
            ask_msg = ask_msg or "`gh pr create/merge` requires explicit user confirmation."
    return ("force_ask", ask_msg) if ask_msg else ("ask", None)

def main() -> int:
    try:
        p = json.loads(raw) if (raw := sys.stdin.read()).strip() else None
        a = p["toolCall"]["args"] if isinstance(p, dict) and isinstance(p.get("toolCall"), dict) and isinstance(p["toolCall"].get("args"), dict) else {}
        dec, rsn = evaluate_command(cmd) if isinstance(cmd := a.get("CommandLine") or a.get("commandLine") or a.get("command"), str) and cmd.strip() else ("ask", "guard.py received empty or malformed hook payload; confirm command manually.")
    except BaseException as exc:  # noqa: BLE001
        dec, rsn = "ask", f"guard.py internal error ({type(exc).__name__}): confirm command manually."
    sys.stdout.write(json.dumps({"decision": dec, **({"reason": rsn} if rsn else {})}, ensure_ascii=False) + "\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
