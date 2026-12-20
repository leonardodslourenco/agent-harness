# Academic Project Workflow

Template minimalista de regras permanentes (`AGENTS.md`) e **Agent Skills** (`.agents/skills/`) para desenvolver projetos académicos com **Google Antigravity** (nativo) e **GitHub Copilot** (Agent Mode com suporte a `AGENTS.md` e `.agents/skills/`).

## Estrutura

- **`AGENTS.md`**: regras permanentes e autossuficientes (idioma, gate de `RUBRIC_CHECKLIST.md`, debugging por reprodução determinística, verificação obrigatória `build → lint → testes`, segurança, controlo de escopo baseado em risco e fluxo `1 branch + 1 PR` sob confirmação).
- **`.gitignore`**: proteção base contra commit acidental de `.env` e ficheiros temporários.
- **`.agents/skills/` (3 skills sob demanda):**

| Skill | Quando usar |
| :--- | :--- |
| `briefing-analyzer` | Ao receber o enunciado, PDF ou rubrica, para gerar `RUBRIC_CHECKLIST.md` e validar ambiguidades antes de programar |
| `submission-packager` | Antes da entrega final, para auditar a rubrica, correr checks determinísticos de lixo/debug/segredos e gerar o `README.md` do projeto |
| `handoff` | Apenas a pedido explícito (`/handoff`), para gerar um resumo limpo ao mudar de sessão ou de assistente |

## Como usar

### 1. Num projeto novo *(recomendado — via GitHub Template)*

```bash
gh repo create <project-name> --template leonardodslourenco/workflow --private --clone
```

Depois de clonar, criar a branch `docs/project-setup`, preencher os campos `[PREENCHER POR PROJETO]` em `AGENTS.md` e enviar o enunciado para gerar `RUBRIC_CHECKLIST.md`.

### 2. Num projeto já existente *(versionado por tag/branch)*

> **Atenção:** verificar antes se o projeto já tem `AGENTS.md`, `.agents/` ou `.gitignore` para não sobrescrever configurações existentes. Para fixar uma versão específica, substituir `main` por uma tag de release (ex.: `v2.0.0`).

**Linux / macOS / Git Bash:**
```bash
tmp=$(mktemp -d) && git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git "$tmp" \
  && cp -Ri "$tmp/AGENTS.md" "$tmp/.agents" . && rm -rf "$tmp"
```

**Windows (PowerShell):**
```powershell
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("wf-" + [guid]::NewGuid())
git clone --depth=1 --branch main https://github.com/leonardodslourenco/workflow.git $tmp
Copy-Item -Path "$tmp\AGENTS.md", "$tmp\.agents" -Destination . -Recurse -Confirm
Remove-Item -Path $tmp -Recurse -Force
```
