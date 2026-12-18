# Academic Project Workflow (Antigravity & GitHub Copilot)

Template de regras permanentes (`AGENTS.md`) e **Agent Skills** (`.agents/skills/`) para desenvolver projetos académicos de forma disciplinada, previsível e verificável.

## Como usar

### 1. Num projeto novo (via GitHub Template)

```bash
gh repo create <project-name> --template leonardodslourenco/workflow --private --clone
```

Depois de clonar, abrir `AGENTS.md` e substituir os campos `[PREENCHER POR PROJETO]` pela stack e restrições da unidade curricular.

### 2. Num projeto já existente

Executar na raiz do repositório existente:

```bash
git clone --depth=1 https://github.com/leonardodslourenco/workflow.git /tmp/wf && cp -r /tmp/wf/AGENTS.md /tmp/wf/.agents . && rm -rf /tmp/wf
```

## Skills incluídas

| Skill | Quando usar |
| :--- | :--- |
| `codebase-onboarding` | Ao abrir um repositório existente ou código base fornecido pelo docente, para mapear arquitetura e comandos |
| `briefing-analyzer` | Ao receber o enunciado/PDF/rubrica, para gerar `RUBRIC_CHECKLIST.md` e validar ambiguidades antes de programar |
| `tdd` | Ao implementar funcionalidades ou lógica testável em ciclos *red → green → refactor* |
| `diagnosing-bugs` | Ao investigar bugs difíceis, testes intermitentes ou regressões com reprodução determinística |
| `verify-before-done` | Ao concluir cada funcionalidade ou marco (build, lint, testes, atualização da checklist e commit local) |
| `handoff` | A pedido explícito, para gerar um resumo limpo ao mudar de sessão ou de assistente |
| `submission-packager` | Antes da entrega final, para auditar a rubrica, limpar debug/segredos e gerar o `README.md` do projeto |
