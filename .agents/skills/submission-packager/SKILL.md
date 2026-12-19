---
name: submission-packager
description: >-
  Audita o repositório contra RUBRIC_CHECKLIST.md, verifica ficheiros temporários,
  código de debug e segredos/.gitignore, e cria ou atualiza um README.md limpo
  para entrega. Ativar quando o utilizador pedir para preparar a entrega final ou
  fazer revisão pré-submissão; NÃO ativar durante desenvolvimento normal.
---

# Submission Packager

Executa a auditoria final do projeto académico antes da entrega para evitar perdas de nota por requisitos omissos, lixo no repositório ou documentação incompleta.

## Passos Obrigatórios

### 1. Auditar conformidade com `RUBRIC_CHECKLIST.md`

1. Ler `RUBRIC_CHECKLIST.md` integralmente.
2. Listar todos os itens ainda por concluir (`- [ ]`) e classificar cada um como **crítico/obrigatório** ou **opcional/bónus**.
3. Para os itens marcados como `- [x]`, confirmar que os ficheiros, funcionalidades ou testes correspondentes existem de facto no repositório.
4. Se houve alterações desde a última verificação, correr os comandos de build, linter e testes do projeto para confirmar que o estado atual está verde.

### 2. Verificar higiene do repositório, debug e segurança

Executar verificações concretas no repositório:

- **Ficheiros temporários e artefactos:** inspecionar `git status` e a árvore de diretórios para detetar lixo ou ficheiros não desejados (`__pycache__/`, `.pytest_cache/`, `.DS_Store`, `*.log`, `*.tmp`, `*.bak`, artefactos de build ou dependências versionadas indevidamente).
- **Código de debug esquecido:** pesquisar no código-fonte por instruções temporárias de diagnóstico (`print(`, `console.log(`, `debugger`, `pdb`, `breakpoint(`, `System.out.println` de debug, blocos comentados extensos, `TODO`/`FIXME` críticos). Distinguir output legítimo da aplicação de debug temporário antes de remover.
- **Segredos e `.gitignore`:**
  - Pesquisar por credenciais hardcoded (chaves API, passwords, tokens, URLs com segredos).
  - Confirmar que `.env` (e ficheiros locais equivalentes) consta no `.gitignore` e não está rastreado pelo Git (`git ls-files`).
  - Se o projeto usa variáveis de ambiente, confirmar que existe um `.env.example` atualizado e sem valores sensíveis.
- **Ficheiros herdados do template:** confirmar com o utilizador se `AGENTS.md`, `.agents/` e `RUBRIC_CHECKLIST.md` devem permanecer no repositório ou ser excluídos da entrega final.
- Reportar todos os problemas encontrados. Se a limpeza exigir modificar ou apagar mais de 3 ficheiros em simultâneo, apresentar o plano curto e pedir confirmação ao utilizador antes de aplicar (conforme `AGENTS.md`).

### 3. Criar ou atualizar `README.md`

Criar ou atualizar o `README.md` na raiz do repositório (substituindo integralmente o `README.md` inicial do template, se presente) com informação concisa, exata e reproduzível a partir de um clone limpo:

1. **Descrição e Arquitetura:** objetivo do projeto e organização das pastas/módulos principais.
2. **Pré-requisitos:** versões exatas de linguagem, runtime, gestor de pacotes ou serviços externos necessários.
3. **Configuração e Instalação:** comandos exatos para instalar dependências e configurar variáveis de ambiente (usando `.env.example`, se aplicável).
4. **Como Executar:** comandos exatos para arrancar/correr a aplicação do zero.
5. **Como Testar e Validar:** comandos exatos de testes e linter verificados no repositório atual.

Garantir que nenhum comando documentado no `README.md` está desatualizado ou inventado.

### 4. Fechar o ciclo Git e apresentar relatório pré-submissão

1. Verificar que todas as feature branches concluídas já foram integradas em `main`/`master`; aplicar as limpezas finais e o `README.md` numa branch dedicada (`docs/submission`), criar o commit local em Inglês e propor `git push` + Pull Request para `main` (só executar após confirmação).
2. Concluir com um veredito claro contendo:

- **Cobertura da rubrica:** número de itens concluídos vs. total (`X/Y`) e lista explícita de quaisquer requisitos em falta.
- **Higiene e segurança:** problemas encontrados e respetivo estado (corrigidos ou pendentes de ação).
- **Documentação:** confirmação de `README.md` criado/atualizado.
- **Veredito final:** `Pronto para submissão` (zero bloqueios) ou `Ação necessária antes da submissão` (com lista exata do que falta resolver).
