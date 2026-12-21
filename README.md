# Academic Project Workflow

Template de **Context + Harness Engineering** para desenvolver projetos académicos com **Google Antigravity** (nativo) e **GitHub Copilot** (Agent Mode via `AGENTS.md` e `.agents/skills/`), separando cada guarda na camada certa:

- **Servidor (GitHub):** Ruleset em `main` (PR obrigatório + checks verdes + bloqueio de force-push/eliminação) + Secret Scanning Push Protection — impossível de contornar localmente.
- **Qualidade de código (fonte única de verdade):** `.agents/verify.json` + `.agents/scripts/verify.py` + hook `Stop` do Antigravity + `.github/workflows/ci.yml` (`verify` job nos projetos filhos).
- **Acidentes locais:** `.githooks/` (`pre-commit` com `gitleaks git --pre-commit --staged` + `pre-push`) e `.agents/scripts/guard.py` (lomba local leve via `PreToolUse`).

## Estrutura

- **`AGENTS.md`**: regras permanentes compactas (idioma, gate de `RUBRIC_CHECKLIST.md` com exceção para labs/hotfixes, debugging com reprodução determinística, verificação via `.agents/verify.json`, escopo baseado em risco e fluxo `1 branch + 1 PR`).
- **`.agents/verify.json` + `.agents/scripts/verify.py`**: fonte única dos comandos de **build → linter → testes** do projeto; executa em fail-fast com orçamento total de timeout (`150s`), limpa a árvore de processos em timeout, devolve apenas a cauda curta do erro (default 40 linhas) e alimenta simultaneamente o terminal local, o hook **`Stop`** (revalida correções até `maxContinuations: 2` via `executionNum`, rastreia turnos com edições de código via `PostToolUse` e guarda cache por fingerprint de conteúdo em `.git/` para evitar execuções duplicadas), o aviso inicial **`SessionStart`** (`.githooks` inativo ou código sem `verify.json`) e o job `verify` em `.github/workflows/ci.yml` (`--require-steps-if-code` evita falsos verdes quando já há código).
- **`.agents/hooks.json` + `.agents/scripts/guard.py`**: hook `PreToolUse` leve que bloqueia mutações/push diretos em `main`/`master`, `--no-verify`/`core.hooksPath`/`GIT_CONFIG_*` e `git add`/`commit` diretos de `.env*`, impõe `force_ask` nos restantes `git push`, `gh pr create` e `gh pr merge`, e delega os demais comandos em `ask` (nunca auto-aprovando).
- **`.githooks/pre-commit` + `.githooks/pre-push` + `.gitattributes`**: guardas em POSIX `sh` puro com LF garantido; bloqueiam commits/pushes em `main`/`master`, commits de `.env*` (incluindo caminhos com acentos) e correm `gitleaks git --pre-commit --staged` quando instalado (use `REQUIRE_GITLEAKS=1` para tornar obrigatório).
- **`.agents/scripts/preflight.py`**: auditoria pré-entrega focada em higiene que os linters não cobrem — **`ERROR`** (exit `1`: `.env*` rastreado ou fora do `.gitignore` local, lixo rastreado incluindo `.agents/`, segredos de alta precisão e `gitleaks git`) e **`WARNING`** (exit `0`: `gitleaks` em falta, pastas `.venv`/`node_modules` fora do `.gitignore`, `.githooks` inativo, working tree sujo, ficheiros do template `AGENTS.md`/`.agents`/`.githooks`/`RUBRIC_CHECKLIST.md`). Regras de `print`/`debugger` pertencem aos linters do projeto em `.agents/verify.json`.
- **`.agents/skills/` (3 skills sob demanda):**

| Skill | Quando usar |
| :--- | :--- |
| `briefing-analyzer` | Ao receber o enunciado, PDF ou rubrica, para gerar `RUBRIC_CHECKLIST.md` e validar ambiguidades antes de programar |
| `submission-packager` | Antes da entrega final, para correr `verify.py` + `preflight.py`, auditar a rubrica e gerar o `README.md` do projeto |
| `handoff` | Apenas quando pedido explicitamente pelo utilizador, para gerar um resumo estruturado ao mudar de sessão ou assistente |

## Pré-requisitos

- **Antigravity hooks, `verify.py` e `preflight.py`:** **Python 3** no `PATH` (`python`, `python3` ou `py -3` no Windows).
- **Git hooks locais (`.githooks/`):** POSIX `sh` puro (Linux, macOS, Git Bash no Windows). **Recomendado:** instalar [`gitleaks`](https://github.com/gitleaks/gitleaks#installing) para detetar segredos logo no `pre-commit`.

## Como usar

### 1. Num projeto novo *(recomendado — via GitHub Template)*

```bash
gh repo create <project-name> --template leonardodslourenco/workflow --private --clone
cd <project-name>
git config core.hooksPath .githooks
```

Passos iniciais na branch `docs/project-setup`:
1. Remover `.agents/tests/` (testes internos do template do workflow) e preencher `[PREENCHER POR PROJETO]` em `AGENTS.md`.
2. Configurar `.agents/verify.json` com os comandos de build/lint/testes do projeto (excluindo `.agents` no linter se aplicável), por exemplo:
   ```json
   {
     "steps": [
       { "name": "lint", "command": "ruff check --exclude .agents ." },
       { "name": "test", "command": "pytest -q" }
     ],
     "tailLines": 40,
     "timeoutSeconds": 60,
     "totalTimeoutSeconds": 150,
     "maxContinuations": 2
   }
   ```
3. Ajustar o setup de runtime em `.github/workflows/ci.yml` (job `verify`) se o projeto precisar de Node/Java/Go/etc.
4. *(Recomendado)* Ativar **Branch Ruleset** em `main` no GitHub (exigir PR, exigir check `verify`, bloquear force-push e eliminação) e **Secret Scanning Push Protection** (ativo por omissão em repos públicos).

### 2. Num projeto já existente *(merge seguro — sem sobrescrever)*

> Substituir `main` por uma tag de release (ex.: `v2.0.0`) para fixar a versão. Estes comandos acrescentam apenas ficheiros em falta dentro de `.agents/`/`.githooks/` e garantem as regras `.env` no `.gitignore` existente sem apagar nada.

**Linux / macOS / Git Bash:**
```bash
tmp=$(mktemp -d) && git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git "$tmp"
rm -rf "$tmp/.agents/tests"
for f in AGENTS.md .gitattributes; do
  [ -e "$f" ] && echo "$f já existe (rever manualmente)" || cp "$tmp/$f" "$f"
done
for dir in .agents .githooks; do
  (cd "$tmp" && find "$dir" -type f) | while IFS= read -r rel; do
    mkdir -p "$(dirname "$rel")"
    [ -e "$rel" ] && echo "$rel já existe (mantido)" || cp "$tmp/$rel" "$rel"
  done
done
touch .gitignore
for pat in ".env" ".env.*" "!.env.example"; do
  grep -Fxq "$pat" .gitignore || printf '%s\n' "$pat" >> .gitignore
done
chmod +x .githooks/pre-commit .githooks/pre-push 2>/dev/null || true
rm -rf "$tmp" && git config core.hooksPath .githooks
```

**Windows (PowerShell 5.1+ / 7+):**
```powershell
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wf-" + [guid]::NewGuid())
git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git $tmp
Remove-Item "$tmp\.agents\tests" -Recurse -Force -ErrorAction SilentlyContinue
foreach ($f in @('AGENTS.md', '.gitattributes')) {
  if (Test-Path ".\$f") { Write-Host "$f já existe (rever manualmente)" } else { Copy-Item "$tmp\$f" ".\$f" }
}
foreach ($dir in @('.agents', '.githooks')) {
  Get-ChildItem "$tmp\$dir" -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($tmp.Length + 1)
    $dst = Join-Path "." $rel
    New-Item -ItemType Directory -Path (Split-Path $dst) -Force | Out-Null
    if (Test-Path $dst) { Write-Host "$rel já existe (mantido)" } else { Copy-Item $_.FullName $dst }
  }
}
if (-not (Test-Path .gitignore)) { New-Item -ItemType File .gitignore | Out-Null }
$gi = Get-Content .gitignore -ErrorAction SilentlyContinue
foreach ($pat in @('.env', '.env.*', '!.env.example')) {
  if ($gi -notcontains $pat) { Add-Content .gitignore $pat }
}
Remove-Item $tmp -Recurse -Force
git config core.hooksPath .githooks
```

## Testar o Harness

Os testes do harness vivem isolados em `.agents/tests/test_harness.py` e correm em `ubuntu-latest` e `windows-latest` via `.github/workflows/ci.yml` (job `harness`, restrito ao repositório template `leonardodslourenco/workflow`):

```bash
python3 -m unittest discover -s .agents/tests -v
```
*(Em Windows com `python` ou `py`: `python -m unittest discover -s .agents/tests -v` ou `py -3 -m unittest discover -s .agents/tests -v`.)*
