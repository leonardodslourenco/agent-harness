---
name: submission-packager
description: >-
  Audita o repositório contra RUBRIC_CHECKLIST.md usando comandos
  determinísticos para detetar lixo, debug e segredos/.gitignore, e cria ou
  atualiza um README.md limpo para entrega. Ativar quando o utilizador pedir
  para preparar a entrega final ou fazer revisão pré-submissão; NÃO ativar
  durante desenvolvimento normal.
---

# Submission Packager

Executa a auditoria final do projeto académico antes da entrega para evitar perdas de nota por requisitos omissos, lixo no repositório ou documentação incompleta.

## Passos Obrigatórios

### 1. Auditar conformidade com `RUBRIC_CHECKLIST.md`

1. Ler `RUBRIC_CHECKLIST.md` integralmente e listar todos os itens ainda por concluir (`- [ ]`), classificando cada um como **crítico/obrigatório** ou **opcional/bónus**.
2. Para os itens marcados como `- [x]`, confirmar que os ficheiros, funcionalidades ou testes correspondentes existem no repositório.
3. Correr os comandos reais de **build, linter e testes** do projeto para confirmar que o estado atual está verde.

### 2. Executar auditoria determinística de higiene, debug e segurança

Usar ferramentas CLI determinísticas no terminal (em vez de leitura manual de todo o código):

1. **Ficheiros temporários e `.env` rastreados:**
   - Correr `git status --short` e `git ls-files` para detetar artefactos indesejados (`__pycache__/`, `.pytest_cache/`, `.DS_Store`, `*.log`, `*.tmp`, `*.bak`, builds/dependências versionadas) ou ficheiros `.env` rastreados.
   - Confirmar que `.env` consta em `.gitignore` e que existe `.env.example` sem segredos se o projeto usar variáveis de ambiente.
2. **Debug esquecido e segredos:**
   - Correr `rg` (ou `git grep` em fallback) para localizar marcadores de debug (`debugger|pdb\.set_trace|breakpoint\(|console\.log\(|TODO|FIXME`) e padrões comuns de segredos hardcoded (chaves API, tokens, passwords, blocos `PRIVATE KEY`). Distinguir output legítimo da aplicação de debug temporário antes de remover.
   - Se `gitleaks` (ou `trufflehog`) estiver instalado no ambiente, executá-lo sobre o repositório; caso contrário, registar que a verificação de segredos usou apenas `rg`/`git grep` e `.gitignore`.
3. **Ficheiros herdados do template:** confirmar com o utilizador se `AGENTS.md`, `.agents/` e `RUBRIC_CHECKLIST.md` devem permanecer no repositório ou ser excluídos da entrega final.
4. Pedir confirmação antes de apagar ficheiros ou fazer limpezas amplas fora do escopo (conforme `AGENTS.md`).

### 3. Criar ou atualizar `README.md`

Criar ou atualizar `README.md` na raiz (substituindo integralmente o `README.md` inicial do template, se presente) com informação concisa e reproduzível a partir de um clone limpo:

1. **Descrição e Arquitetura:** objetivo do projeto e organização das pastas/módulos principais.
2. **Pré-requisitos:** versões exatas de linguagem, runtime, gestor de pacotes ou serviços externos.
3. **Configuração e Instalação:** comandos exatos para instalar dependências e configurar variáveis de ambiente (`.env.example`, se aplicável).
4. **Como Executar:** comandos exatos para arrancar/correr a aplicação do zero.
5. **Como Testar e Validar:** comandos exatos de build, linter e testes já confirmados no Passo 1 (nunca inventar comandos).

### 4. Fechar o ciclo Git e apresentar relatório pré-submissão

1. Verificar que todas as feature branches concluídas já foram integradas na branch base (`main`/`master`); aplicar limpezas finais e `README.md` numa branch dedicada (`docs/submission`), criar o commit local em Inglês e propor `git push` + Pull Request (só executar após confirmação).
2. Concluir com um veredito claro contendo:
   - **Cobertura da rubrica:** `X/Y` concluídos e lista explícita de requisitos em falta;
   - **Higiene e segurança:** ferramentas corridas, problemas encontrados e estado (corrigidos ou pendentes);
   - **Documentação:** confirmação de `README.md` criado/atualizado;
   - **Veredito final:** `Pronto para submissão` ou `Ação necessária antes da submissão`.
