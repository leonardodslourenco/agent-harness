---
name: handoff
description: >-
  Gera um documento conciso de passagem de contexto para continuar o trabalho
  numa nova conversa ou noutro assistente (ex.: Antigravity para GitHub
  Copilot) sem perder decisões nem estado do projeto. Ativar apenas quando o
  utilizador pedir explicitamente um handoff, resumo de passagem ou mudança
  de sessão/ferramenta; NÃO ativar automaticamente durante trabalho normal.
---

# Session Handoff

Compila um resumo estruturado e verificável para que um agente numa sessão limpa consiga retomar o projeto sem perder contexto nem duplicar trabalho.

## Passos Obrigatórios

### 1. Recolher o estado real do repositório

Antes de escrever o resumo, verificar no repositório:
- Branch ativa, estado face ao remoto e alterações por commitar (`git status -sb`) e últimos commits (`git log -n 5 --oneline`);
- Estado atual de `RUBRIC_CHECKLIST.md` (itens concluídos vs. pendentes, se existir);
- Último resultado conhecido de build, linter e testes (indicar explicitamente se não foi executado recentemente).

Não copiar conteúdo extenso de ficheiros que já estão no repositório — referenciar sempre pelos caminhos relativos e hashes de commit.

### 2. Redigir o documento de handoff

Produzir o resumo em Markdown conciso com esta estrutura:

```markdown
# Handoff — <Nome do Projeto>
*Gerado em: <YYYY-MM-DD HH:MM>*

> Nota para o próximo agente: verificar sempre o estado atual do Git, dos ficheiros e dos testes antes de assumir que nada mudou desde este resumo.

## Objetivo da Próxima Sessão
- <Foco indicado pelo utilizador ou próximo passo imediato>

## Estado Atual
- **Branch / Último commit:** `<branch>` (`<hash>`, estado face ao remoto)
- **Alterações pendentes:** <limpo ou lista curta de ficheiros modificados>
- **Progresso na rubrica:** `X/Y` concluídos em `RUBRIC_CHECKLIST.md`
- **Testes / Build:** <último estado verificado>

## Decisões Já Aprovadas
- <Decisões de arquitetura, stack ou âmbito confirmadas pelo utilizador>

## Tentativas Falhadas ou Caminhos Descartados
- <O que já foi testado e não funcionou, para evitar repetição (ou "Nenhum")>

## Bloqueios ou Questões em Aberto
- <Bugs pendentes, dúvidas ou decisões por fechar (ou "Nenhum")>

## Ponto de Entrada Recomendado
- **Ler primeiro:** `AGENTS.md`, `RUBRIC_CHECKLIST.md`, <ficheiros-chave>
- **Skills sugeridas:** `<nome-da-skill>` (conforme o próximo objetivo)
```

### 3. Segurança e entrega

- **Zero segredos:** remover ou redigir quaisquer chaves API, passwords, tokens ou dados pessoais antes de apresentar o texto.
- Entregar o documento diretamente na resposta em bloco Markdown pronto a copiar para a nova sessão.
- Se o utilizador pedir para guardar num ficheiro, gravar numa diretoria temporária do sistema fora do repositório — **nunca commitar** notas temporárias de handoff no projeto.
