#!/usr/bin/env python3
"""Unit and integration tests for the workflow harness (.agents/ and .githooks/).

Lives under `.agents/tests/` so it never collides with academic project test suites at root.
Run with:
    python3 -m unittest discover -s .agents/tests -v
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / ".agents"
GUARD_SCRIPT = AGENTS_DIR / "scripts" / "guard.py"
PREFLIGHT_SCRIPT = AGENTS_DIR / "scripts" / "preflight.py"
HOOKS_JSON = AGENTS_DIR / "hooks.json"
PRE_COMMIT_HOOK = REPO_ROOT / ".githooks" / "pre-commit"


def run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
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


def invoke_guard(payload: Any, cwd: Path | None = None) -> tuple[int, dict[str, Any], str]:
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)],
        input=raw_in,
        capture_output=True,
        text=True,
        cwd=str(cwd or AGENTS_DIR),
        check=False,
    )
    out = proc.stdout.strip()
    data = json.loads(out)
    return proc.returncode, data, proc.stderr


def make_payload(
    command: str,
    cwd: Path | None = None,
    arg_cwd: Path | None = None,
    workspace_paths: list[str] | None = None,
) -> dict[str, Any]:
    args: dict[str, Any] = {"CommandLine": command}
    if arg_cwd is not None:
        args["Cwd"] = str(arg_cwd)
    payload: dict[str, Any] = {
        "hookEventName": "PreToolUse",
        "toolCall": {"id": "toolu_test", "name": "run_command", "args": args},
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    if workspace_paths is not None:
        payload["workspacePaths"] = workspace_paths
    return payload


class GuardHookTests(unittest.TestCase):
    def test_hooks_json_valid_and_command_executes_from_agents_dir(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        self.assertIn("workflow-git-guard", cfg)
        groups = cfg["workflow-git-guard"]["PreToolUse"]
        self.assertEqual(groups[0]["matcher"], "run_command")
        cmd = groups[0]["hooks"][0]["command"]

        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/demo")
            payload = make_payload("git push origin feat/demo", cwd=repo)
            proc = subprocess.run(
                ["sh", "-c", cmd],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                cwd=str(AGENTS_DIR),
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertEqual(out["decision"], "force_ask")

    @unittest.skipIf(os.name == "nt", "POSIX PATH fallback test")
    def test_hooks_command_fallbacks_for_stub_python3_and_python2(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        cmd = cfg["workflow-git-guard"]["PreToolUse"][0]["hooks"][0]["command"]

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_bin = td_path / "bin"
            fake_bin.mkdir()
            # 1) Simulate failing python3 stub + working python (Python 3)
            stub = fake_bin / "python3"
            stub.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 127\n", encoding="utf-8")
            stub.chmod(0o755)
            (fake_bin / "python").symlink_to(sys.executable)

            repo = init_temp_repo(td_path / "repo", branch="main")
            payload = make_payload('git commit -m "blocked"', cwd=repo)
            env = dict(os.environ)
            env["PATH"] = f"{fake_bin}:/usr/bin:/bin"

            proc = subprocess.run(
                ["sh", "-c", cmd],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                cwd=str(AGENTS_DIR),
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertEqual(out["decision"], "deny")

            # 2) Simulate Python 2 `python` + Windows launcher `py -3`
            (fake_bin / "python").unlink()
            py2_stub = fake_bin / "python"
            py2_stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            py2_stub.chmod(0o755)
            py_launcher = fake_bin / "py"
            py_launcher.write_text(
                f'#!/bin/sh\n[ "$1" = "-3" ] && shift\nexec "{sys.executable}" "$@"\n',
                encoding="utf-8",
            )
            py_launcher.chmod(0o755)

            proc2 = subprocess.run(
                ["sh", "-c", cmd],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                cwd=str(AGENTS_DIR),
                env=env,
                check=False,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            out2 = json.loads(proc2.stdout.strip())
            self.assertEqual(out2["decision"], "deny")

    def test_strict_stdout_and_fail_safe_on_bad_input(self) -> None:
        for bad in ("", "{invalid json", "[]"):
            rc, data, _ = invoke_guard(bad)
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask")
            self.assertIn("reason", data)
            self.assertTrue(set(data.keys()).issubset({"decision", "reason"}))

    def test_false_positives_are_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/safe")
            safe_cmds = [
                'rg "git push"',
                'echo "git push && gh pr create"',
                'git commit -m "docs: explain git push and gh pr create"',
                "git add .env.example",
                'git commit -m "chore: add .env.example"',
            ]
            for cmd in safe_cmds:
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "allow", f"False positive for: {cmd} -> {data}")

    def test_blocks_direct_commit_on_main_master_and_git_c_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            main_repo = init_temp_repo(td_path / "main_repo", branch="main")
            master_repo = init_temp_repo(td_path / "master_repo", branch="master")
            feat_repo = init_temp_repo(td_path / "feat_repo", branch="feat/work")

            # Direct commit on main via cwd
            rc, data, _ = invoke_guard(make_payload('git commit -m "x"', cwd=main_repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # Direct commit on master via workspacePaths fallback (no cwd)
            rc, data, _ = invoke_guard(
                make_payload('git commit -m "x"', workspace_paths=[str(master_repo)])
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # git -C pointing to main_repo even when base cwd is feat_repo
            rc, data, _ = invoke_guard(
                make_payload(f'git -C "{main_repo}" commit -m "x"', cwd=feat_repo)
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # Chained branch creation before commit while starting on main is allowed
            rc, data, _ = invoke_guard(
                make_payload('git checkout -b feat/new && git commit -m "ok"', cwd=main_repo)
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "allow")

            # Chained switch back to main before commit is denied
            rc, data, _ = invoke_guard(
                make_payload('git switch main && git commit -m "bad"', cwd=feat_repo)
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

    def test_blocks_all_env_staging_and_committing_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/env-test")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
            (repo / ".env.example").write_text("SECRET=\n", encoding="utf-8")
            (repo / "config").mkdir()
            (repo / "config" / ".env.prod").write_text("SECRET=456\n", encoding="utf-8")

            # Direct add of .env / .env.local / forced .env
            for cmd in ("git add .env", "git add -f .env", "git add config/.env.prod"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny: {cmd}")

            # Broad git add -A with unignored .env files
            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            for cmd in ("git add -A", "git add .", "git add config"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny broad add: {cmd}")

            # Even if .env was staged earlier out-of-band, git commit MUST check diff --cached and deny
            self.assertEqual(run_git(repo, "add", "-f", ".env").returncode, 0)
            rc, data, _ = invoke_guard(make_payload('git commit -m "sneaky"', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # Also verify `git commit -am` catches modified tracked .env
            self.assertEqual(run_git(repo, "commit", "-m", "seed tracked env").returncode, 0)
            (repo / ".env").write_text("SECRET=999\n", encoding="utf-8")
            rc, data, _ = invoke_guard(make_payload('git commit -am "sneaky -am"', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # Remove tracked .env, stage only .env.example -> allowed
            self.assertEqual(run_git(repo, "rm", "--cached", ".env").returncode, 0)
            self.assertEqual(run_git(repo, "add", ".env.example").returncode, 0)
            rc, data, _ = invoke_guard(make_payload('git commit -m "chore: example"', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "allow", data)

    def test_force_ask_on_push_and_pr_create_and_deny_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            main = init_temp_repo(Path(td) / "main", branch="main")

            for cmd in (
                "git push origin feat/x",
                f'git -C "{feat}" push',
                "env FOO=1 git push",
                'gh pr create --base main --title "x" --body "y"',
                'gh -R owner/repo pr create --title "x" --body "y"',
            ):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=feat))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "force_ask", f"Expected force_ask for: {cmd}")

            # Deny on main commit takes precedence over force_ask on push
            rc, data, _ = invoke_guard(make_payload('git commit -m "bad" && git push', cwd=main))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")


class GitPreCommitHookTests(unittest.TestCase):
    def test_pre_commit_lf_line_endings_and_executable(self) -> None:
        raw = PRE_COMMIT_HOOK.read_bytes()
        self.assertNotIn(b"\r\n", raw, ".githooks/pre-commit must use LF line endings")
        if os.name != "nt":
            mode = PRE_COMMIT_HOOK.stat().st_mode
            self.assertTrue(bool(mode & stat.S_IXUSR), ".githooks/pre-commit must be executable")

    @unittest.skipIf(os.name == "nt", "POSIX sh pre-commit integration test")
    def test_pre_commit_blocks_main_and_env_and_allows_clean_feature_commit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="main")
            run_git(repo, "config", "core.hooksPath", str(REPO_ROOT / ".githooks"))

            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "app.py")
            res = run_git(repo, "commit", "-m", "should fail on main")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("protected branch", res.stderr)

            # Switch to feature branch -> commit succeeds
            run_git(repo, "checkout", "-b", "feat/init")
            res = run_git(repo, "commit", "-m", "feat: initial file")
            self.assertEqual(res.returncode, 0, res.stderr)

            # Staged .env blocked
            (repo / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", ".env")
            res = run_git(repo, "commit", "-m", "bad env")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("environment secret", res.stderr)
            run_git(repo, "reset", "HEAD", ".env")

            # Staged .env.example allowed
            (repo / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
            run_git(repo, "add", ".env.example")
            res = run_git(repo, "commit", "-m", "chore: add env example")
            self.assertEqual(res.returncode, 0, res.stderr)


class PreflightTests(unittest.TestCase):
    def run_preflight(self, repo: Path) -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, str(PREFLIGHT_SCRIPT), "--cwd", str(repo), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_clean_cli_repo_exits_zero_with_print_only_as_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "cli_repo", branch="feat/cli")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".env.example").write_text("API_KEY=\n", encoding="utf-8")
            (repo / "cli.py").write_text(
                'api_key = "your_api_key_here"\nprint("CLI output")\n', encoding="utf-8"
            )
            run_git(repo, "add", ".gitignore", ".env.example", "cli.py")
            run_git(repo, "commit", "-m", "feat: cli")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["errors"], [])
            warn_codes = {w["code"] for w in data["warnings"]}
            self.assertIn("console-print", warn_codes)

    def test_errors_fail_with_exit_one(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "dirty_repo", branch="feat/test")
            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (repo / ".env").write_text("A=1\n", encoding="utf-8")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "mod.pyc").write_bytes(b"\x00\x01")
            # Build synthetic secrets dynamically so this test file never holds literal secrets
            fake_aws = "AKIA" + "0" * 16
            fake_gh = "ghp_" + "a" * 36
            (repo / "bad.py").write_text(
                f'breakpoint()\nAWS = "{fake_aws}"\nGH = "{fake_gh}"\n',
                encoding="utf-8",
            )
            (repo / "bad.js").write_text("debugger;\nconsole.log('hi');\n", encoding="utf-8")
            run_git(repo, "add", "-f", ".gitignore", ".env", "__pycache__/mod.pyc", "bad.py", "bad.js")
            run_git(repo, "commit", "-m", "chore: fixtures")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 1)
            err_codes = {e["code"] for e in data["errors"]}
            self.assertIn("tracked-env", err_codes)
            self.assertIn("env-not-ignored", err_codes)
            self.assertIn("tracked-junk", err_codes)
            self.assertIn("python-breakpoint", err_codes)
            self.assertIn("js-debugger", err_codes)
            self.assertIn("secret-aws-access-key", err_codes)
            self.assertIn("secret-github-token", err_codes)

    def test_warns_when_local_githooks_not_activated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/hooks")
            (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
            (repo / ".githooks").mkdir()
            (repo / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(repo, "add", ".gitignore", ".githooks/pre-commit")
            run_git(repo, "commit", "-m", "chore: init")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0)
            self.assertIn("githooks-inactive", {w["code"] for w in data["warnings"]})

            run_git(repo, "config", "core.hooksPath", ".githooks")
            rc2, data2 = self.run_preflight(repo)
            self.assertEqual(rc2, 0)
            self.assertNotIn("githooks-inactive", {w["code"] for w in data2["warnings"]})

    def test_preflight_excludes_agents_and_githooks_on_self_repo(self) -> None:
        rc, data = self.run_preflight(REPO_ROOT)
        self.assertEqual(rc, 0, f"Self-repo preflight had unexpected errors: {data['errors']}")
        self.assertEqual(data["errors"], [])


if __name__ == "__main__":
    unittest.main()
