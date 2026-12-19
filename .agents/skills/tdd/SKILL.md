---
name: tdd
description: >-
  Implementa funcionalidades ou correções seguindo Test-Driven Development
  (ciclo red → green → refactor) por fatias verticais, escrevendo um teste a
  falhar antes de cada incremento de código. Ativar quando o utilizador pedir
  para usar TDD ou desenvolver lógica/funcionalidades testáveis passo a passo;
  NÃO ativar para tarefas apenas de documentação, configuração ou análise de
  enunciado.
---

# Test-Driven Development (TDD)

Constrói funcionalidades e correções em fatias verticais pequenas: **um teste a falhar → implementação mínima → refatorização opcional → próximo comportamento**.

## Regra Fundamental

- **Nunca trabalhar em fatias horizontais:** não escrever todos os testes de uma vez nem escrever toda a implementação antes dos testes.
- **Testar comportamento, não implementação interna:** validar entradas, saídas, efeitos observáveis e erros pela interface pública, evitando acoplamento frágil a detalhes privados.

## Ciclo por Fatia Vertical

### 1. Planear as fatias de comportamento

1. Garantir que o requisito está aprovado em `RUBRIC_CHECKLIST.md` e que o trabalho está numa branch dedicada (`feat/<nome>` ou `fix/<nome>`, nunca `main`/`master`), conforme `AGENTS.md`.
2. Decompor o requisito numa pequena lista ordenada de comportamentos observáveis:
   - Caso base simples (caminho feliz);
   - Validação de inputs inválidos e tratamento de erros;
   - Casos-limite e interações adicionais.

### 2. Red — Escrever um único teste a falhar

1. Escrever **apenas 1 teste** para o próximo comportamento da lista.
2. Executar o comando de testes e confirmar que falha **pelo motivo esperado** (comportamento ainda ausente ou incorreto, não erro de sintaxe ou configuração partida).

### 3. Green — Escrever o código mínimo para passar

1. Implementar apenas o código necessário para fazer o teste atual passar — sem antecipar requisitos futuros nem adicionar abstrações especulativas.
2. Executar a suite de testes e confirmar que o novo teste e todos os anteriores passam.

### 4. Refactor — Limpar com segurança

1. Com todos os testes a verde, eliminar duplicação ou melhorar legibilidade apenas no código tocado (respeitar o limite de 3 ficheiros de `AGENTS.md` antes de alterações amplas).
2. Reexecutar os testes após qualquer refatorização.
3. Repetir os passos 2–4 até concluir todos os comportamentos do requisito.

## Fecho da Funcionalidade

Ao concluir o último ciclo da funcionalidade ou marco, executar a skill `verify-before-done` para validar build, linter, suite completa de testes e atualizar `RUBRIC_CHECKLIST.md`.
