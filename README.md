# Academic Project Workflow

Template de **Context + Harness Engineering** (`AGENTS.md`, `.agents/hooks.json`, scripts determinísticos, `.githooks/` e 3 Agent Skills) para desenvolver projetos académicos com **Google Antigravity** (nativo) e **GitHub Copilot** (Agent Mode com suporte a `AGENTS.md` e `.agents/skills/`).

## Estrutura

- **`AGENTS.md`**: regras permanentes compactas (idioma, gate de `RUBRIC_CHECKLIST.md` com exceção para labs/hotfixes, debugging com reprodução determinística, verificação `build → lint → testes`, escopo baseado em risco e fluxo `1 branch + 1 PR`).
- **`.agents/hooks.json` + `.agents/scripts/guard.py`**: hook `PreToolUse` nativo do Antigravity (`run_command`) que bloqueia mecanicamente mutações diretas em `main`/`master` (`commit`, `merge`, `rebase`, `cherry-pick`, `revert`, `am`, `pull` sem `--ff-only`), push para `main`/`master`, bypass de hooks (`--no-verify`, `-c core.hooksPath`, `GIT_CONFIG_*`, `git config core.hooksPath <outro>`) e stage/commit de `.env*` (exceto `.env.example`), impõe `force_ask` nos restantes `git push`, `gh pr create` e `gh pr merge`, e delega os restantes comandos em modo `ask` (nunca auto-aprovando comandos arbitrários).
- **`.githooks/pre-commit` + `.githooks/pre-push` + `.gitattributes`**: guardas equivalentes em POSIX `sh` puro (sem depender de Python) com line endings LF garantidos, bloqueando commits/pushes diretos em `main`/`master` e commits de `.env*` no GitHub Copilot e no terminal.
- **`.agents/scripts/preflight.py`**: auditoria pré-entrega determinística separando **`ERROR`** (exit `1`: `.env*` rastreado ou `.env`/`.env.local`/`.env.production` fora do `.gitignore` local, segredos de alta precisão inclusive em Markdown, lixo rastreado incluindo em `.agents/`, breakpoints com AST Python e comentários multi-linha filtrados) de **`WARNING`** (exit `0`: `.githooks` inativo, working tree sujo, `print`/`console.log` truncados a 10 ocorrências + contagem total, ficheiros do template).
- **`.agents/skills/` (3 skills sob demanda):**

| Skill | Quando usar |
| :--- | :--- |
| `briefing-analyzer` | Ao receber o enunciado, PDF ou rubrica, para gerar `RUBRIC_CHECKLIST.md` e validar ambiguidades antes de programar |
| `submission-packager` | Antes da entrega final, para auditar a rubrica, correr `.agents/scripts/preflight.py` e gerar o `README.md` do projeto |
| `handoff` | Apenas quando pedido explicitamente pelo utilizador, para gerar um resumo estruturado ao mudar de sessão ou assistente |

## Pré-requisitos do Harness

- **Antigravity hooks e `preflight.py`:** requerem **Python 3** no `PATH` (`python`, `python3` ou `py -3` no Windows).
- **Git pre-commit hook local (`.githooks/pre-commit`):** POSIX `sh` puro (funciona em Linux, macOS e Git Bash no Windows sem Python).

## Como usar

### 1. Num projeto novo *(recomendado — via GitHub Template)*

```bash
gh repo create <project-name> --template leonardodslourenco/workflow --private --clone
cd <project-name>
git config core.hooksPath .githooks
```

Depois de ativar os hooks locais, criar a branch `docs/project-setup`, preencher `[PREENCHER POR PROJETO]` em `AGENTS.md` e enviar o enunciado para gerar `RUBRIC_CHECKLIST.md`.

### 2. Num projeto já existente *(versionado por tag/branch)*

> Substituir `main` por uma tag de release (ex.: `v2.0.0`) para fixar a versão. Os comandos abaixo evitam sobrescrever um `AGENTS.md` ou `.gitignore` já existentes.

**Linux / macOS / Git Bash:**
```bash
tmp=$(mktemp -d) && git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git "$tmp"
rm -rf "$tmp/.agents/tests"
for item in AGENTS.md .agents .githooks .gitattributes .gitignore; do
  if [ -e "$item" ]; then echo "$item já existe (não sobrescrito)"; else cp -R "$tmp/$item" .; fi
done
chmod +x .githooks/pre-commit .githooks/pre-push 2>/dev/null || true
rm -rf "$tmp" && git config core.hooksPath .githooks
```

**Windows (PowerShell 5.1+ / 7+):**
```powershell
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wf-" + [guid]::NewGuid())
git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git $tmp
Remove-Item "$tmp\.agents\tests" -Recurse -Force -ErrorAction SilentlyContinue
foreach ($item in @('AGENTS.md', '.agents', '.githooks', '.gitattributes', '.gitignore')) {
  if (Test-Path ".\$item") { Write-Host "$item já existe (não sobrescrito)" } else { Copy-Item "$tmp\$item" . -Recurse }
}
Remove-Item $tmp -Recurse -Force
git config core.hooksPath .githooks
```

## Testar o Harness

Os testes do próprio harness vivem isolados em `.agents/tests/test_harness.py` (fora da raiz, para não interferir com `pytest` ou suites do projeto) e correm automaticamente em `ubuntu-latest` e `windows-latest` via `.github/workflows/ci.yml` (restrito ao repositório template `leonardodslourenco/workflow`):

```bash
python3 -m unittest discover -s .agents/tests -v
```
*(Em Windows com `python` ou `py`: `python -m unittest discover -s .agents/tests -v` ou `py -3 -m unittest discover -s .agents/tests -v`.)*
