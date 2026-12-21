#!/usr/bin/env python3
"""Cross-platform test suite for the unified Antigravity plugin harness.

Run from repository root:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = REPO_ROOT / "plugins"
TEMPLATE_DIR = REPO_ROOT / "template"
DEV_CORE = PLUGINS_DIR / "dev-core"
DEV_HARNESS = PLUGINS_DIR / "dev-harness"
PROFILE_ACADEMIC = PLUGINS_DIR / "profile-academic"
PROFILE_DESIGN = PLUGINS_DIR / "profile-design"

GUARD_SCRIPT = DEV_HARNESS / "scripts" / "guard.py"
VERIFY_SCRIPT = DEV_HARNESS / "scripts" / "verify.py"
PREFLIGHT_SCRIPT = DEV_HARNESS / "scripts" / "preflight.py"
CONTRAST_SCRIPT = PROFILE_DESIGN / "scripts" / "contrast.py"
CHECK_TOKENS_SCRIPT = PROFILE_DESIGN / "scripts" / "check_tokens.py"
HOOKS_JSON = DEV_HARNESS / "hooks.json"
PRE_COMMIT_HOOK = TEMPLATE_DIR / ".githooks" / "pre-commit"
PRE_PUSH_HOOK = TEMPLATE_DIR / ".githooks" / "pre-push"

ALLOWED_PLUGIN_FIELDS = {
    "name", "description", "logo", "suggestedPrompts", "displayName",
    "version", "author", "homepage", "repository", "disabled",
}


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GUARD_MOD = _load_module("harness_guard", GUARD_SCRIPT)
VERIFY_MOD = _load_module("harness_verify", VERIFY_SCRIPT)
PREFLIGHT_MOD = _load_module("harness_preflight", PREFLIGHT_SCRIPT)
CONTRAST_MOD = _load_module("design_contrast", CONTRAST_SCRIPT)
CHECK_TOKENS_MOD = _load_module("design_check_tokens", CHECK_TOKENS_SCRIPT)


def run_git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, env=env,
    )


def init_temp_repo(base: Path, branch: str = "main") -> Path:
    base.mkdir(parents=True, exist_ok=True)
    res = run_git(base, "init", "-b", branch)
    if res.returncode != 0:
        run_git(base, "init")
        run_git(base, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    run_git(base, "config", "user.name", "Test User")
    run_git(base, "config", "user.email", "test@example.com")
    return base


def invoke_script(
    script: Path,
    payload: Any,
    extra_args: list[str] | None = None,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], str]:
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, str(script), *(extra_args or [])],
        input=raw_in, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(cwd or DEV_HARNESS), env=env, check=False,
    )
    return proc.returncode, json.loads(proc.stdout.strip()), proc.stderr


def make_pre_tool_payload(command: str, cwd: Path | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "hookEventName": "PreToolUse",
        "toolCall": {"id": "toolu_test", "name": "run_command", "args": {"CommandLine": command}},
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


def _parse_frontmatter(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, flags=re.DOTALL)
    assert match, f"Missing YAML frontmatter in {path}"
    return match.group(1)


class SchemaAndStructureTests(unittest.TestCase):
    def test_plugin_manifests_follow_strict_schema(self) -> None:
        expected_plugins = ["dev-core", "dev-harness", "profile-academic", "profile-design"]
        found = sorted(p.name for p in PLUGINS_DIR.iterdir() if p.is_dir())
        self.assertEqual(found, expected_plugins)

        for name in expected_plugins:
            manifest_path = PLUGINS_DIR / name / "plugin.json"
            self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
            unknown = set(data) - ALLOWED_PLUGIN_FIELDS
            self.assertEqual(unknown, set(), f"Unknown fields in {manifest_path}: {unknown}")
            self.assertEqual(data.get("name"), name)
            self.assertRegex(data["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
            self.assertTrue(isinstance(data.get("description"), str) and data["description"].strip())
            self.assertNotIn("disabled", data, f"Do not ship disabled plugin: {manifest_path}")

        # dev-core must stay globally safe (no hooks, no workspace rules)
        self.assertFalse((DEV_CORE / "hooks.json").exists())
        self.assertFalse((DEV_CORE / "rules").exists())

    def test_hooks_json_schema_and_execution_from_plugin_root(self) -> None:
        self.assertTrue(HOOKS_JSON.is_file())
        self.assertFalse((DEV_HARNESS / "hooks" / "hooks.json").exists())
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))

        all_events: set[str] = set()
        commands: dict[str, str] = {}
        for hook_name, spec in cfg.items():
            self.assertIsInstance(spec, dict, hook_name)
            for event, entries in spec.items():
                if event == "enabled":
                    continue
                all_events.add(event)
                self.assertIsInstance(entries, list, f"{hook_name}.{event}")
                if event in {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}:
                    for handler in entries:
                        self.assertNotIn("matcher", handler)
                        self.assertNotIn("hooks", handler)
                        cmd = handler["command"]
                        commands[event] = cmd
                        self._assert_clean_python_cmd(cmd)
                elif event in {"PreToolUse", "PostToolUse"}:
                    for group in entries:
                        self.assertIn("matcher", group)
                        self.assertIn("hooks", group)
                        for handler in group["hooks"]:
                            cmd = handler["command"]
                            commands[event] = cmd
                            self._assert_clean_python_cmd(cmd)

        self.assertEqual(all_events, {"SessionStart", "PreInvocation", "PreToolUse", "Stop"})
        self.assertNotIn("PostToolUse", all_events)
        self.assertEqual(cfg["dev-harness-git-guard"]["PreToolUse"][0]["matcher"], "run_command")

        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/x")
            env = {**os.environ, "PLUGIN_DATA": str(Path(td) / "plugin_data")}
            cases = [
                ("SessionStart", json.dumps({"hookEventName": "SessionStart", "workspacePaths": [str(repo)]}), {}),
                ("PreInvocation", json.dumps({"hookEventName": "PreInvocation", "conversationId": "c1", "initialNumSteps": 0, "cwd": str(repo)}), {}),
                ("PreToolUse", json.dumps(make_pre_tool_payload("git commit --no-verify -m x", cwd=repo)), {"decision": "deny"}),
                ("Stop", json.dumps({"hookEventName": "Stop", "conversationId": "c1", "terminationReason": "NO_TOOL_CALL", "cwd": str(repo)}), {"decision": "stop"}),
            ]
            for event, raw_in, expected in cases:
                cmd = commands[event]
                proc = subprocess.run(
                    ["cmd", "/c", cmd] if os.name == "nt" else ["sh", "-c", cmd],
                    input=raw_in, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    cwd=str(DEV_HARNESS), env=env, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{event} failed: {proc.stderr}")
                self.assertEqual(proc.stderr, "", f"{event} wrote stderr: {proc.stderr}")
                parsed = json.loads(proc.stdout.strip())
                for k, v in expected.items():
                    self.assertEqual(parsed.get(k), v, f"{event}: {parsed}")

    def _assert_clean_python_cmd(self, cmd: str) -> None:
        self.assertTrue(cmd.startswith("python scripts/"), f"Expected clean single python command: {cmd}")
        for forbidden in ("||", "python3", "py -3", "2>/dev/null", "2>nul"):
            self.assertNotIn(forbidden, cmd)

    def test_diff_reviewer_is_strictly_read_only(self) -> None:
        agent_md = DEV_CORE / "agents" / "diff-reviewer.md"
        fm = _parse_frontmatter(agent_md)
        self.assertIn("name: diff-reviewer", fm)
        self.assertIn("subagent: true", fm)
        self.assertIn("mainAgent: false", fm)
        tools = re.findall(r"^\s*-\s+([a-z_]+)\s*$", fm, flags=re.MULTILINE)
        self.assertEqual(tools, ["read_file", "send_message"])
        for forbidden in ("run_command", "edit_file", "write_file"):
            self.assertNotIn(forbidden, fm)

    def test_rules_skills_links_and_size_budgets(self) -> None:
        # Plugin rules must have no YAML frontmatter and stay within line limits
        rule_limits = {
            DEV_HARNESS / "rules" / "AGENTS.md": 25,
            PROFILE_ACADEMIC / "rules" / "AGENTS.md": 20,
            PROFILE_DESIGN / "rules" / "AGENTS.md": 25,
            TEMPLATE_DIR / "AGENTS.md": 30,
        }
        for path, max_lines in rule_limits.items():
            text = path.read_text(encoding="utf-8")
            self.assertFalse(text.startswith("---"), f"Rule file must not have frontmatter: {path}")
            self.assertLessEqual(len(text.splitlines()), max_lines, f"{path} exceeded {max_lines} lines")
            self.assertNotIn(".agents/scripts/", text)
            self.assertNotIn("$PLUGIN_ROOT", text)
            self.assertNotIn("python ../scripts/", text)
            for rel_target in re.findall(r"\[[^\]]+\]\(([^)]+\.py)\)", text):
                resolved = (path.parent / rel_target).resolve()
                self.assertTrue(resolved.is_file(), f"Broken script link {rel_target} in {path}")

        # Script line budgets
        self.assertLessEqual(len(GUARD_SCRIPT.read_text(encoding="utf-8").splitlines()), 90)
        self.assertLessEqual(len(VERIFY_SCRIPT.read_text(encoding="utf-8").splitlines()), 450)
        self.assertLessEqual(len(PREFLIGHT_SCRIPT.read_text(encoding="utf-8").splitlines()), 140)

        # Skills frontmatter, relative links, no .agents/scripts/ or $PLUGIN_ROOT
        for skill_md in PLUGINS_DIR.rglob("SKILL.md"):
            fm = _parse_frontmatter(skill_md)
            self.assertIn(f"name: {skill_md.parent.name}", fm)
            self.assertIn("description:", fm)
            text = skill_md.read_text(encoding="utf-8")
            self.assertNotIn(".agents/scripts/", text)
            self.assertNotIn("$PLUGIN_ROOT", text)
            self.assertNotIn("python ../scripts/", text)
            for rel_target in re.findall(r"\[[^\]]+\]\(([^)]+\.py)\)", text):
                resolved = (skill_md.parent / rel_target).resolve()
                self.assertTrue(resolved.is_file(), f"Broken script link {rel_target} in {skill_md}")

        # profile-design skills <= 6 KB total, <= 2 skills
        design_skills = list((PROFILE_DESIGN / "skills").rglob("SKILL.md"))
        self.assertLessEqual(len(design_skills), 2)
        self.assertLessEqual(sum(p.stat().st_size for p in design_skills), 6144)

        # template/ has 0 Python files and valid plugins.json.example + .gitignore
        self.assertEqual(list(TEMPLATE_DIR.rglob("*.py")), [])
        example = json.loads((TEMPLATE_DIR / ".agents" / "plugins.json.example").read_text(encoding="utf-8"))
        self.assertTrue(example["entries"][0]["path"].endswith("/plugins"))
        self.assertIsInstance(example["entries"][0]["include_only"], list)
        gi_lines = set((TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8").splitlines())
        for required in (".env", ".env.*", "!.env.example", ".agents/plugins.json", "design-preview.html"):
            self.assertIn(required, gi_lines)

    def test_optional_agy_plugin_validate_strict(self) -> None:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            self.skipTest("agy CLI not found on PATH")
        for plugin_dir in sorted(p for p in PLUGINS_DIR.iterdir() if p.is_dir()):
            proc = subprocess.run(
                [agy_bin, "plugin", "validate", "--strict", str(plugin_dir)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{plugin_dir.name}: {proc.stdout}\n{proc.stderr}")


class GuardHookTests(unittest.TestCase):
    def test_guard_fails_safe_and_never_auto_allows(self) -> None:
        for bad in ("", "not-json", json.dumps(["list"]), json.dumps({"toolCall": {"args": {}}})):
            rc, data, stderr = invoke_script(GUARD_SCRIPT, bad)
            self.assertEqual(rc, 0)
            self.assertEqual(stderr, "")
            self.assertEqual(data["decision"], "ask")
            self.assertIn("reason", data)

        for cmd in ("rm -rf /", "ls -la", "pytest -q", "git status", 'git commit -m "feat: clean login init"'):
            rc, data, _ = invoke_script(GUARD_SCRIPT, make_pre_tool_payload(cmd))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask", f"Must never auto-allow: {cmd}")
            self.assertNotIn("reason", data)

    def test_guard_bypasses_env_files_commit_pathspecs_and_force_ask(self) -> None:
        self.assertEqual(GUARD_MOD._commit_pathspecs(["-m", "explain config/.env"]), [])
        self.assertEqual(GUARD_MOD._commit_pathspecs(["-m", "x", "--", ".env"]), [".env"])

        deny_cmds = (
            'git commit --no-verify -m "x"',
            'git commit -n -m "x"',
            'git commit -an -m "x"',
            'git commit -m"fix: format" --no-verify',
            "git push --no-verify origin feat/x",
            'git -c core.hooksPath=/dev/null commit -m "x"',
            'git --config-env=core.hooksPath=X commit -m "x"',
            "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\" git commit -m x",
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath git commit -m x",
            "$env:GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\"; git commit -m x",
            "$env:GIT_CONFIG_COUNT = 1; & git commit -m x",
            "git config core.hooksPath /dev/null",
            "git config --unset core.hooksPath",
            "git add .env",
            "git add config/.env.production",
            'git commit -m "x" .env',
            'git commit -m "x" -- .env',
            "git commit -F msg.txt sub/.env.prod",
            'git --work-tree /tmp/wt commit --no-verify -m "x"',
        )
        for cmd in deny_cmds:
            decision, _ = GUARD_MOD.evaluate_command(cmd, is_windows=False)
            self.assertEqual(decision, "deny", f"Expected deny: {cmd}")

        for cmd in (r"git add .\.env", r"git add sub\.env.prod"):
            decision, _ = GUARD_MOD.evaluate_command(cmd, is_windows=True)
            self.assertEqual(decision, "deny", f"Expected deny on Windows: {cmd}")

        ask_cmds = (
            "git add .env.example",
            "git config core.hooksPath .githooks",
            "git config --get core.hooksPath",
            'git commit -m"fix: clean login init"',
            'git commit -m "docs: explain config/.env"',
            'git commit -am "docs: mention .env setup"',
            'git commit --message "explain config/.env"',
            'git commit -m "docs: explain GIT_CONFIG_COUNT=1"',
            'rg "GIT_CONFIG_COUNT="',
        )
        for cmd in ask_cmds:
            decision, _ = GUARD_MOD.evaluate_command(cmd, is_windows=False)
            self.assertEqual(decision, "ask", f"Expected ask: {cmd}")

        force_ask_cmds = (
            "git push",
            "git push -u origin feat/x",
            "git --git-dir /tmp/x push",
            'gh pr create --base main --title "x" --body "y"',
            'gh -R owner/repo pr create --title "x" --body "y"',
            "gh pr merge 3 --squash",
        )
        for cmd in force_ask_cmds:
            decision, _ = GUARD_MOD.evaluate_command(cmd, is_windows=False)
            self.assertEqual(decision, "force_ask", f"Expected force_ask: {cmd}")


class VerifyHookTests(unittest.TestCase):
    def _run_verify_cli(self, repo: Path, env: dict[str, str], *extra: str) -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(VERIFY_SCRIPT), "--cwd", str(repo), "--json", *extra],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False,
        )
        return proc.returncode, json.loads(proc.stdout.strip())

    def test_verify_cli_skip_pass_fail_tail_timeout_and_non_code_exts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "proj", branch="feat/v")
            env = {**os.environ, "PLUGIN_DATA": str(td_path / "pdata")}
            cfg_path = repo / ".agents" / "verify.json"
            cfg_path.parent.mkdir(parents=True)
            py = f'"{sys.executable}"'

            cfg_path.write_text(json.dumps({"steps": []}), encoding="utf-8")
            rc, data = self._run_verify_cli(repo, env)
            self.assertEqual((rc, data["status"]), (0, "skipped"))

            cfg_path.write_text(json.dumps({"steps": [{"name": "s1", "command": f"{py} -c \"print('ok')\""}, f"{py} -c \"print('ok2')\""]}), encoding="utf-8")
            rc, data = self._run_verify_cli(repo, env)
            self.assertEqual((rc, data["status"], len(data["results"])), (0, "passed", 2))

            marker = repo / "step2_ran.txt"
            fail_cmd = f'{py} -c "import sys; [print(f\'line-{{i}}\') for i in range(60)]; sys.exit(2)"'
            step2_cmd = f'{py} -c "open(\'{marker.as_posix()}\', \'w\').write(\'ran\')"'
            cfg_path.write_text(json.dumps({"steps": [{"name": "lint", "command": fail_cmd}, {"name": "test", "command": step2_cmd}], "tailLines": 5}), encoding="utf-8")
            rc, data = self._run_verify_cli(repo, env)
            self.assertEqual((rc, data["status"], data["failedStep"]["name"]), (1, "failed", "lint"))
            self.assertFalse(marker.exists())
            self.assertIn("55 earlier line(s) omitted", data["failedStep"]["tail"])

            sleep_cmd = f'{py} -c "import time; time.sleep(5)"'
            cfg_path.write_text(json.dumps({"steps": [{"name": "slow", "command": sleep_cmd, "timeoutSeconds": 0.5}]}), encoding="utf-8")
            rc, data = self._run_verify_cli(repo, env)
            self.assertEqual((rc, data["failedStep"]["returncode"]), (1, 124))

            # Non-code docs/PDF/PNG do not trigger --require-steps-if-code
            cfg_path.write_text(json.dumps({"steps": []}), encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "brief.pdf").write_bytes(b"%PDF-1.4\n")
            (repo / "docs" / "ui.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            run_git(repo, "add", ".agents/verify.json", "docs/brief.pdf", "docs/ui.png")
            run_git(repo, "commit", "-m", "docs: add brief")
            rc, data = self._run_verify_cli(repo, env, "--require-steps-if-code")
            self.assertEqual((rc, data["status"]), (0, "skipped"))

            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "src/app.py")
            run_git(repo, "commit", "-m", "feat: app")
            rc, data = self._run_verify_cli(repo, env, "--require-steps-if-code")
            self.assertEqual((rc, data["status"]), (1, "failed"))

    def test_preinvocation_stop_qa_commit_cache_untracked_parallel_and_continuations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdata = td_path / "plugin_data"
            env = {**os.environ, "PLUGIN_DATA": str(pdata)}
            repo = init_temp_repo(td_path / "proj", branch="feat/v")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            (repo / ".githooks").mkdir()
            (repo / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(repo, "add", "app.py", ".githooks/pre-commit")
            run_git(repo, "commit", "-m", "feat: init")

            # SessionStart warns when hooks inactive & verify.json missing
            rc, sdata, _ = invoke_script(VERIFY_SCRIPT, {"hookEventName": "SessionStart", "workspacePaths": [str(repo)]}, ["--session-start"], env=env)
            self.assertEqual(rc, 0)
            msg = sdata["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("core.hooksPath", msg)
            self.assertIn("verify.json", msg)

            py = f'"{sys.executable}"'
            cfg_path = repo / ".agents" / "verify.json"
            cfg_path.parent.mkdir(parents=True)
            fail_cmd = f'{py} -c "import sys; print(\'boom\'); sys.exit(1)"'
            cfg_path.write_text(json.dumps({"steps": [{"name": "test", "command": fail_cmd}], "maxContinuations": 2}), encoding="utf-8")
            run_git(repo, "add", ".agents/verify.json")
            run_git(repo, "commit", "-m", "chore: verify config")
            run_git(repo, "config", "core.hooksPath", ".githooks")

            rc, sdata, _ = invoke_script(VERIFY_SCRIPT, {"hookEventName": "SessionStart", "workspacePaths": [str(repo)]}, ["--session-start"], env=env)
            self.assertEqual((rc, sdata), (0, {}))

            # 1. Q&A with pre-existing dirty WIP (even after read-only commands) -> Stop returns "stop"
            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
            pre_qa = {"hookEventName": "PreInvocation", "conversationId": "conv-qa", "initialNumSteps": 4, "cwd": str(repo)}
            rc, out, _ = invoke_script(VERIFY_SCRIPT, pre_qa, ["--snapshot-turn"], env=env)
            self.assertEqual((rc, out), (0, {}))
            snap_files = list(pdata.glob("turn-*.json"))
            self.assertEqual(len(snap_files), 1)
            first_mtime = snap_files[0].stat().st_mtime_ns

            # Second PreInvocation in same turn -> early return without rewriting snapshot
            rc, out, _ = invoke_script(VERIFY_SCRIPT, pre_qa, ["--snapshot-turn"], env=env)
            self.assertEqual((rc, out), (0, {}))
            self.assertEqual(snap_files[0].stat().st_mtime_ns, first_mtime)

            # Doc-only edit & doc-only commit do NOT change code fingerprint -> still "stop"
            (repo / "README.md").write_text("# Docs\n", encoding="utf-8")
            run_git(repo, "add", "README.md")
            run_git(repo, "commit", "-m", "docs: readme")
            stop_qa = {"hookEventName": "Stop", "conversationId": "conv-qa", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False, "cwd": str(repo)}
            rc, data, _ = invoke_script(VERIFY_SCRIPT, stop_qa, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "stop"))
            self.assertEqual(list(pdata.glob("turn-*.json")), [], "Snapshot must be cleaned on stop")

            # 2. Code mutation + git commit + maxContinuations limit
            pre_edit = {"hookEventName": "PreInvocation", "conversationId": "conv-edit", "initialNumSteps": 10, "cwd": str(repo)}
            invoke_script(VERIFY_SCRIPT, pre_edit, ["--snapshot-turn"], env=env)
            (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
            run_git(repo, "add", "app.py")
            run_git(repo, "commit", "-m", "feat: unverified")

            stop_edit = {"hookEventName": "Stop", "conversationId": "conv-edit", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False, "cwd": str(repo)}
            rc, data, _ = invoke_script(VERIFY_SCRIPT, stop_edit, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "continue"))
            self.assertIn("attempt 1/2", data["reason"])
            self.assertEqual(len(list(pdata.glob("turn-*.json"))), 1, "Snapshot kept during continuation")

            rc, data, _ = invoke_script(VERIFY_SCRIPT, {**stop_edit, "executionNum": 1, "continuationActive": True}, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "continue"))
            self.assertIn("attempt 2/2", data["reason"])

            rc, data, _ = invoke_script(VERIFY_SCRIPT, {**stop_edit, "executionNum": 2, "continuationActive": True}, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "stop"))
            self.assertEqual(list(pdata.glob("turn-*.json")), [], "Snapshot cleared at maxContinuations")

            # Terminal ERROR / USER_CANCELED clean up snapshot
            for reason in ("ERROR", "USER_CANCELED"):
                invoke_script(VERIFY_SCRIPT, pre_edit, ["--snapshot-turn"], env=env)
                rc, data, _ = invoke_script(VERIFY_SCRIPT, {**stop_edit, "terminationReason": reason}, ["--stop-hook"], env=env)
                self.assertEqual((rc, data["decision"]), (0, "stop"))
                self.assertEqual(list(pdata.glob("turn-*.json")), [])

            # 3. Commit-invariant PASS cache + untracked file mutation detection
            counter_file = td_path / "runs.txt"
            count_cmd = f'{py} -c "from pathlib import Path; p = Path(r\'{counter_file}\'); n = int(p.read_text()) if p.exists() else 0; p.write_text(str(n + 1))"'
            cfg_path.write_text(json.dumps({"steps": [{"name": "test", "command": count_cmd}]}), encoding="utf-8")
            run_git(repo, "add", ".agents/verify.json")
            run_git(repo, "commit", "-m", "chore: counter verify")

            # Snapshot before edit, edit app.py, run CLI verify (run #1)
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "PreInvocation", "conversationId": "conv-cache", "initialNumSteps": 1, "cwd": str(repo)}, ["--snapshot-turn"], env=env)
            (repo / "app.py").write_text("x = 4\n", encoding="utf-8")
            rc, _ = self._run_verify_cli(repo, env)
            self.assertEqual(rc, 0)
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "1")

            # Commit exact verified state -> Stop sees PASS cache hit (still 1!)
            run_git(repo, "add", "app.py")
            run_git(repo, "commit", "-m", "feat: verified")
            rc, data, _ = invoke_script(VERIFY_SCRIPT, {"hookEventName": "Stop", "conversationId": "conv-cache", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(repo)}, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "stop"))
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "1")

            # Create untracked code file -> Stop triggers verify (becomes 2)
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "PreInvocation", "conversationId": "conv-untracked", "initialNumSteps": 1, "cwd": str(repo)}, ["--snapshot-turn"], env=env)
            (repo / "extra.py").write_text("y = 1\n", encoding="utf-8")
            rc, data, _ = invoke_script(VERIFY_SCRIPT, {"hookEventName": "Stop", "conversationId": "conv-untracked", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(repo)}, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "stop"))
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "2")

            # Modify untracked code file -> hash-object invalidates cache (becomes 3)
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "PreInvocation", "conversationId": "conv-untracked", "initialNumSteps": 5, "cwd": str(repo)}, ["--snapshot-turn"], env=env)
            (repo / "extra.py").write_text("y = 2\n", encoding="utf-8")
            rc, data, _ = invoke_script(VERIFY_SCRIPT, {"hookEventName": "Stop", "conversationId": "conv-untracked", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(repo)}, ["--stop-hook"], env=env)
            self.assertEqual((rc, data["decision"]), (0, "stop"))
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "3")

            # 4. Parallel conversations isolation
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "PreInvocation", "conversationId": "conv-A", "initialNumSteps": 1, "cwd": str(repo)}, ["--snapshot-turn"], env=env)
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "PreInvocation", "conversationId": "conv-B", "initialNumSteps": 1, "cwd": str(repo)}, ["--snapshot-turn"], env=env)
            self.assertEqual(len(list(pdata.glob("turn-*.json"))), 2)
            # conv-A finishes Q&A without changes
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "Stop", "conversationId": "conv-A", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(repo)}, ["--stop-hook"], env=env)
            self.assertEqual(len(list(pdata.glob("turn-*.json"))), 1)
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "3")
            # conv-B edits code -> Stop catches it and runs verify (becomes 4)
            (repo / "app.py").write_text("x = 5\n", encoding="utf-8")
            invoke_script(VERIFY_SCRIPT, {"hookEventName": "Stop", "conversationId": "conv-B", "executionNum": 0, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(repo)}, ["--stop-hook"], env=env)
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "4")

            # 5. Distinct repo canonical hash prevents cross-repo PASS cache collision
            repo2 = init_temp_repo(td_path / "proj2", branch="feat/v")
            (repo2 / ".agents").mkdir()
            (repo2 / ".agents" / "verify.json").write_text(cfg_path.read_text(encoding="utf-8"), encoding="utf-8")
            (repo2 / "app.py").write_text("x = 5\n", encoding="utf-8")
            (repo2 / "extra.py").write_text("y = 2\n", encoding="utf-8")
            run_git(repo2, "add", ".agents/verify.json", "app.py")
            run_git(repo2, "commit", "-m", "feat: identical content")
            self.assertNotEqual(VERIFY_MOD._pass_cache_paths(repo)[0], VERIFY_MOD._pass_cache_paths(repo2)[0])


class PreflightTests(unittest.TestCase):
    def run_preflight(self, repo: Path) -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(PREFLIGHT_SCRIPT), "--cwd", str(repo), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_preflight_hygiene_no_homemade_regexes_and_gitleaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "repo", branch="feat/s")
            global_ig = td_path / "global_ignore"
            global_ig.write_text(".env\n.env.*\n", encoding="utf-8")
            run_git(repo, "config", "core.excludesFile", str(global_ig))

            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (repo / ".env").write_text("A=1\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "config.py").write_text('password = "secret12345"\n', encoding="utf-8")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "x.pyc").write_bytes(b"\x00\x01")
            run_git(repo, "add", "-f", ".gitignore", ".env", "src/config.py", "__pycache__/x.pyc")
            run_git(repo, "commit", "-m", "feat: bad")

            with mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value=None):
                res = PREFLIGHT_MOD.scan_repo(repo)
            codes = {(e["code"], e.get("path", "")) for e in res["errors"]}
            self.assertIn(("tracked-env", ".env"), codes)
            self.assertIn(("env-not-ignored", ".gitignore"), codes)
            self.assertIn(("tracked-junk", "__pycache__/x.pyc"), codes)
            self.assertFalse(any(e["code"].startswith("secret-") for e in res["errors"]), "Homemade secret regexes must be removed")

            # Clean repo + gitleaks mock + hooksPath normalization
            clean = init_temp_repo(td_path / "clean", branch="feat/c")
            (clean / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (clean / ".githooks").mkdir()
            (clean / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(clean, "add", ".")
            run_git(clean, "commit", "-m", "chore: setup")

            with mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value=None):
                res_w = PREFLIGHT_MOD.scan_repo(clean)
            self.assertEqual(res_w["errors"], [])
            warn_codes = {w["code"] for w in res_w["warnings"]}
            self.assertTrue({"githooks-inactive", "gitleaks-not-installed", "template-files-present"} <= warn_codes)

            run_git(clean, "config", "core.hooksPath", "./.githooks")
            rc, data = self.run_preflight(clean)
            self.assertEqual(rc, 0)
            self.assertNotIn("githooks-inactive", {w["code"] for w in data["warnings"]})

            real_run = subprocess.run
            def fake_gl(cmd: list[str], *a: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
                if cmd[0] == "/fake/gitleaks":
                    return subprocess.CompletedProcess(cmd, 1, "Finding: leak\nFile: a.py\n", "")
                return real_run(cmd, *a, **kw)

            with mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value="/fake/gitleaks"):
                with mock.patch.object(PREFLIGHT_MOD.subprocess, "run", side_effect=fake_gl):
                    res_gl = PREFLIGHT_MOD.scan_repo(clean)
                    self.assertIn("gitleaks", {e["code"] for e in res_gl["errors"]})

    def test_self_repo_preflight_passes(self) -> None:
        rc, data = self.run_preflight(REPO_ROOT)
        self.assertEqual(rc, 0, data["errors"])


class DesignScriptsTests(unittest.TestCase):
    def test_contrast_wcag_aa_aaa_and_file_mode(self) -> None:
        self.assertAlmostEqual(CONTRAST_MOD.contrast_ratio("#000000", "#FFFFFF"), 21.0, places=2)
        self.assertAlmostEqual(CONTRAST_MOD.contrast_ratio("#333", "#fff"), 12.63, places=2)

        for args, expected_rc in (
            (["#111111", "#FFFFFF"], 0),
            (["#767676", "#FFFFFF", "--level", "aa"], 0),
            (["#767676", "#FFFFFF", "--level", "aaa"], 1),
            (["#777777", "#FFFFFF", "--level", "aa"], 1),
            (["#777777", "#FFFFFF", "--level", "aa-large"], 0),
            (["#GGGGGG", "#FFFFFF"], 1),
        ):
            proc = subprocess.run([sys.executable, str(CONTRAST_SCRIPT), *args], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, expected_rc, f"{args}: {proc.stdout}{proc.stderr}")

        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "DESIGN.md"
            md.write_text("| text-primary | #111111 | #FFFFFF |\n| bad-muted | #999999 | #FFFFFF |\n", encoding="utf-8")
            proc = subprocess.run([sys.executable, str(CONTRAST_SCRIPT), "--file", str(md)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("PASS", proc.stdout)
            self.assertIn("FAIL", proc.stdout)

    def test_check_tokens_detects_hardcoded_and_avoids_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            src.mkdir()
            (src / "tokens.css").write_text(":root { --accent: #ff00aa; }\n", encoding="utf-8")
            (src / "theme.tsx").write_text("export const color = '#123456';\n", encoding="utf-8")
            (src / "Button.test.tsx").write_text("expect(c).toBe('#ff0000');\n", encoding="utf-8")
            (src / "logic.ts").write_text("const hex = '#ff0000';\n", encoding="utf-8")
            (src / "Clean.tsx").write_text(
                '<a href="#abc">Jump</a>\n'
                '<a href="#ff00aa">Section</a>\n'
                '<div id="#fff">Box</div>\n'
                '<svg><rect fill="url(#abc)" /></svg>\n'
                '<span style={{ color: "#123456" }} /> // token-ok\n',
                encoding="utf-8",
            )
            proc = subprocess.run([sys.executable, str(CHECK_TOKENS_SCRIPT), "--root", str(src)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stdout)

            (src / "Hero.tsx").write_text('<h1 style={{ color: "#ff00aa", background: "rgba(0, 0, 0, 0.5)" }}>Hi</h1>\n', encoding="utf-8")
            proc = subprocess.run([sys.executable, str(CHECK_TOKENS_SCRIPT), "--root", str(src)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("Hero.tsx:1: #ff00aa", proc.stdout)
            self.assertIn("Hero.tsx:1: rgba(0, 0, 0, 0.5)", proc.stdout)

            proc_ign = subprocess.run([sys.executable, str(CHECK_TOKENS_SCRIPT), "--root", str(src), "--ignore", "Hero.tsx"], capture_output=True, text=True, check=False)
            self.assertEqual(proc_ign.returncode, 0, proc_ign.stdout)


class GitHooksTests(unittest.TestCase):
    def test_template_hooks_lf_and_execution(self) -> None:
        for hook in (PRE_COMMIT_HOOK, PRE_PUSH_HOOK):
            raw = hook.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{hook.name} must use LF line endings")
            if os.name != "nt":
                self.assertTrue(bool(hook.stat().st_mode & stat.S_IXUSR), f"{hook.name} must be executable")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "repo", branch="main")
            run_git(repo, "config", "core.hooksPath", str(TEMPLATE_DIR / ".githooks"))
            run_git(repo, "config", "core.quotePath", "true")

            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "app.py")
            res = run_git(repo, "commit", "-m", "bad on main")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("protected branch", res.stderr)

            run_git(repo, "checkout", "-b", "feat/init")
            self.assertEqual(run_git(repo, "commit", "-m", "feat: init").returncode, 0)

            (repo / "relatório").mkdir()
            (repo / "relatório" / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", "relatório/.env")
            res = run_git(repo, "commit", "-m", "bad env")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("environment secret", res.stderr)
            run_git(repo, "reset", "HEAD", "relatório/.env")

            (repo / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
            run_git(repo, "add", ".env.example")
            self.assertEqual(run_git(repo, "commit", "-m", "chore: env example").returncode, 0)

            # pre-push blocks main, allows feature branch
            remote = td_path / "remote.git"
            remote.mkdir()
            self.assertEqual(run_git(remote, "init", "--bare").returncode, 0)
            run_git(repo, "remote", "add", "origin", str(remote))
            run_git(repo, "checkout", "-b", "main")
            res_main = run_git(repo, "push", "origin", "main")
            self.assertNotEqual(res_main.returncode, 0)
            self.assertIn("protected branch", res_main.stderr)
            run_git(repo, "checkout", "feat/init")
            self.assertEqual(run_git(repo, "push", "origin", "feat/init").returncode, 0)


if __name__ == "__main__":
    unittest.main()
