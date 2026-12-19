---
name: diagnosing-bugs
description: >-
  Conduz um ciclo disciplinado de diagnóstico para bugs difíceis, testes
  intermitentes ou regressões de desempenho: criar reprodução determinística
  que falha, isolar a causa raiz, corrigir e adicionar teste de regressão.
  Ativar quando o utilizador reportar um bug, erro, comportamento inesperado
  ou pedir para fazer debug; NÃO ativar para erros triviais de sintaxe/tipagem
  óbvios nem durante planeamento inicial.
---

# Diagnosing Bugs

Resolve bugs difíceis com evidência reproduzível em vez de tentativas aleatórias.

## Passos Obrigatórios

### 1. Construir uma reprodução determinística (sinal vermelho)

Antes de alterar código de produção, criar um comando único que reproduza o bug de forma fiável:

1. **Preferência por ordem:**
   - Teste automatizado (unitário ou de integração) que falha exatamente no sintoma reportado;
   - Invocação CLI com input mínimo fixo que reproduz o erro;
   - Pedido HTTP ou script mínimo isolado contra o código afetado.
2. **Tornar a reprodução rápida e determinística:**
   - Fixar seeds aleatórias, datas/timestamps e ficheiros de entrada;
   - Em bugs intermitentes, executar em ciclo controlado até obter reprodução consistente.
3. **Sem reprodução, não adivinhar:** se não for possível reproduzir com a informação disponível, parar, listar o que foi tentado e pedir ao utilizador os logs, input mínimo ou passos exatos.
4. **Segurança:** redigir sempre credenciais, tokens ou passwords como `<REDACTED>` antes de mostrar comandos ou logs.

### 2. Isolar a causa raiz

1. Reduzir o caso de reprodução ao mínimo que ainda dispara o erro.
2. Formular **uma hipótese concreta de cada vez** e validá-la com leitura de código, debugger, logs temporários ou `git bisect` (quando se trata de regressão).
3. Evitar alterações especulativas ou silenciar exceções para esconder o sintoma.

### 3. Corrigir e limpar instrumentação

1. Garantir que a correção é feita numa branch dedicada `fix/<descricao>` (nunca diretamente em `main`/`master`, conforme `AGENTS.md`).
2. Aplicar a correção mínima focada na causa raiz (respeitar o limite de 3 ficheiros de `AGENTS.md`; pedir confirmação antes de editar mais de 3 ficheiros em simultâneo).
3. Remover todos os `print`, `console.log`, breakpoints ou scripts temporários usados durante o diagnóstico.

### 4. Validar com teste de regressão, commit local e proposta de PR

1. Confirmar que a reprodução do passo 1 passa agora sem erros e mantê-la integrada na suite de testes do projeto como teste de regressão.
2. Executar a suite de testes e linter relevantes para garantir que não surgiram regressões.
3. Se o projeto for um repositório Git e os testes estiverem a verde, confirmar que está numa branch `fix/<descricao>` (nunca `main`), fazer stage apenas dos ficheiros da correção e do teste (nunca `.env`, segredos ou ficheiros temporários) e criar um commit local em Inglês (`fix: ...`). **Nunca** executar `git push` nem `gh pr create` automaticamente.
4. Apresentar um resumo curto com:
   - **Causa raiz** identificada;
   - **Correção aplicada** (ficheiros alterados, branch e hash do commit local);
   - **Teste de regressão** e resultado da execução;
   - **Proposta de PR:** perguntar se o utilizador pretende fazer `git push -u origin <branch>` e abrir um Pull Request para `main` (`gh pr create --base main`).
