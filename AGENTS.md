# Regras Permanentes do Repositório

Estas regras aplicam-se a todos os turnos neste repositório.

## Idioma e Convenções

- **Comunicação:** Responder sempre ao utilizador em **Português de Portugal (PT-PT)**.
- **Código e Git:** Escrever código-fonte, nomes de ficheiros, variáveis, funções, classes, comentários técnicos, commits e títulos de PR em **Inglês**, salvo indicação explícita em contrário no enunciado do projeto.

## Processo e Skills

- **Gate de implementação:** Nunca escrever nem gerar código de aplicação antes de existir `RUBRIC_CHECKLIST.md` na raiz **explicitamente aprovado pelo utilizador**. Se existir código base (*starter repo*) em conflito com o enunciado, prevalece sempre o enunciado.
- **Skills sob demanda (3):**
  - `briefing-analyzer` — ao receber um enunciado, PDF ou rubrica;
  - `submission-packager` — ao preparar a entrega final ou revisão pré-submissão;
  - `handoff` — apenas quando o utilizador pedir explicitamente passagem de contexto entre sessões ou assistentes.

## Execução, Debugging e Fecho de Etapa

- **Debugging disciplinado:** Antes de corrigir um bug, criar uma reprodução determinística que falha (teste ou comando mínimo) e incluir um teste de regressão na correção.
- **Verificação obrigatória antes de fechar qualquer etapa:** Ler os manifestos/configuração reais do projeto e executar **build/type-check → linter → testes** no terminal. Corrigir erros reais sem silenciar avisos nem apagar testes (se falhar 3 tentativas seguidas sem progresso, parar e reportar o bloqueio).
- **Atualizar rubrica:** Marcar `- [x]` em `RUBRIC_CHECKLIST.md` apenas nos itens totalmente implementados e confirmados pelos checks da etapa.

## Segurança e Controlo de Escopo

- **Zero segredos hardcoded:** Nunca colocar passwords, tokens, chaves API ou credenciais no código ou em ficheiros versionados.
- **Gestão de ambiente:** Nunca commitar `.env` reais; manter `.env` no `.gitignore` e fornecer `.env.example` apenas com chaves quando necessário.
- **Validação de inputs:** Validar e sanitizar inputs externos/de utilizador e tratar erros de forma explícita.
- **Escopo baseado em risco:** Limitar alterações à tarefa pedida. Pedir confirmação explícita antes de ações destrutivas ou de alto impacto (apagar ficheiros, alterar schemas/migrações de BD, adicionar novas dependências ou refatorizar fora do escopo).

## Fluxo Git (Branches e PRs)

- **Nunca desenvolver em `main`/`master`:** Criar uma branch dedicada a partir da branch base atualizada (`feat/<nome>`, `fix/<nome>`, `refactor/<nome>`, `docs/<nome>`). O setup inicial (`AGENTS.md` e `RUBRIC_CHECKLIST.md`) deve ficar em `docs/project-setup`.
- **1 branch + 1 PR por funcionalidade/marco:** Criar commits locais atómicos em Inglês (Conventional Commits) na branch da etapa, sem incluir `.env` nem ficheiros temporários.
- **Ações remotas sob confirmação:** Nunca executar `git push` nem `gh pr create` automaticamente. No fecho da etapa, apresentar resumo (ficheiros, checks executados, progresso na rubrica, branch/commit local e título de PR sugerido) e aguardar confirmação explícita.

## Contexto Específico do Projeto

> Substituir os campos abaixo com os dados da unidade curricular antes de iniciar o projeto.

- **Unidade Curricular / Projeto:** `[PREENCHER POR PROJETO]`
- **Linguagem e Versão Obrigatória (ex.: Python 3.12, Node.js 22, Java 21):** `[PREENCHER POR PROJETO]`
- **Frameworks e Bibliotecas (permitidas / proibidas):** `[PREENCHER POR PROJETO]`
- **Base de Dados / Infraestrutura Obrigatória:** `[PREENCHER POR PROJETO]`
- **Comandos de Build, Lint e Testes (se específicos):** `[PREENCHER POR PROJETO]`
- **Restrições Adicionais do Enunciado (estilo, desempenho, formato de entrega):** `[PREENCHER POR PROJETO]`
