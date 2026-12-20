---
name: briefing-analyzer
description: >-
  Analisa um enunciado, PDF ou briefing de projeto académico, extrai todos os
  requisitos e critérios de avaliação para RUBRIC_CHECKLIST.md e lista
  ambiguidades antes de qualquer implementação. Ativar quando o utilizador
  enviar um enunciado, PDF, rubrica ou briefing de projeto; NÃO ativar para
  pedidos simples de correção de bugs, ajustes pontuais ou dúvidas soltas.
---

# Briefing Analyzer

Transforma o enunciado de um projeto académico numa checklist verificável (`RUBRIC_CHECKLIST.md`) e valida todas as decisões em aberto antes de escrever código.

## Passos Obrigatórios

### 1. Extrair requisitos do enunciado

Ler integralmente o enunciado, PDF ou briefing fornecido pelo utilizador (incluindo anexos, exemplos de entrada/saída e tabelas de avaliação) e classificar todos os pontos em:

- **Requisitos Funcionais:** comportamentos, casos de uso, endpoints, comandos ou funcionalidades exigidas.
- **Requisitos Não Funcionais:** desempenho, segurança, tratamento de erros, persistência, usabilidade ou cobertura de testes.
- **Restrições Técnicas:** linguagem, versões exatas, bibliotecas obrigatórias ou proibidas, base de dados, sistema operativo ou arquitetura imposta.
- **Critérios de Avaliação e Entregáveis:** pesos da rubrica, estrutura de submissão, relatório, `README.md`, testes ou demonstração obrigatória.

### 2. Criar ou atualizar `RUBRIC_CHECKLIST.md` na raiz

Criar (ou atualizar, em caso de adenda/revisão do enunciado) `RUBRIC_CHECKLIST.md` na raiz do repositório, na branch `docs/project-setup`, usando itens `- [ ]` agrupados por prioridade ou marco de execução.

Seguir esta estrutura:

```markdown
# Rubric Checklist — <Nome do Projeto>

## Restrições Técnicas
- [ ] <Linguagem/versão, dependências, arquitetura ou regras obrigatórias>

## Marco 1 — Fundação e Requisitos Base (Prioridade Alta)
- [ ] <Requisito funcional essencial> *(Peso/Critério, se indicado)*

## Marco 2 — Funcionalidades Principais (Prioridade Alta/Média)
- [ ] <Requisito funcional>

## Marco 3 — Requisitos Não Funcionais, Testes e Qualidade
- [ ] <Validação de inputs, tratamento de erros, testes, desempenho>

## Marco 4 — Entregáveis e Submissão
- [ ] <README, documentação, limpeza do repositório, formato de entrega>
```

Regras para a checklist:
- Cada item deve ser atómico, concreto e verificável (evitar frases vagas como "bom código").
- Preservar todos os critérios explícitos da rubrica sem omitir penalizações ou bónus relevantes.
- Se `AGENTS.md` ainda tiver campos `[PREENCHER POR PROJETO]` cobertos pelo enunciado, sugerir os valores exatos a preencher.

### 3. Listar ambiguidades e decisões de arquitetura

Apresentar ao utilizador uma lista numerada e concisa com:

- **Ambiguidades ou lacunas do enunciado** (ex.: formatos de erro não definidos, casos-limite omissos, regras de negócio pouco claras).
- **Decisões de arquitetura ou stack** que requerem confirmação (ex.: estrutura de módulos, escolha de framework/BD quando livre, estratégia de testes).
- Para cada decisão, propor a opção recomendada em 1 linha para facilitar a resposta.

### 4. Parar e aguardar aprovação explícita

- **Não criar nem modificar código de aplicação, testes ou ficheiros de configuração do projeto** nesta fase.
- Terminar a resposta pedindo explicitamente ao utilizador para:
  1. Rever e aprovar o `RUBRIC_CHECKLIST.md` (ou indicar correções);
  2. Responder às ambiguidades e decisões listadas.
- Só avançar para o planeamento técnico ou implementação após confirmação explícita do utilizador.
