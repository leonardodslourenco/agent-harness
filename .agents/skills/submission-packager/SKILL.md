---
name: submission-packager
description: >-
  Executa auditoria determinística pré-entrega (.agents/scripts/preflight.py)
  e validação contra RUBRIC_CHECKLIST.md, gera ou atualiza um README.md limpo
  e fecha a branch de submissão. Ativar quando o utilizador pedir para preparar
  a entrega final ou revisão pré-submissão; NÃO ativar durante desenvolvimento
  normal.
---

# Submission Packager

Audita o projeto antes da entrega final com verificações determinísticas e prepara `README.md` reproduzível.

## Passos Obrigatórios

1. **Auditar rubrica e suite do projeto:**
   - Ler `RUBRIC_CHECKLIST.md` (se existir), listar todos os `- [ ]` como **obrigatório** vs. **bónus** e confirmar que cada `- [x]` corresponde a ficheiros/testes reais.
   - Correr `python3 .agents/scripts/verify.py` (ou `python .agents/scripts/verify.py` em Windows) — ou os comandos reais de **build → linter → testes** se `.agents/verify.json` não estiver preenchido.
2. **Atualizar `README.md`:**
   - Substituir o `README.md` inicial do template por um guia conciso e reproduzível: **Descrição e Arquitetura**, **Pré-requisitos**, **Instalação/Configuração**, **Como Executar** e **Como Testar** (apenas comandos confirmados no Passo 1).
3. **Correr auditoria determinística final:**
   - Executar `python3 .agents/scripts/preflight.py` (ou `python .agents/scripts/preflight.py` em Windows) na raiz do repositório **depois** de atualizar o `README.md`.
   - Resolver todos os **`ERROR`** (exit code `1`: `.env` rastreado ou fora do `.gitignore`, segredos, lixo rastreado) e rever com o utilizador os **`WARNING`** (`.githooks` inativo, `gitleaks` em falta, pastas de dependências fora do `.gitignore`, ficheiros do template `AGENTS.md`/`.agents/`/`.githooks/`/`RUBRIC_CHECKLIST.md` a manter ou excluir).
4. **Fechar ciclo Git e emitir veredito:**
   - Confirmar que as feature branches concluídas foram integradas em `main`/`master`; aplicar alterações finais em `docs/submission`, criar commit local em Inglês e propor `git push` + PR (só executar após confirmação).
   - Fechar com cobertura da rubrica (`X/Y`), resumo do `preflight.py` e veredito: `Pronto para submissão` ou `Ação necessária antes da submissão`.
