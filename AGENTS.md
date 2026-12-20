# Regras Permanentes do Repositório

Estas regras aplicam-se a todos os turnos neste repositório.

## Idioma e Convenções

- **Comunicação:** Responder sempre ao utilizador em **Português de Portugal (PT-PT)**.
- **Código e Git:** Escrever código-fonte, nomes de ficheiros, variáveis, funções, classes, comentários técnicos, commits e títulos de PR em **Inglês**, salvo indicação explícita em contrário no enunciado do projeto.

## Processo e Skills

- **Gate de implementação:** Em projetos com enunciado ou rubrica formal, nunca escrever código de aplicação antes de existir `RUBRIC_CHECKLIST.md` na raiz **explicitamente aprovado pelo utilizador** (em conflito entre *starter repo* e enunciado, prevalece o enunciado). *Exceção:* laboratórios curtos, exercícios isolados ou hotfixes rápidos sem enunciado formal podem avançar diretamente após confirmar o escopo em 1–2 linhas.
- **Skills sob demanda (3):**
  - `briefing-analyzer` — ao receber um enunciado, PDF ou rubrica;
  - `submission-packager` — ao preparar a entrega final ou revisão pré-submissão (usa `.agents/scripts/preflight.py`);
  - `handoff` — apenas quando o utilizador pedir explicitamente passagem de contexto entre sessões ou assistentes.

## Execução, Debugging e Escopo

- **Debugging disciplinado:** Antes de corrigir um bug, criar uma reprodução determinística a falhar (teste ou comando mínimo) e incluir um teste de regressão na correção.
- **Verificação obrigatória antes de fechar etapa:** Ler os manifestos/configuração reais do projeto e executar **build/type-check → linter → testes** no terminal. Corrigir erros reais sem silenciar avisos nem apagar testes (parar após 3 tentativas seguidas sem progresso e reportar o bloqueio).
- **Atualizar rubrica:** Se `RUBRIC_CHECKLIST.md` existir, marcar `- [x]` apenas nos itens totalmente implementados e confirmados pelos checks da etapa.
- **Escopo baseado em risco:** Limitar alterações à tarefa pedida. Pedir confirmação explícita antes de ações destrutivas ou de alto impacto (apagar ficheiros, alterar schemas/migrações de BD, adicionar novas dependências ou refatorizar fora do escopo).

## Fluxo Git e Guardas Determinísticos

- **Proteções ativas no harness:** `.agents/hooks.json` (Antigravity `PreToolUse` via `.agents/scripts/guard.py`) e `.githooks/pre-commit` bloqueiam mutações diretas em `main`/`master` (`commit`, `merge`, `rebase`, `cherry-pick`, `revert`), `git commit --no-verify` e stage/commit de `.env*` (exceto `.env.example`), e impõem confirmação explícita (`force_ask`) em `git push`, `gh pr create` e `gh pr merge`.
- **1 branch + 1 PR por funcionalidade/marco:** Criar branch dedicada a partir da branch base atualizada (`feat/<nome>`, `fix/<nome>`, `refactor/<nome>`, `docs/<nome>`; setup inicial em `docs/project-setup`), com commits locais atómicos em Inglês (Conventional Commits).
- **Fecho de etapa:** Apresentar resumo (ficheiros, checks executados, progresso na rubrica, branch/commit local e título de PR sugerido) e aguardar confirmação antes de enviar para o remoto.

## Contexto Específico do Projeto

> Substituir os campos abaixo com os dados da unidade curricular antes de iniciar o projeto.

- **Unidade Curricular / Projeto:** `[PREENCHER POR PROJETO]`
- **Linguagem e Versão Obrigatória (ex.: Python 3.12, Node.js 22, Java 21):** `[PREENCHER POR PROJETO]`
- **Frameworks e Bibliotecas (permitidas / proibidas):** `[PREENCHER POR PROJETO]`
- **Base de Dados / Infraestrutura Obrigatória:** `[PREENCHER POR PROJETO]`
- **Comandos de Build, Lint e Testes (se específicos):** `[PREENCHER POR PROJETO]`
- **Restrições Adicionais do Enunciado (estilo, desempenho, formato de entrega):** `[PREENCHER POR PROJETO]`
