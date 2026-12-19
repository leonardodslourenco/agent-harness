---
name: verify-before-done
description: >-
  Deteta e executa automaticamente os comandos de build, linter e testes do
  projeto, corrige erros ou avisos, atualiza RUBRIC_CHECKLIST.md, cria um
  commit local na branch da etapa e propõe o Pull Request para main. Ativar
  sempre que uma funcionalidade, marco ou etapa do plano de implementação for
  concluída; NÃO ativar durante a fase de planeamento ou análise de enunciado.
---

# Verify Before Done

Garante que cada funcionalidade ou marco fica validado por build, linter e testes antes de dar a etapa como concluída.

## Passos Obrigatórios

### 1. Detetar os comandos de verificação do projeto

Inspecionar primeiro a secção de contexto em `AGENTS.md` e depois os ficheiros de configuração do repositório para identificar os comandos reais de **build**, **linter/type-check** e **testes**:

| Indicador no Repositório | Build / Type-check | Linter | Testes |
| :--- | :--- | :--- | :--- |
| `package.json` | `npm run build` / `tsc --noEmit` | `npm run lint` | `npm test` |
| `pyproject.toml` / `pytest.ini` | `mypy .` (se configurado) | `ruff check .` / `flake8` | `pytest` |
| `pom.xml` | `mvn compile` | `mvn checkstyle:check` (se configurado) | `mvn test` |
| `build.gradle` / `build.gradle.kts` | `./gradlew build -x test` | `./gradlew check` | `./gradlew test` |
| `Cargo.toml` | `cargo build` | `cargo clippy` | `cargo test` |
| `go.mod` | `go build ./...` | `go vet ./...` | `go test ./...` |
| `Makefile` | alvos `build` / `lint` / `test` definidos no ficheiro | — | — |

- Confirmar sempre os scripts/alvos realmente existentes antes de os correr (ex.: ler `scripts` em `package.json` ou `tool.*` em `pyproject.toml`).
- Se o projeto ainda não tiver linter ou suite de testes configurada, indicar explicitamente essa lacuna no resumo final em vez de a omitir.

### 2. Executar e corrigir erros ou avisos

1. Executar os comandos detetados no terminal pela ordem: **build/compilação → linter/análise estática → testes**.
2. Se existir qualquer erro de compilação, teste falhado ou aviso relevante nas alterações feitas:
   - Diagnosticar a causa raiz (nunca silenciar erros nem apagar testes para forçar sucesso);
   - Corrigir o código (pedir confirmação prévia se a correção exigir alterar mais de 3 ficheiros em simultâneo, conforme `AGENTS.md`);
   - **Reexecutar toda a verificação** até que todos os comandos passem sem erros.
3. Não declarar a etapa como concluída enquanto alguma verificação estiver a falhar.

### 3. Atualizar `RUBRIC_CHECKLIST.md`

- Abrir `RUBRIC_CHECKLIST.md` na raiz do repositório.
- Alterar de `- [ ]` para `- [x]` **apenas** os itens totalmente implementados e confirmados pelos testes/verificações desta etapa.
- Manter intactos os restantes itens pendentes. Se um requisito foi apenas parcialmente implementado, mantê-lo como `- [ ]`.

### 4. Criar commit local na branch da etapa

- Se o projeto estiver num repositório Git e existirem alterações desta etapa:
  1. Verificar a branch atual (`git branch --show-current`). Se estiver em `main`/`master`, criar e mudar primeiro para uma branch dedicada (`feat/<nome>`, `fix/<nome>`, `refactor/<nome>` ou `docs/<nome>`).
  2. Inspecionar `git status` e fazer `git add` apenas dos ficheiros relevantes da etapa e de `RUBRIC_CHECKLIST.md` (**nunca** incluir `.env`, segredos ou ficheiros temporários).
  3. Criar um commit local em Inglês usando Conventional Commits (ex.: `feat: ...`, `fix: ...`, `test: ...`, `refactor: ...`).
  4. **Nunca** executar `git push` nem `gh pr create` automaticamente; aguardar confirmação explícita do utilizador.

### 5. Apresentar resumo e propor Pull Request

Fechar a etapa com um resumo objetivo contendo:

- **Ficheiros alterados:** lista breve dos ficheiros criados ou modificados.
- **Verificações executadas:** comandos corridos e resultado concreto (ex.: build OK, 0 erros de lint, `14/14` testes passados).
- **Progresso na rubrica:** itens marcados como `[x]` em `RUBRIC_CHECKLIST.md` (ou indicação de que nenhum item completo foi fechado nesta etapa).
- **Branch e commit local:** nome da branch, hash curto e mensagem do commit criado.
- **Proposta de PR:** título sugerido (em Inglês) e pergunta explícita ao utilizador se pretende fazer `git push -u origin <branch>` e abrir o Pull Request para `main` (`gh pr create --base main`, incluindo resumo, testes e itens da rubrica). Só executar após confirmação.
