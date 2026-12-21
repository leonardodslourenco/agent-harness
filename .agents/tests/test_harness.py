#!/usr/bin/env python3
"""Cross-platform test suite for the workflow harness.

Covers `.agents/hooks.json` (`SessionStart` + `PreToolUse` + `Stop`),
`.agents/scripts/guard.py`, `.agents/scripts/verify.py`,
`.agents/scripts/preflight.py`, and `.githooks/`.

Run from repository root:
    python3 -m unittest discover -s .agents/tests -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / ".agents"
GUARD_SCRIPT = AGENTS_DIR / "scripts" / "guard.py"
VERIFY_SCRIPT = AGENTS_DIR / "scripts" / "verify.py"
PREFLIGHT_SCRIPT = AGENTS_DIR / "scripts" / "preflight.py"
HOOKS_JSON = AGENTS_DIR / "hooks.json"
PRE_COMMIT_HOOK = REPO_ROOT / ".githooks" / "pre-commit"
PRE_PUSH_HOOK = REPO_ROOT / ".githooks" / "pre-push"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GUARD_MOD = _load_module("workflow_guard", GUARD_SCRIPT)
VERIFY_MOD = _load_module("workflow_verify", VERIFY_SCRIPT)
PREFLIGHT_MOD = _load_module("workflow_preflight", PREFLIGHT_SCRIPT)


def run_git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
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


def invoke_script(script: Path, payload: Any, extra_args: list[str] | None = None, cwd: Path | None = None) -> tuple[int, dict[str, Any], str]:
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, str(script), *(extra_args or [])],
        input=raw_in,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd or AGENTS_DIR),
        check=False,
    )
    return proc.returncode, json.loads(proc.stdout.strip()), proc.stderr


def make_pre_tool_payload(command: str, cwd: Path | None = None, arg_cwd: Path | None = None) -> dict[str, Any]:
    args: dict[str, Any] = {"CommandLine": command}
    if arg_cwd is not None:
        args["Cwd"] = str(arg_cwd)
    payload: dict[str, Any] = {
        "hookEventName": "PreToolUse",
        "toolCall": {"id": "toolu_test", "name": "run_command", "args": args},
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


class GuardHookTests(unittest.TestCase):
    def test_hooks_json_schema_and_execution_from_agents_dir(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        self.assertIn("workflow-session-check", cfg)
        self.assertIn("workflow-git-guard", cfg)
        self.assertIn("workflow-edit-tracker", cfg)
        self.assertIn("workflow-verify-stop", cfg)

        session_handlers = cfg["workflow-session-check"]["SessionStart"]
        self.assertIsInstance(session_handlers, list)
        self.assertNotIn("matcher", session_handlers[0])
        session_cmd = session_handlers[0]["command"]

        pre_groups = cfg["workflow-git-guard"]["PreToolUse"]
        self.assertEqual(pre_groups[0]["matcher"], "run_command")
        pre_cmd = pre_groups[0]["hooks"][0]["command"]

        post_groups = cfg["workflow-edit-tracker"]["PostToolUse"]
        self.assertIn("edit_file", post_groups[0]["matcher"])
        post_cmd = post_groups[0]["hooks"][0]["command"]

        stop_handlers = cfg["workflow-verify-stop"]["Stop"]
        self.assertIsInstance(stop_handlers, list)
        self.assertNotIn("matcher", stop_handlers[0])
        stop_cmd = stop_handlers[0]["command"]

        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="main")
            pre_payload = json.dumps(make_pre_tool_payload('git commit -m "bad"', cwd=repo))
            post_payload = json.dumps(
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-1",
                    "lastUserInput": "edit doc",
                    "cwd": str(repo),
                    "toolCall": {"id": "t1", "name": "edit_file", "args": {"Path": str(repo / "README.md")}},
                }
            )
            stop_payload = json.dumps({"hookEventName": "Stop", "terminationReason": "NO_TOOL_CALL", "cwd": str(repo)})
            session_payload = json.dumps({"hookEventName": "SessionStart", "workspacePaths": [str(repo)]})

            if os.name == "nt":
                invocations = [(pre_cmd, True), (["cmd", "/c", pre_cmd], False)]
            else:
                invocations = [(["sh", "-c", pre_cmd], False)]

            for args, use_shell in invocations:
                proc = subprocess.run(
                    args, shell=use_shell, input=pre_payload, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", cwd=str(AGENTS_DIR), check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout.strip())["decision"], "deny")
                if os.name == "nt":
                    self.assertEqual(proc.stderr, "")

            for hook_cmd, hook_in, expected in (
                (post_cmd, post_payload, {}),
                (stop_cmd, stop_payload, {"decision": "stop"}),
                (session_cmd, session_payload, {}),
            ):
                proc = subprocess.run(
                    hook_cmd if os.name == "nt" else ["sh", "-c", hook_cmd],
                    shell=(os.name == "nt"),
                    input=hook_in,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=str(AGENTS_DIR),
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout.strip()), expected)
                if os.name == "nt":
                    self.assertEqual(proc.stderr, "")

    @unittest.skipIf(os.name == "nt", "POSIX PATH symlink fallback test")
    def test_hooks_command_fallbacks_for_python2_and_py_launcher(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        cmd = cfg["workflow-git-guard"]["PreToolUse"][0]["hooks"][0]["command"]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "repo", branch="main")
            payload = json.dumps(make_pre_tool_payload('git commit -m "bad"', cwd=repo))

            bin_dir = td_path / "bin"
            bin_dir.mkdir()
            py2 = bin_dir / "python"
            py2.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            py2.chmod(0o755)
            py3 = bin_dir / "python3"
            py3.write_text("#!/bin/sh\nexit 127\n", encoding="utf-8")
            py3.chmod(0o755)
            py_launcher = bin_dir / "py"
            py_launcher.write_text(f'#!/bin/sh\nif [ "$1" = "-3" ]; then shift; fi\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
            py_launcher.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}:{os.environ.get('PATH', '')}"
            proc = subprocess.run(
                ["sh", "-c", cmd], input=payload, capture_output=True, text=True,
                encoding="utf-8", errors="replace", cwd=str(AGENTS_DIR), env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.strip())["decision"], "deny")

    def test_guard_fails_safe_and_never_auto_allows(self) -> None:
        for bad in ("", "not-json", json.dumps(["list"]), json.dumps({"toolCall": {"args": {}}})):
            rc, data, stderr = invoke_script(GUARD_SCRIPT, bad)
            self.assertEqual(rc, 0)
            self.assertEqual(stderr, "")
            self.assertEqual(data["decision"], "ask")
            self.assertIn("reason", data)

        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            for cmd in ("rm -rf /", "ls -la", "pytest -q", "git status", 'git commit -m "feat: clean login init"'):
                rc, data, _ = invoke_script(GUARD_SCRIPT, make_pre_tool_payload(cmd, cwd=feat))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "ask", f"Must never auto-allow: {cmd}")
                self.assertNotIn("reason", data)

    def test_guard_denies_protected_mutations_push_bypasses_and_env_add(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            main = init_temp_repo(Path(td) / "main", branch="main")
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")

            deny_on_main = (
                'git commit -m "bad"',
                "git merge feat/x",
                "git rebase feat/x",
                "git cherry-pick abc123",
                "git revert HEAD",
                "git am patch.mbox",
                "git pull",
                "git pull --rebase origin main",
                "git push",
                "git push origin HEAD",
                "git push -u origin",
                'echo ok | git commit -m "bad"',
                '& git commit -m "bad"',
            )
            for cmd in deny_on_main:
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(main), is_windows=False)
                self.assertEqual(decision, "deny", f"Expected deny on main: {cmd}")

            # Safe recovery / ff-only update on main remain allowed (ask)
            for cmd in ("git merge --abort", "git rebase --abort", "git pull --ff-only", "git pull --ff-only origin main"):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(main), is_windows=False)
                self.assertEqual(decision, "ask", f"Expected ask on main: {cmd}")

            deny_on_feat = (
                'git commit --no-verify -m "x"',
                'git commit -n -m "x"',
                'git commit -an -m "x"',
                'git commit -m"fix: format" --no-verify',
                "git push --no-verify origin feat/x",
                "git push origin main",
                "git push -u origin master",
                "git push origin HEAD:main",
                "git push origin +main",
                "git push origin feat/x:refs/heads/main",
                "git push --mirror origin",
                "git push --all",
                "git push --all origin",
                'git -c core.hooksPath=/dev/null commit -m "x"',
                'git --config-env=core.hooksPath=X commit -m "x"',
                "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\" git commit -m x",
                "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null git commit -m x",
                "$env:GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\"; git commit -m x",
                "$env:GIT_CONFIG_COUNT = 1; & git commit -m x",
                "& git push origin main",
                "git config core.hooksPath /dev/null",
                "git config --unset core.hooksPath",
                "git add .env",
                "git add config/.env.production",
                'git commit -m "x" .env',
                'git commit -m "x" -- .env',
                "git commit -F msg.txt sub/.env.prod",
                f'git -C "{main}" commit -m "x"',
            )
            for cmd in deny_on_feat:
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat), is_windows=False)
                self.assertEqual(decision, "deny", f"Expected deny on feat: {cmd}")

            # Windows backslash env paths
            for cmd in (r"git add .\.env", r"git add sub\.env.prod"):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat), is_windows=True)
                self.assertEqual(decision, "deny", f"Expected deny on Windows: {cmd}")

            # Legitimate commands stay ask or force_ask (including commit messages mentioning `.env`)
            for cmd in (
                "git add .env.example",
                "git config core.hooksPath .githooks",
                "git config --get core.hooksPath",
                'git commit -m"fix: clean login init"',
                'git commit -m "docs: explain config/.env"',
                'git commit -am "docs: mention .env setup"',
                'git commit --message "explain config/.env"',
            ):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat), is_windows=False)
                self.assertEqual(decision, "ask", f"Expected ask: {cmd}")

            for cmd in (
                "git push",
                "git push -u origin feat/x",
                "git push origin main:feat/x",
                'gh pr create --base main --title "x" --body "y"',
                'gh -R owner/repo pr create --title "x" --body "y"',
                "gh pr merge 3 --squash",
            ):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat), is_windows=False)
                self.assertEqual(decision, "force_ask", f"Expected force_ask: {cmd}")


class VerifyHookTests(unittest.TestCase):
    def _run_verify_cli(self, repo: Path, *extra: str) -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(VERIFY_SCRIPT), "--cwd", str(repo), "--json", *extra],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        return proc.returncode, json.loads(proc.stdout.strip())

    def test_verify_cli_skip_pass_fail_tail_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "proj", branch="feat/v")
            cfg_path = repo / ".agents" / "verify.json"
            cfg_path.parent.mkdir(parents=True)

            # 1. Empty steps -> skipped, exit 0
            cfg_path.write_text(json.dumps({"steps": []}), encoding="utf-8")
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 0)
            self.assertEqual(data["status"], "skipped")

            # 2. Passing multi-step -> exit 0
            py = f'"{sys.executable}"'
            cfg_path.write_text(
                json.dumps({"steps": [{"name": "step1", "command": f"{py} -c \"print('ok1')\""}, f"{py} -c \"print('ok2')\""]}),
                encoding="utf-8",
            )
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["status"], "passed")
            self.assertEqual(len(data["results"]), 2)

            # 3. Fail-fast with tail truncation
            marker = repo / "step2_ran.txt"
            fail_cmd = f'{py} -c "import sys; [print(f\'line-{{i}}\') for i in range(60)]; sys.exit(2)"'
            step2_cmd = f'{py} -c "open(\'{marker.as_posix()}\', \'w\').write(\'ran\')"'
            cfg_path.write_text(
                json.dumps({"steps": [{"name": "lint", "command": fail_cmd}, {"name": "test", "command": step2_cmd}], "tailLines": 5}),
                encoding="utf-8",
            )
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 1)
            self.assertEqual(data["status"], "failed")
            self.assertEqual(data["failedStep"]["name"], "lint")
            self.assertFalse(marker.exists(), "verify.py must stop fail-fast after first failing step")
            tail = data["failedStep"]["tail"]
            self.assertIn("55 earlier line(s) omitted", tail)
            self.assertIn("line-59", tail)
            self.assertNotIn("line-0\n", tail)

            # 4. Step timeout + total timeout budget handled cleanly (exit 124)
            sleep_cmd = f'{py} -c "import time; time.sleep(5)"'
            cfg_path.write_text(
                json.dumps({"steps": [{"name": "slow", "command": sleep_cmd, "timeoutSeconds": 0.5}]}),
                encoding="utf-8",
            )
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 1)
            self.assertEqual(data["failedStep"]["returncode"], 124)
            self.assertIn("timed out", data["failedStep"]["tail"])

            med_cmd = f'{py} -c "import time; time.sleep(0.4)"'
            cfg_path.write_text(
                json.dumps(
                    {
                        "steps": [{"name": "s1", "command": med_cmd}, {"name": "s2", "command": med_cmd}],
                        "timeoutSeconds": 5,
                        "totalTimeoutSeconds": 0.5,
                    }
                ),
                encoding="utf-8",
            )
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 1)
            self.assertEqual(data["failedStep"]["returncode"], 124)

            # 5. --require-steps-if-code skips docs/assets (incl. PDF/PNG) but fails once app code exists
            cfg_path.write_text(json.dumps({"steps": []}), encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
            (repo / "README.md").write_text("# Docs\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "enunciado.pdf").write_bytes(b"%PDF-1.4\n")
            (repo / "docs" / "arch.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            run_git(repo, "add", "AGENTS.md", "README.md", "docs/enunciado.pdf", "docs/arch.png", ".agents/verify.json")
            run_git(repo, "commit", "-m", "docs: setup with brief pdf and diagram")
            rc, data = self._run_verify_cli(repo, "--require-steps-if-code")
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["status"], "skipped")

            # Untracked directory containing only docs does NOT count as code changes
            (repo / "notes").mkdir()
            (repo / "notes" / "draft.md").write_text("# Draft\n", encoding="utf-8")
            self.assertFalse(VERIFY_MOD.has_non_doc_changes(repo))
            (repo / "notes" / "draft.md").unlink()
            (repo / "notes").rmdir()

            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "src/app.py")
            run_git(repo, "commit", "-m", "feat: add app")
            rc, data = self._run_verify_cli(repo, "--require-steps-if-code")
            self.assertEqual(rc, 1, data)
            self.assertEqual(data["status"], "failed")

            # 6. Invalid JSON -> exit 1
            cfg_path.write_text("{bad json", encoding="utf-8")
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 1)
            self.assertEqual(data["status"], "error")

    def test_stop_hook_revalidates_via_execution_num_and_session_start(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "proj", branch="feat/v")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            (repo / ".githooks").mkdir()
            (repo / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(repo, "add", "app.py", ".githooks/pre-commit")
            run_git(repo, "commit", "-m", "feat: init")

            # SessionStart warns when hooks are inactive and verify.json is missing/empty
            rc, sdata, _ = invoke_script(
                VERIFY_SCRIPT,
                {"hookEventName": "SessionStart", "workspacePaths": [str(repo)]},
                extra_args=["--session-start"],
            )
            self.assertEqual(rc, 0)
            msg = sdata["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("core.hooksPath", msg)
            self.assertIn("verify.json", msg)

            py = f'"{sys.executable}"'
            cfg_path = repo / ".agents" / "verify.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(
                json.dumps(
                    {
                        "steps": [{"name": "test", "command": f'{py} -c "import sys; print(\'boom\'); sys.exit(1)"'}],
                        "maxContinuations": 2,
                    }
                ),
                encoding="utf-8",
            )
            run_git(repo, "add", ".agents/verify.json")
            run_git(repo, "commit", "-m", "chore: verify config")
            run_git(repo, "config", "core.hooksPath", ".githooks")

            # SessionStart returns empty {} once hooks and verify.json are configured
            rc, sdata, _ = invoke_script(
                VERIFY_SCRIPT,
                {"hookEventName": "SessionStart", "workspacePaths": [str(repo)]},
                extra_args=["--session-start"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(sdata, {})

            base_payload = {
                "hookEventName": "Stop",
                "executionNum": 0,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": False,
                "cwd": str(repo),
            }

            # Clean working tree -> stop (does not run tests on Q&A turns)
            rc, data, _ = invoke_script(VERIFY_SCRIPT, base_payload, extra_args=["--stop-hook"])
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

            # Doc-only change -> stop
            (repo / "README.md").write_text("# Docs\n", encoding="utf-8")
            rc, data, _ = invoke_script(VERIFY_SCRIPT, base_payload, extra_args=["--stop-hook"])
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

            # Code change with failing verification (executionNum=0) -> continue (attempt 1/2)
            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
            rc, data, _ = invoke_script(VERIFY_SCRIPT, base_payload, extra_args=["--stop-hook"])
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "continue")
            self.assertIn("attempt 1/2", data["reason"])
            self.assertIn("boom", data["reason"])

            # executionNum=1 with continuationActive=True RE-RUNS verify and continues if still failing (attempt 2/2)
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT,
                {**base_payload, "executionNum": 1, "continuationActive": True},
                extra_args=["--stop-hook"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "continue")
            self.assertIn("attempt 2/2", data["reason"])

            # executionNum=2 hits maxContinuations -> stops cleanly to prevent infinite loop
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT,
                {**base_payload, "executionNum": 2, "continuationActive": True},
                extra_args=["--stop-hook"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

            # Fallback guard when executionNum is absent and continuationActive=True -> stop
            legacy_payload = {k: v for k, v in base_payload.items() if k != "executionNum"}
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT,
                {**legacy_payload, "continuationActive": True},
                extra_args=["--stop-hook"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

            # Guard: USER_CANCELED / ERROR / fullyIdle=False -> stop
            for overrides in ({"terminationReason": "USER_CANCELED"}, {"terminationReason": "ERROR"}, {"fullyIdle": False}):
                rc, data, _ = invoke_script(VERIFY_SCRIPT, {**base_payload, **overrides}, extra_args=["--stop-hook"])
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "stop", f"Should stop for {overrides}")

            # Passing verification on executionNum=1 -> stops immediately once fixed
            cfg_path.write_text(json.dumps({"steps": [{"name": "test", "command": f"{py} -c \"print('ok')\""}]}), encoding="utf-8")
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT,
                {**base_payload, "executionNum": 1, "continuationActive": True},
                extra_args=["--stop-hook"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

    def test_stop_hook_qa_protection_post_commit_and_no_duplicate_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "proj", branch="feat/v")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            py = f'"{sys.executable}"'
            counter_file = Path(td) / "runs.txt"
            cfg_path = repo / ".agents" / "verify.json"
            cfg_path.parent.mkdir(parents=True)

            # Start with failing step to prove Q&A turns do NOT hijack dirty WIP
            fail_cmd = f'{py} -c "import sys; print(\'fail\'); sys.exit(1)"'
            cfg_path.write_text(json.dumps({"steps": [{"name": "test", "command": fail_cmd}]}), encoding="utf-8")
            run_git(repo, "add", "app.py", ".agents/verify.json")
            run_git(repo, "commit", "-m", "feat: init")

            # Dirty WIP exists, but user asks a pure Q&A question (PostToolUse never fired)
            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
            qa_stop = {
                "hookEventName": "Stop",
                "conversationId": "conv-qa",
                "lastUserInput": "Explain this algorithm",
                "executionNum": 0,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": False,
                "cwd": str(repo),
            }
            rc, data, _ = invoke_script(VERIFY_SCRIPT, qa_stop, extra_args=["--stop-hook"])
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop", "Pure Q&A turn must not trigger Stop on dirty WIP")

            # Doc-only PostToolUse edit does not mark turn as code-edited
            rc, pdata, _ = invoke_script(
                VERIFY_SCRIPT,
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-qa",
                    "lastUserInput": "Update README",
                    "cwd": str(repo),
                    "toolCall": {"id": "t1", "name": "edit_file", "args": {"Path": str(repo / "README.md")}},
                },
                extra_args=["--mark-edited"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(pdata, {})
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT, {**qa_stop, "lastUserInput": "Update README"}, extra_args=["--stop-hook"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")

            # Post-commit bypass: agent edits app.py, commits WITHOUT running verify.py -> Stop catches it
            turn_prompt = "Implement feature and commit"
            rc, pdata, _ = invoke_script(
                VERIFY_SCRIPT,
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-qa",
                    "lastUserInput": turn_prompt,
                    "cwd": str(repo),
                    "toolCall": {"id": "t2", "name": "edit_file", "args": {"Path": str(repo / "app.py")}},
                },
                extra_args=["--mark-edited"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(pdata, {})
            run_git(repo, "add", "app.py")
            run_git(repo, "commit", "-m", "feat: unverified commit")
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT, {**qa_stop, "lastUserInput": turn_prompt}, extra_args=["--stop-hook"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "continue", "Stop must catch unverified post-commit code")

            # Fingerprint cache prevents duplicate verification BOTH before and after `git commit`
            count_cmd = (
                f'{py} -c "from pathlib import Path; p = Path(r\'{counter_file}\'); '
                f'n = int(p.read_text()) if p.exists() else 0; p.write_text(str(n + 1))"'
            )
            cfg_path.write_text(json.dumps({"steps": [{"name": "test", "command": count_cmd}]}), encoding="utf-8")
            (repo / "app.py").write_text("x = 3\n", encoding="utf-8")

            # Agent runs verify.py via CLI (run #1)
            rc, data = self._run_verify_cli(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "1")

            # Stop on the exact verified dirty state -> skips duplicate run (still 1)
            invoke_script(
                VERIFY_SCRIPT,
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-qa",
                    "lastUserInput": "Fix and verify",
                    "cwd": str(repo),
                    "toolCall": {"id": "t3", "name": "edit_file", "args": {"Path": str(repo / "app.py")}},
                },
                extra_args=["--mark-edited"],
            )
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT, {**qa_stop, "lastUserInput": "Fix and verify"}, extra_args=["--stop-hook"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "1")

            # Agent commits the exact verified state -> fingerprint is commit-invariant (still 1!)
            run_git(repo, "add", "app.py", ".agents/verify.json")
            run_git(repo, "commit", "-m", "feat: verified commit")
            invoke_script(
                VERIFY_SCRIPT,
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-qa",
                    "lastUserInput": "Commit verified",
                    "cwd": str(repo),
                    "toolCall": {"id": "t4", "name": "edit_file", "args": {"Path": str(repo / "app.py")}},
                },
                extra_args=["--mark-edited"],
            )
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT, {**qa_stop, "lastUserInput": "Commit verified"}, extra_args=["--stop-hook"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "1")

            # Subsequent code edit invalidates cache -> Stop runs verification (becomes 2)
            (repo / "app.py").write_text("x = 4\n", encoding="utf-8")
            invoke_script(
                VERIFY_SCRIPT,
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": "conv-qa",
                    "lastUserInput": "Another edit",
                    "cwd": str(repo),
                    "toolCall": {"id": "t5", "name": "edit_file", "args": {"Path": str(repo / "app.py")}},
                },
                extra_args=["--mark-edited"],
            )
            rc, data, _ = invoke_script(
                VERIFY_SCRIPT, {**qa_stop, "lastUserInput": "Another edit"}, extra_args=["--stop-hook"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "stop")
            self.assertEqual(counter_file.read_text(encoding="utf-8"), "2")


class GitHooksTests(unittest.TestCase):
    def test_hooks_lf_line_endings_and_executable(self) -> None:
        for hook in (PRE_COMMIT_HOOK, PRE_PUSH_HOOK):
            raw = hook.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{hook.name} must use LF line endings")
            if os.name != "nt":
                self.assertTrue(bool(hook.stat().st_mode & stat.S_IXUSR), f"{hook.name} must be executable")

    def test_pre_commit_blocks_main_env_non_ascii_and_gitleaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "repo", branch="main")
            run_git(repo, "config", "core.hooksPath", str(REPO_ROOT / ".githooks"))
            run_git(repo, "config", "core.quotePath", "true")

            # Direct commit on main blocked
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "app.py")
            res = run_git(repo, "commit", "-m", "bad on main")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("protected branch", res.stderr)

            # Clean feature commit succeeds
            run_git(repo, "checkout", "-b", "feat/init")
            res = run_git(repo, "commit", "-m", "feat: initial file")
            self.assertEqual(res.returncode, 0, res.stderr)

            # .env under accented directory blocked even with core.quotePath=true
            (repo / "relatório").mkdir()
            (repo / "relatório" / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", "relatório/.env")
            res = run_git(repo, "commit", "-m", "bad env")
            self.assertNotEqual(res.returncode, 0, res.stdout)
            self.assertIn("environment secret", res.stderr)
            run_git(repo, "reset", "HEAD", "relatório/.env")

            # .env.example allowed
            (repo / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
            run_git(repo, "add", ".env.example")
            res = run_git(repo, "commit", "-m", "chore: env example")
            self.assertEqual(res.returncode, 0, res.stderr)

            # Stub gitleaks verifies v8.19+ `git --pre-commit --staged` args and blocks/allows commit
            bin_dir = td_path / "stub_bin"
            bin_dir.mkdir()
            gl_sh = bin_dir / "gitleaks"
            gl_sh.write_text(
                "#!/bin/sh\n"
                'if [ "$1" != "git" ] || [ "$2" != "--pre-commit" ] || [ "$3" != "--staged" ]; then\n'
                '  echo "unexpected args: $*" >&2\n'
                "  exit 2\n"
                "fi\n"
                "echo 'fake leak found' >&2\n"
                "exit 1\n",
                encoding="utf-8",
            )
            gl_sh.chmod(0o755)
            env_fail = dict(os.environ)
            env_fail["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"

            (repo / "note.txt").write_text("hello\n", encoding="utf-8")
            run_git(repo, "add", "note.txt")
            res_leak = run_git(repo, "commit", "-m", "feat: with leak", env=env_fail)
            self.assertNotEqual(res_leak.returncode, 0)
            self.assertIn("fake leak found", res_leak.stderr)
            self.assertIn("gitleaks detected", res_leak.stderr)

            gl_sh.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "git" ] && [ "$2" = "--pre-commit" ] && [ "$3" = "--staged" ]; then exit 0; fi\n'
                "exit 2\n",
                encoding="utf-8",
            )
            res_ok = run_git(repo, "commit", "-m", "feat: clean", env=env_fail)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            # REQUIRE_GITLEAKS=1 blocks when gitleaks is missing from PATH
            gl_sh.unlink()
            env_req = dict(os.environ)
            env_req["REQUIRE_GITLEAKS"] = "1"
            if not any((Path(p) / ("gitleaks.exe" if os.name == "nt" else "gitleaks")).exists() for p in env_req.get("PATH", "").split(os.pathsep) if p):
                (repo / "note2.txt").write_text("hello2\n", encoding="utf-8")
                run_git(repo, "add", "note2.txt")
                res_req = run_git(repo, "commit", "-m", "feat: require gitleaks", env=env_req)
                self.assertNotEqual(res_req.returncode, 0)
                self.assertIn("REQUIRE_GITLEAKS=1", res_req.stderr)

    def test_pre_push_blocks_main_and_allows_feature_branch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            remote = td_path / "remote.git"
            remote.mkdir()
            self.assertEqual(run_git(remote, "init", "--bare").returncode, 0)

            repo = init_temp_repo(td_path / "local", branch="main")
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            run_git(repo, "add", "README.md")
            self.assertEqual(run_git(repo, "commit", "-m", "chore: seed").returncode, 0)
            run_git(repo, "remote", "add", "origin", str(remote))
            run_git(repo, "config", "core.hooksPath", str(REPO_ROOT / ".githooks"))

            res_main = run_git(repo, "push", "origin", "main")
            self.assertNotEqual(res_main.returncode, 0)
            self.assertIn("protected branch", res_main.stderr)

            run_git(repo, "checkout", "-b", "feat/work")
            res_feat = run_git(repo, "push", "origin", "feat/work")
            self.assertEqual(res_feat.returncode, 0, res_feat.stderr)


class PreflightTests(unittest.TestCase):
    def run_preflight(self, repo: Path) -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(PREFLIGHT_SCRIPT), "--cwd", str(repo), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_clean_repo_and_monorepo_subdir_gitignore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mono = init_temp_repo(Path(td) / "mono", branch="feat/sub")
            sub = mono / "packages" / "app"
            sub.mkdir(parents=True)
            (sub / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (sub / "app.py").write_text('api_key = "your_api_key_here"\n', encoding="utf-8")
            run_git(mono, "add", ".")
            run_git(mono, "commit", "-m", "feat: subapp")

            rc, data = self.run_preflight(sub)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["errors"], [])

    def test_errors_for_env_junk_secrets_and_global_excludes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = init_temp_repo(td_path / "repo", branch="feat/s")
            global_ig = td_path / "global_ignore"
            global_ig.write_text(".env\n.env.*\n", encoding="utf-8")
            run_git(repo, "config", "core.excludesFile", str(global_ig))

            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (repo / ".env").write_text("A=1\n", encoding="utf-8")
            (repo / "README.md").write_text(f"Leaked: ghp_{'A' * 36}\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "config.py").write_text('password = "secret12345"\n', encoding="utf-8")
            (repo / "tests").mkdir()
            (repo / "tests" / "test_auth.py").write_text('password = "secret12345"\n', encoding="utf-8")
            (repo / "tests" / "test_tok.py").write_text(f'TOK = "ghp_{"B" * 36}"\n', encoding="utf-8")
            (repo / ".agents" / "scripts" / "__pycache__").mkdir(parents=True)
            (repo / ".agents" / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"\x00\x01")
            run_git(repo, "add", "-f", ".gitignore", ".env", "README.md", "src/config.py", "tests/test_auth.py", "tests/test_tok.py", ".agents/scripts/__pycache__/x.pyc")
            run_git(repo, "commit", "-m", "feat: bad")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 1)
            codes = {(e["code"], e.get("path", "").split(":")[0]) for e in data["errors"]}
            self.assertIn(("tracked-env", ".env"), codes)
            self.assertIn(("env-not-ignored", ".gitignore"), codes)
            self.assertIn(("tracked-junk", ".agents/scripts/__pycache__/x.pyc"), codes)
            self.assertIn(("secret-github-token", "README.md"), codes)
            self.assertIn(("secret-hardcoded-credential", "src/config.py"), codes)
            self.assertIn(("secret-github-token", "tests/test_tok.py"), codes)
            self.assertNotIn(("secret-hardcoded-credential", "tests/test_auth.py"), codes)

    def test_skips_unignored_vendor_dirs_and_warns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/v")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            for rel in (".venv/lib/site.py", "node_modules/pkg/index.js"):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(f"ghp_{'C' * 36}\n", encoding="utf-8")
            run_git(repo, "add", ".gitignore", "app.py")
            run_git(repo, "commit", "-m", "feat: app")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertIn("vendor-dir-not-ignored", {w["code"] for w in data["warnings"]})
            self.assertLessEqual(data["info"]["scannedFiles"], 2)

    def test_gitleaks_excerpt_timeout_and_hooks_path_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/g")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".githooks").mkdir()
            (repo / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-m", "chore: setup")

            # Inactive githooks + missing gitleaks + template files (.githooks) warnings
            with mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value=None):
                res_missing = PREFLIGHT_MOD.scan_repo(repo)
                warn_codes = {w["code"] for w in res_missing["warnings"]}
                self.assertIn("githooks-inactive", warn_codes)
                self.assertIn("gitleaks-not-installed", warn_codes)
                tpl_warn = [w for w in res_missing["warnings"] if w["code"] == "template-files-present"]
                self.assertEqual(len(tpl_warn), 1)
                self.assertIn(".githooks", tpl_warn[0]["message"])

            # Normalized paths clear warning
            for valid_path in (".githooks", "./.githooks", str((repo / ".githooks").resolve())):
                run_git(repo, "config", "core.hooksPath", valid_path)
                rc, data = self.run_preflight(repo)
                self.assertEqual(rc, 0)
                self.assertNotIn("githooks-inactive", {w["code"] for w in data["warnings"]})

            # Mocked gitleaks verifies v8.19+ `gitleaks git <repo>` command, finding excerpt + timeout
            real_run = subprocess.run
            seen_gl_cmds: list[list[str]] = []

            def fake_gl_run(cmd: list[str], *a: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
                if cmd[0] == "/fake/gitleaks":
                    seen_gl_cmds.append(cmd)
                    return subprocess.CompletedProcess(cmd, 1, "Finding: secret\nFile: a.py\n", "")
                return real_run(cmd, *a, **kw)

            with mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value="/fake/gitleaks"):
                with mock.patch.object(PREFLIGHT_MOD.subprocess, "run", side_effect=fake_gl_run):
                    res = PREFLIGHT_MOD.scan_repo(repo)
                    gl_err = [e for e in res["errors"] if e["code"] == "gitleaks"]
                    self.assertEqual(len(gl_err), 1)
                    self.assertIn("File: a.py", gl_err[0]["message"])
                    self.assertEqual(seen_gl_cmds[0][:3], ["/fake/gitleaks", "git", str(repo)])

                with mock.patch.object(
                    PREFLIGHT_MOD.subprocess,
                    "run",
                    side_effect=lambda cmd, *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 60))
                    if cmd[0] == "/fake/gitleaks"
                    else real_run(cmd, *a, **kw),
                ):
                    res_to = PREFLIGHT_MOD.scan_repo(repo)
                    self.assertEqual(res_to["info"]["gitleaks"], "timeout")
                    self.assertIn("gitleaks-timeout", {e["code"] for e in res_to["errors"]})

    def test_self_repo_preflight_and_verify_pass(self) -> None:
        rc, data = self.run_preflight(REPO_ROOT)
        self.assertEqual(rc, 0, data["errors"])
        proc = subprocess.run(
            [sys.executable, str(VERIFY_SCRIPT), "--cwd", str(REPO_ROOT), "--require-steps-if-code", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if not VERIFY_MOD.has_application_code(REPO_ROOT):
            self.assertEqual(json.loads(proc.stdout)["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
