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
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / ".agents"
GUARD_SCRIPT = AGENTS_DIR / "scripts" / "guard.py"
PREFLIGHT_SCRIPT = AGENTS_DIR / "scripts" / "preflight.py"
HOOKS_JSON = AGENTS_DIR / "hooks.json"
PRE_COMMIT_HOOK = REPO_ROOT / ".githooks" / "pre-commit"
PRE_PUSH_HOOK = REPO_ROOT / ".githooks" / "pre-push"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GUARD_MOD = _load_module("workflow_guard", GUARD_SCRIPT)
PREFLIGHT_MOD = _load_module("workflow_preflight", PREFLIGHT_SCRIPT)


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
            self.assertEqual(json.loads(proc.stdout.strip())["decision"], "deny")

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
            self.assertEqual(json.loads(proc2.stdout.strip())["decision"], "deny")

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
                'git commit -m"fix: clean login init"',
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

    def test_blocks_mutations_checkout_bypasses_and_hook_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            main_repo = init_temp_repo(td_path / "main_repo", branch="main")
            master_repo = init_temp_repo(td_path / "master_repo", branch="master")
            feat_repo = init_temp_repo(td_path / "feat_repo", branch="feat/work")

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

            # Direct commit on master via workspacePaths fallback & git -C
            rc, data, _ = invoke_guard(
                make_payload('git commit -m "x"', workspace_paths=[str(master_repo)])
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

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

            # Checkout of files (`.` / `app.py`), `;`/`||` chains, and `--track origin/main` must deny
            for bad_chain, target_repo in (
                ('git checkout . && git commit -m "bad"', main_repo),
                ('git checkout app.py && git commit -m "bad"', main_repo),
                ('git checkout -b existing; git commit -m "bad"', main_repo),
                ('git checkout -b existing || git commit -m "bad"', main_repo),
                ('git switch main && git commit -m "bad"', feat_repo),
                ('git switch main; git commit -m "bad"', feat_repo),
                ('git checkout --track origin/main && git commit -m "bad"', feat_repo),
            ):
                rc, data, _ = invoke_guard(make_payload(bad_chain, cwd=target_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bad_chain}")

            # Bypassing Git hooks via --no-verify / -n / attached -m + --no-verify / -c core.hooksPath
            for bypass in (
                'git commit --no-verify -m "skip"',
                'git commit -n -m "skip"',
                'git commit -nm "skip"',
                'git commit -m"fix: format" --no-verify',
                'git -c core.hooksPath=/dev/null commit -m "skip"',
                'git -ccore.hooksPath=/dev/null commit -m "skip"',
                'git --config-env=core.hooksPath=EMPTY commit -m "skip"',
            ):
                rc, data, _ = invoke_guard(make_payload(bypass, cwd=feat_repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bypass}")

    def test_windows_backslash_and_powershell_bypasses_are_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            main_repo = init_temp_repo(td_path / "main_repo", branch="main")
            feat_repo = init_temp_repo(td_path / "feat_repo", branch="feat/win")

            for cmd in (r"git add .\.env", r"git add sub\.env.prod"):
                decision, _ = GUARD_MOD.evaluate_command(cmd, str(feat_repo), is_windows=True)
                self.assertEqual(decision, "deny", f"Windows backslash bypass: {cmd}")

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

            for cmd in ("git add .env", "git add -f .env", "git add config/.env.prod"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny: {cmd}")

            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            for cmd in ("git add -A", "git add .", "git add config"):
                rc, data, _ = invoke_guard(make_payload(cmd, cwd=repo))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Should deny broad add: {cmd}")

            # From repo/sub: `git add ..` covers repo root (.env) -> deny; `git add .` only covers sub/ -> ask
            rc, data, _ = invoke_guard(make_payload("git add ..", cwd=repo / "sub"))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            rc, data, _ = invoke_guard(make_payload("git add .", cwd=repo / "sub"))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask")

            # Attached -m ending in `t` must not skip following `.env` path argument
            rc, data, _ = invoke_guard(make_payload('git commit -m"fix: format" .env', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

            # Out-of-band staged .env and `git commit -am` on modified tracked .env
            self.assertEqual(run_git(repo, "add", "-f", ".env").returncode, 0)
            rc, data, _ = invoke_guard(make_payload('git commit -m "sneaky"', cwd=repo))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")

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

            for bad_wrapped in (
                "sh -c 'git commit -m bad'",
                'powershell -NoProfile -Command "git commit -m bad"',
                'cmd /c "git add .env"',
            ):
                rc, data, _ = invoke_guard(make_payload(bad_wrapped, cwd=main))
                self.assertEqual(rc, 0)
                self.assertEqual(data["decision"], "deny", f"Expected deny for: {bad_wrapped}")

            rc, data, _ = invoke_guard(make_payload("sh -c \"echo 'git push'\"", cwd=feat))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "ask")

            rc, data, _ = invoke_guard(make_payload('git commit -m "bad" && git push', cwd=main))
            self.assertEqual(rc, 0)
            self.assertEqual(data["decision"], "deny")


class GitHooksTests(unittest.TestCase):
    def test_hooks_lf_line_endings_and_executable(self) -> None:
        for hook in (PRE_COMMIT_HOOK, PRE_PUSH_HOOK):
            raw = hook.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{hook.name} must use LF line endings")
            if os.name != "nt":
                mode = hook.stat().st_mode
                self.assertTrue(bool(mode & stat.S_IXUSR), f"{hook.name} must be executable")

    def test_pre_commit_blocks_main_and_env_and_allows_clean_feature_commit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="main")
            run_git(repo, "config", "core.hooksPath", str(REPO_ROOT / ".githooks"))

            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            run_git(repo, "add", "app.py")
            res = run_git(repo, "commit", "-m", "should fail on main")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("protected branch", res.stderr)

            run_git(repo, "checkout", "-b", "feat/init")
            res = run_git(repo, "commit", "-m", "feat: initial file")
            self.assertEqual(res.returncode, 0, res.stderr)

            (repo / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", ".env")
            res = run_git(repo, "commit", "-m", "bad env")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("environment secret", res.stderr)
            run_git(repo, "reset", "HEAD", ".env")

            (repo / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
            run_git(repo, "add", ".env.example")
            res = run_git(repo, "commit", "-m", "chore: add env example")
            self.assertEqual(res.returncode, 0, res.stderr)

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

            # Direct push to main blocked by pre-push
            res_main = run_git(repo, "push", "origin", "main")
            self.assertNotEqual(res_main.returncode, 0)
            self.assertIn("protected branch", res_main.stderr)

            # Pushing a dedicated feature branch succeeds
            run_git(repo, "checkout", "-b", "feat/work")
            res_feat = run_git(repo, "push", "origin", "feat/work")
            self.assertEqual(res_feat.returncode, 0, res_feat.stderr)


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

    def test_clean_cli_repo_and_multiline_block_comments(self) -> None:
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
                "/* multi-line comment\n"
                "   debugger;\n"
                "*/\n"
                "// single-line debugger;\n"
                "const x = 1;\n",
                encoding="utf-8",
            )
            run_git(repo, "add", ".gitignore", ".env.example", "cli.py", "helper.js")
            run_git(repo, "commit", "-m", "feat: cli")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["errors"], [])
            self.assertIn("console-print", {w["code"] for w in data["warnings"]})

    def test_errors_fail_including_star_prefixed_code_and_agents_junk(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "dirty_repo", branch="feat/test")
            (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (repo / ".env").write_text("A=1\n", encoding="utf-8")
            (repo / ".agents" / "scripts" / "__pycache__").mkdir(parents=True)
            (repo / ".agents" / "scripts" / "__pycache__" / "guard.pyc").write_bytes(b"\x00\x01")
            fake_aws = "AKIA" + "0" * 16
            fake_gh = "ghp_" + "a" * 36
            (repo / "bad.py").write_text(
                f'breakpoint()\nAWS = "{fake_aws}"\nGH = "{fake_gh}"\n',
                encoding="utf-8",
            )
            (repo / "bad.js").write_text("debugger;\nconsole.log('hi');\n", encoding="utf-8")
            (repo / "bad.rs").write_text("*ptr = dbg!(x);\n", encoding="utf-8")
            run_git(
                repo,
                "add",
                "-f",
                ".gitignore",
                ".env",
                ".agents/scripts/__pycache__/guard.pyc",
                "bad.py",
                "bad.js",
                "bad.rs",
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
            self.assertIn("rust-dbg", err_codes)
            self.assertIn("secret-aws-access-key", err_codes)
            self.assertIn("secret-github-token", err_codes)

    def test_global_excludes_cannot_mask_missing_local_gitignore_and_md_secrets_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            global_ignore = td_path / "global_ignore"
            global_ignore.write_text(".env\n.env.*\n", encoding="utf-8")

            repo = init_temp_repo(td_path / "md_repo", branch="feat/docs")
            run_git(repo, "config", "core.excludesFile", str(global_ignore))
            # Local .gitignore only ignores .env, NOT .env.local/.env.production (masked by global!)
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

    def test_gitleaks_excerpt_and_timeout_handled_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "gl_repo", branch="feat/gl")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            run_git(repo, "add", ".gitignore")
            run_git(repo, "commit", "-m", "chore: init")

            fake_gl_res = subprocess.CompletedProcess(
                args=["gitleaks"],
                returncode=1,
                stdout="",
                stderr="Finding: secret in app.py:12 (commit abc123)\n",
            )
            orig_run = subprocess.run

            def side_effect(cmd: Any, *args: Any, **kwargs: Any) -> Any:
                if isinstance(cmd, list) and cmd and str(cmd[0]).endswith("gitleaks"):
                    return fake_gl_res
                return orig_run(cmd, *args, **kwargs)

            with (
                mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value="/usr/bin/gitleaks"),
                mock.patch.object(PREFLIGHT_MOD.subprocess, "run", side_effect=side_effect),
            ):
                data = PREFLIGHT_MOD.scan_repo(repo)
            gl_errs = [e for e in data["errors"] if e["code"] == "gitleaks"]
            self.assertEqual(len(gl_errs), 1)
            self.assertIn("app.py:12", gl_errs[0]["message"])

            def timeout_effect(cmd: Any, *args: Any, **kwargs: Any) -> Any:
                if isinstance(cmd, list) and cmd and str(cmd[0]).endswith("gitleaks"):
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=60)
                return orig_run(cmd, *args, **kwargs)

            with (
                mock.patch.object(PREFLIGHT_MOD.shutil, "which", return_value="/usr/bin/gitleaks"),
                mock.patch.object(PREFLIGHT_MOD.subprocess, "run", side_effect=timeout_effect),
            ):
                data_to = PREFLIGHT_MOD.scan_repo(repo)
            self.assertEqual(data_to["info"]["gitleaks"], "timeout")
            self.assertIn("gitleaks-timeout", {e["code"] for e in data_to["errors"]})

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


class AuditRoundThreeRegressionTests(unittest.TestCase):
    """Regressions for the third independent audit of PR #3."""

    def _decide(self, cmd: str, cwd: Path) -> str:
        decision, _ = GUARD_MOD.evaluate_command(cmd, str(cwd), is_windows=False)
        return decision

    def test_guard_env_prefix_config_and_git_dir_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            main = init_temp_repo(Path(td) / "main", branch="main")
            for cmd in (
                "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\" git commit -m x",
                "env GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\" git commit -m x",
                "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null git commit -m x",
                f'GIT_DIR="{(main / ".git").as_posix()}" git commit -m x',
            ):
                self.assertEqual(self._decide(cmd, feat), "deny", cmd)
            self.assertEqual(self._decide("FOO=1 git commit -m x", feat), "ask")

    def test_guard_pull_am_and_git_config_hooks_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            main = init_temp_repo(Path(td) / "main", branch="main")
            for cmd in ("git pull", "git pull --rebase origin main", "git am patch.mbox"):
                self.assertEqual(self._decide(cmd, main), "deny", cmd)
            for cmd in ("git pull --ff-only", "git pull --ff-only origin main"):
                self.assertEqual(self._decide(cmd, main), "ask", cmd)
            self.assertEqual(self._decide("git pull", feat), "ask")
            for cmd in (
                "git config core.hooksPath /dev/null",
                "git config --local core.hooksPath .git/hooks",
                "git config --unset core.hooksPath",
                "git config --unset-all core.hookspath",
            ):
                self.assertEqual(self._decide(cmd, feat), "deny", cmd)
            for cmd in (
                "git config core.hooksPath .githooks",
                "git config --local core.hooksPath ./.githooks",
                "git config --get core.hooksPath",
                "git config core.hooksPath",
                "git config user.name x",
            ):
                self.assertEqual(self._decide(cmd, feat), "ask", cmd)

    def test_guard_push_to_protected_and_push_no_verify_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            feat = init_temp_repo(Path(td) / "feat", branch="feat/x")
            main = init_temp_repo(Path(td) / "main", branch="main")
            for cmd in (
                "git push origin main",
                "git push -u origin master",
                "git push origin HEAD:main",
                "git push origin +main",
                "git push origin feat/x:refs/heads/main",
                "git push --no-verify origin feat/x",
                "git push --mirror origin",
            ):
                self.assertEqual(self._decide(cmd, feat), "deny", cmd)
            for cmd in ("git push", "git push origin HEAD", "git push -u origin"):
                self.assertEqual(self._decide(cmd, main), "deny", cmd)
            for cmd in ("git push", "git push -u origin feat/x", "git push origin main:feat/x", "git push origin HEAD"):
                self.assertEqual(self._decide(cmd, feat), "force_ask", cmd)

    def test_guard_commit_detects_env_under_non_ascii_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/x")
            (repo / "relatório").mkdir()
            (repo / "relatório" / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", "relatório/.env")
            self.assertEqual(self._decide('git commit -m "x"', repo), "deny")

    def test_pre_commit_blocks_env_under_non_ascii_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/x")
            run_git(repo, "config", "core.hooksPath", str(REPO_ROOT / ".githooks"))
            run_git(repo, "config", "core.quotePath", "true")
            (repo / "relatório").mkdir()
            (repo / "relatório" / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
            run_git(repo, "add", "-f", "relatório/.env")
            res = run_git(repo, "commit", "-m", "bad env")
            self.assertNotEqual(res.returncode, 0, res.stdout)
            self.assertIn("environment secret", res.stderr)

    def test_preflight_skips_unignored_vendor_dirs_and_warns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/x")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            for rel, body in (
                (".venv/lib/site.py", "breakpoint()\n"),
                ("venv/lib/site.py", "breakpoint()\n"),
                ("node_modules/pkg/index.js", "debugger;\n"),
            ):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")
            run_git(repo, "add", ".gitignore", "app.py")
            run_git(repo, "commit", "-m", "feat: app")

            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["errors"], [])
            self.assertIn("vendor-dir-not-ignored", {w["code"] for w in data["warnings"]})
            self.assertLessEqual(data["info"]["scannedFiles"], 2)

    def test_preflight_js_template_literals_do_not_hide_debugger(self) -> None:
        lines = PREFLIGHT_MOD.strip_comments_by_line(
            "const u = `https://a.pt`; debugger;\nconst s = `/*`;\ndebugger;\nconst t = `a\n// still string\nb`; debugger;\n",
            ".js",
        )
        rule = PREFLIGHT_MOD.BREAKPOINT_RULES[".js"][0][1]
        hits = [i for i, ln in enumerate(lines, start=1) if rule.search(ln)]
        self.assertEqual(hits, [1, 3, 6], lines)

    def test_preflight_generic_credentials_exempt_in_tests_but_tokens_are_not(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_temp_repo(Path(td) / "repo", branch="feat/x")
            (repo / ".gitignore").write_text(".env\n.env.*\n!.env.example\n", encoding="utf-8")
            for rel in ("tests/test_auth.py", "src/__tests__/auth.test.js", "auth_test.go", "test_login.py"):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('password = "secret12345"\napi_key = "test_token_123"\n', encoding="utf-8")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-m", "test: auth")
            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 0, data)
            self.assertEqual(data["errors"], [])

            (repo / "src" / "config.py").write_text('password = "secret12345"\n', encoding="utf-8")
            (repo / "tests" / "test_token.py").write_text(
                'TOKEN = "ghp_' + "A" * 36 + '"\n', encoding="utf-8"
            )
            rc, data = self.run_preflight(repo)
            self.assertEqual(rc, 1, data)
            codes = {(e["code"], e.get("path", "").split(":")[0]) for e in data["errors"]}
            self.assertIn(("secret-hardcoded-credential", "src/config.py"), codes)
            self.assertIn(("secret-github-token", "tests/test_token.py"), codes)

    run_preflight = PreflightTests.run_preflight


if __name__ == "__main__":
    unittest.main()
