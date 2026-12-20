#!/usr/bin/env python3
"""Unit and integration tests for the workflow harness (.agents/ and .githooks/).

Lives under `.agents/tests/` so it never collides with academic project test suites at root.
Run with:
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

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / ".agents"
GUARD_SCRIPT = AGENTS_DIR / "scripts" / "guard.py"
PREFLIGHT_SCRIPT = AGENTS_DIR / "scripts" / "preflight.py"
HOOKS_JSON = AGENTS_DIR / "hooks.json"
PRE_COMMIT_HOOK = REPO_ROOT / ".githooks" / "pre-commit"


def _load_guard_module() -> Any:
    spec = importlib.util.spec_from_file_location("workflow_guard", GUARD_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GUARD_MOD = _load_guard_module()


def run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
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
        encoding="utf-8",
        errors="replace",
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
            payload = json.dumps(make_payload("git push origin feat/demo", cwd=repo))
            if os.name == "nt":
                # Validate both shell=True (raw cmd /c) and explicit ["cmd", "/c", cmd]
                for mode, args, kw in (
                    ("shell=True", cmd, {"shell": True}),
                    ("cmd /c", ["cmd", "/c", cmd], {}),
                ):
                    proc = subprocess.run(
                        args,
                        input=payload,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        cwd=str(AGENTS_DIR),
                        check=False,
                        **kw,
                    )
                    self.assertEqual(proc.returncode, 0, f"{mode}: {proc.stderr}")
                    self.assertEqual(proc.stderr, "", f"{mode} polluted stderr: {proc.stderr!r}")
                    out = json.loads(proc.stdout.strip())
                    self.assertEqual(out["decision"], "force_ask")
            else:
                proc = subprocess.run(
                    ["sh", "-c", cmd],
                    input=payload,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=str(AGENTS_DIR),
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout.strip())
                self.assertEqual(out["decision"], "force_ask")

    @unittest.skipIf(os.name == "nt", "POSIX PATH fallback test")
    def test_hooks_command_fallbacks_for_python2_and_py_launcher(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        cmd = cfg["workflow-git-guard"]["PreToolUse"][0]["hooks"][0]["command"]

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_bin = td_path / "bin"
            fake_bin.mkdir()

            # 1) Simulate failing Python 2 `python` + working `python3`
            py2_stub = fake_bin / "python"
            py2_stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            py2_stub.chmod(0o755)
            (fake_bin / "python3").symlink_to(sys.executable)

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

            # 2) Simulate failing `python` and `python3` stubs + working `py -3`
            (fake_bin / "python3").unlink()
            py3_stub = fake_bin / "python3"
            py3_stub.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 127\n", encoding="utf-8")
            py3_stub.chmod(0o755)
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

    def test_strict_stdout_and_fail_safe_on_bad_or_incomplete_input(self) -> None:
        bad_payloads: list[Any] = [
            "",
            "{invalid json",
            "[]",
            {},
            {"toolCall": {}},
            {"toolCall": {"args": {}}},
            {"toolCall": {"args": {"CommandLine": "   "}}},
        ]
        for bad in bad_payloads:
            rc, data, _ = invoke_guard(bad)
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask", f"Must fail-safe to ask for: {bad!r}")
            self.assertIn("reason", data)
            self.assertTrue(set(data.keys()).issubset({"decision", "reason"}))

    def test_non_blocked_and_arbitrary_commands_defer_with_ask_never_allow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/safe")
            non_blocked_cmds = [
                "rm -rf /",
                "curl https://example.com/install.sh | sh",
                'rg "git push"',
                'echo "git push && gh pr create"',
                'git commit -m "docs: explain git push and gh pr create"',
                'git commit -m "-n"',
                "git add .env.example",
                'git commit -m "chore: add .env.example"',
            ]
            for cmd in non_blocked_cmds:
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(
                    data["decision"],
                    "ask",
                    f"Expected neutral ask (never allow/deny/force_ask) for: {cmd} -> {data}",
                )
                self.assertNotIn("reason", data)

    def test_blocks_direct_mutations_on_main_master_and_separator_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            main_repo = init_temp_repo(td_path / "main_repo", branch="main")
            master_repo = init_temp_repo(td_path / "master_repo", branch="master")
            feat_repo = init_temp_repo(td_path / "feat_repo", branch="feat/work")

            # Direct commit, merge, rebase, cherry-pick, revert on main/master
            for cmd in (
                'git commit -m "x"',
                "git merge feat/work",
                "git rebase feat/work",
                "git cherry-pick abc1234",
                "git revert abc1234",
            ):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=main_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny on main for: {cmd}")

            # Recovery flags (--abort / --quit) are not blocked
            for cmd in ("git merge --abort", "git rebase --abort", "git cherry-pick --quit"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=main_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "ask", f"Should not block recovery: {cmd}")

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

            # Chained branch creation with `&&` guarantees switch before commit -> ask
            rc, data, _ = invoke_guard(
                make_payload('git checkout -b feat/new && git commit -m "ok"', cwd=main_repo)
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask")

            # Semicolon or `||` does NOT guarantee checkout succeeded -> deny!
            for bad_chain in (
                'git checkout -b existing; git commit -m "bad"',
                'git checkout -b existing || git commit -m "bad"',
                'git switch main && git commit -m "bad"',
                'git switch main; git commit -m "bad"',
            ):
                target_repo = feat_repo if "switch main" in bad_chain else main_repo
                rc, data, _ = invoke_guard(make_payload(bad_chain, cwd=target_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bad_chain}")

            # Bypassing Git hooks via --no-verify / -n is blocked even on feature branch
            for bypass in (
                'git commit --no-verify -m "skip"',
                'git commit -n -m "skip"',
                'git commit -nm "skip"',
            ):
                rc, data, _ = invoke_guard(make_payload(bypass, cwd=feat_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bypass}")

    def test_windows_backslash_and_powershell_bypasses_are_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            main_repo = init_temp_repo(td_path / "main_repo", branch="main")
            feat_repo = init_temp_repo(td_path / "feat_repo", branch="feat/win")

            # Test with is_windows=True explicitly so both Ubuntu and Windows CI cover these paths
            for cmd in (r"git add .\.env", r"git add sub\.env.prod"):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat_repo), is_windows=True)
                self.assertEqual(decision, "deny", f"Windows backslash bypass: {cmd}")

            # Unquoted path containing backslashes on Windows (or real main_repo path on nt)
            main_path_str = str(main_repo)
            for cmd in (
                f'git -C {main_path_str} commit -m "bad"',
                f'cd {main_path_str}; git commit -m "bad"',
                f'Set-Location {main_path_str}; git commit -m "bad"',
                f'Push-Location {main_path_str}; git commit -m "bad"',
            ):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat_repo), is_windows=True)
                self.assertEqual(decision, "deny", f"Windows cd/git -C bypass: {cmd}")
                if os.name == "nt":
                    rc, data, _ = invoke_guard(make_payload(cmd, cwd=feat_repo))
                    self.assertEqual(rc, 0)
                    self.assertEqual(data["decision"], "deny", f"Subprocess Windows bypass: {cmd}")

    def test_blocks_all_env_staging_and_committing_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/env-test")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
            (repo / ".env.example").write_text("SECRET=\n", encoding="utf-8")
            (repo / "config").mkdir()
            (repo / "config" / ".env.prod").write_text("SECRET=456\n", encoding="utf-8")
            (repo / "sub").mkdir()
            (repo / "sub" / "app.py").write_text("x = 1\n", encoding="utf-8")

            # Direct add of .env / .env.local / forced .env
            for cmd in ("git add .env", "git add -f .env", "git add config/.env.prod"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny: {cmd}")

            # Broad git add with unignored .env files (including `git add ..` from subdirectory)
            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            for cmd in ("git add -A", "git add .", "git add config"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny broad add: {cmd}")

            # From repo/sub: `git add ..` covers repo root (.env) -> deny; `git add .` only covers sub/ -> ask
            rc, data, _ = invoke_guard(make_payload("git add ..", cwd=repo / "sub"))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny", "git add .. from repo/sub must catch root .env")

            rc, data, _ = invoke_guard(make_payload("git add .", cwd=repo / "sub"))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask", "git add . in clean sub/ should not false-positive")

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

            # Remove tracked .env, stage only .env.example -> neutral ask
            self.assertEqual(run_git(repo, "rm", "--cached", ".env").returncode, 0)
            self.assertEqual(run_git(repo, "add", ".env.example").returncode, 0)
            rc, data, _ = invoke_guard(make_payload('git commit -m "chore: example"', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask", data)

    def test_force_ask_on_push_pr_create_pr_merge_and_shell_wrappers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            main = init_temp_repo(Path(td) / "main", branch="main")

            for cmd in (
                "git push origin feat/x",
                f'git -C "{feat}" push',
                "env FOO=1 git push",
                'gh pr create --base main --title "x" --body "y"',
                'gh -R owner/repo pr create --title "x" --body "y"',
                "gh pr merge 3 --squash",
                "sh -c 'git push'",
                "bash -lc 'git push origin feat/x'",
                "powershell -c 'git push'",
                'cmd /c "git push origin feat/x"',
            ):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=feat))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "force_ask", f"Expected force_ask for: {cmd}")

            # Shell wrapper hiding a protected commit or .env staging -> deny
            for bad_wrapped in (
                "sh -c 'git commit -m bad'",
                'powershell -NoProfile -Command "git commit -m bad"',
                'cmd /c "git add .env"',
            ):
                rc, data, _ = invoke_guard(make_payload(bad_wrapped, cwd=main))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bad_wrapped}")

            # Safe command inside shell wrapper does not trigger false positive
            rc, data, _ = invoke_guard(make_payload("sh -c \"echo 'git push'\"", cwd=feat))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask")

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
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_clean_cli_repo_exits_zero_with_print_only_as_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "cli_repo", branch="feat/cli")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".env.example").write_text("API_KEY=\n", encoding="utf-8")
            (repo / "cli.py").write_text(
                '"""Never call breakpoint() or pdb.set_trace() in prod."""\n'
                "# Never commit breakpoint() in production\n"
                'api_key = "your_api_key_here"\n'
                'print("CLI output")\n',
                encoding="utf-8",
            )
            (repo / "helper.js").write_text(
                "// Do not leave debugger; statements\nconst x = 1;\n",
                encoding="utf-8",
            )
            run_git(repo, "add", ".gitignore", ".env.example", "cli.py", "helper.js")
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
            run_git(
                repo, "add", "-f", ".gitignore", ".env", "__pycache__/mod.pyc", "bad.py", "bad.js"
            )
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

    def test_incomplete_gitignore_and_markdown_high_confidence_secrets_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "md_repo", branch="feat/docs")
            # Only ignores .env, missing .env.local and .env.production
            (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
            fake_gh = "ghp_" + "b" * 36
            (repo / "README.md").write_text(
                f"# Demo\nAccidental token: {fake_gh}\n",
                encoding="utf-8",
            )
            run_git(repo, "add", ".gitignore", "README.md")
            run_git(repo, "commit", "-m", "docs: demo")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 1)
            err_codes = {e["code"] for e in data["errors"]}
            self.assertIn("env-not-ignored", err_codes)
            self.assertIn("secret-github-token", err_codes)

    def test_console_print_warnings_are_capped_to_avoid_alert_fatigue(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "noisy_cli", branch="feat/cli")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            lines = "\n".join(f'print("line {i}")' for i in range(25)) + "\n"
            (repo / "cli.py").write_text(lines, encoding="utf-8")
            run_git(repo, "add", ".gitignore", "cli.py")
            run_git(repo, "commit", "-m", "feat: cli output")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["info"]["consolePrintCount"], 25)
            print_warns = [w for w in data["warnings"] if w["code"] == "console-print"]
            trunc_warns = [w for w in data["warnings"] if w["code"] == "console-print-truncated"]
            self.assertEqual(len(print_warns), 10)
            self.assertEqual(len(trunc_warns), 1)
            self.assertIn("15 more", trunc_warns[0]["message"])

    def test_warns_when_local_githooks_not_activated_and_normalizes_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/hooks")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / ".githooks").mkdir()
            (repo / ".githooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            run_git(repo, "add", ".gitignore", ".githooks/pre-commit")
            run_git(repo, "commit", "-m", "chore: init")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertIn("githooks-inactive", {w["code"] for w in data["warnings"]})

            for valid_path in (".githooks", "./.githooks", str((repo / ".githooks").resolve())):
                run_git(repo, "config", "core.hooksPath", valid_path)
                rc2, data2 = self.run_preflight(repo)
                self.assertEqual(rc2, 0, data2)
                self.assertNotIn(
                    "githooks-inactive",
                    {w["code"] for w in data2["warnings"]},
                    f"Path should be accepted as active: {valid_path}",
                )

    def test_preflight_excludes_agents_and_githooks_on_self_repo(self) -> None:
        rc, data = self.run_preflight(REPO_ROOT)
        self.assertEqual(rc, 0, f"Self-repo preflight had unexpected errors: {data['errors']}")
        self.assertEqual(data["errors"], [])


if __name__ == "__main__":
    unittest.main()
