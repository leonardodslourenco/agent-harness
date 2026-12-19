# Regras Permanentes do Repositório

Estas regras aplicam-se a todos os turnos neste repositório.

## Idioma e Convenções

- **Comunicação:** Responder sempre ao utilizador em **Português de Portugal (PT-PT)**.
- **Código e Git:** Escrever código-fonte, nomes de ficheiros, variáveis, funções, classes, comentários técnicos e mensagens de commit em **Inglês**, salvo indicação explícita em contrário no enunciado do projeto.

## Processo Obrigatório

- **Gate de implementação:** Nunca escrever nem gerar código de aplicação antes de existir um ficheiro `RUBRIC_CHECKLIST.md` na raiz do repositório **explicitamente aprovado pelo utilizador**.
- **Fluxo de trabalho com skills:**
  0. *(Se existir código base/starter repo)* Usar `codebase-onboarding` primeiro; em caso de conflito de versões ou restrições, prevalece sempre o enunciado.
  1. Ao receber um enunciado, PDF ou briefing de projeto, usar a skill `briefing-analyzer`.
  2. Ao concluir cada funcionalidade, marco ou etapa do plano, usar a skill `verify-before-done`.
  3. Ao preparar a entrega final ou revisão pré-submissão, usar a skill `submission-packager`.

## Segurança e Boas Práticas

- **Zero segredos hardcoded:** Nunca incluir passwords, tokens, chaves API ou credenciais no código-fonte ou em ficheiros versionados.
- **Gestão de ambiente:** Nunca commitar ficheiros `.env` reais. Garantir que `.env` está incluído no `.gitignore` e fornecer um `.env.example` apenas com chaves sem valores sensíveis quando necessário.
- **Validação de inputs:** Validar e sanitizar sempre todos os inputs externos ou de utilizador (argumentos CLI, pedidos HTTP, formulários, ficheiros, queries) e tratar erros de forma explícita.

## Controlo de Alterações

- **Limite de impacto:** Antes de criar, editar ou apagar **mais de 3 ficheiros em simultâneo** numa ação fora de um plano ou checklist já aprovado, apresentar um plano curto (ficheiros afetados e objetivo de cada alteração) e aguardar confirmação do utilizador.
- **Foco no escopo:** Limitar as alterações à tarefa pedida; evitar refatorizações paralelas não solicitadas.

## Fluxo Git (Branches e PRs)

- **Nunca desenvolver em `main`/`master`:** Antes de iniciar cada funcionalidade, marco ou correção, criar uma branch dedicada a partir de `main` atualizado (`feat/<nome>`, `fix/<nome>`, `refactor/<nome>`, `docs/<nome>`). O setup inicial (`AGENTS.md` e `RUBRIC_CHECKLIST.md`) deve ficar numa branch `docs/project-setup` antes do primeiro código.
- **1 branch + 1 PR por funcionalidade/marco:** Manter cada branch focada num único objetivo ou grupo lógico de tarefas, com commits locais atómicos em Inglês (Conventional Commits).
- **Ações remotas sob confirmação:** Nunca executar `git push` nem abrir Pull Requests (`gh pr create`) automaticamente; apresentar o resumo da etapa e pedir confirmação explícita ao utilizador primeiro.

## Contexto Específico do Projeto

> Substituir os campos abaixo com os dados da unidade curricular antes de iniciar o projeto.

- **Unidade Curricular / Projeto:** `[PREENCHER POR PROJETO]`
- **Linguagem e Versão Obrigatória (ex.: Python 3.12, Node.js 22, Java 21):** `[PREENCHER POR PROJETO]`
- **Frameworks e Bibliotecas (permitidas / proibidas):** `[PREENCHER POR PROJETO]`
- **Base de Dados / Infraestrutura Obrigatória:** `[PREENCHER POR PROJETO]`
- **Comandos de Build, Lint e Testes (se específicos):** `[PREENCHER POR PROJETO]`
- **Restrições Adicionais do Enunciado (estilo, desempenho, formato de entrega):** `[PREENCHER POR PROJETO]`
