# ADR 0006: Juiz LLM, guarda-corpos no código e trechos (não políticas inteiras) como contexto

- Status: aceito
- Data: 2026-12-01
- Complementa: [ADR 0004](0004-rag-fase-1.md) e [ADR 0005](0005-busca-hibrida.md)

## Contexto
As checagens por regex deixaram passar uma resposta que abria com "Sim, ainda é possível contestar" e depois dizia que o prazo podia ter passado. Com 14 casos, 1 caso valia 7 pontos percentuais e não dava para separar melhoria de variação. E duas falhas de recuperação (`produto-nao-chegou`, `produto-diferente`) não tinham palavra em comum entre a pergunta e a seção certa.

## Decisões
1. **Juiz LLM de fidelidade** (`juiz.py`): Haiku 5.5, effort `medium`. Lista cada problema com a frase exata, o motivo, o tipo (`sem_suporte`, `contradicao`) e a gravidade (`grave`, `leve`). "Fiel" é calculado no código: nenhum grave. Oferta de ação que a política não prevê conta como `sem_suporte`. Um filtro conservador descarta itens em que o próprio juiz diz que não há problema, e os mostra como `descartado` para auditoria. Sonnet 5.5 fica como segunda opinião (20x o preço).
2. **Golden set com 32 casos**: toda seção de toda política, pares que diferem por um valor, mistura de políticas, instrução injetada e 3 fora do escopo.
3. **Guarda-corpo no código para "Sim,"/"Não,"**: se a resposta abre assim e `confirmar_antes` não está vazio, gera de novo uma vez com uma nota do que corrigir; se insistir, a resposta sai com um aviso em `avisos`. A regra no prompt sozinha falhou em uma de três rodadas.
4. **Promessas de ação vão para `confirmar_antes`**: proibir "vamos verificar" não bastou; o prompt agora diz onde isso deve ir (é tarefa do atendente).
5. **Contexto continua sendo os k=5 trechos** (`RAG_DOCUMENTOS=0`). Reescrita da pergunta e políticas inteiras ficam no código, desligadas, como opções medidas.
6. **`LLM_MAX_TOKENS=2048`**: o raciocínio conta no limite, e respostas foram cortadas no meio do JSON com 512 e com 1024. JSON cortado vira `LLMOutputError` (502 na rota), não 500.

## Medições (2026-12-01)
Ruído do juiz: em 2 repetições na mesma rodada, muda de ideia em 2 ou 3 casos. Diferença de até 2 em "fiel" é ruído.

| busca (29 casos com política) | recuperou | palavras por pergunta |
|---|---|---|
| híbrida, trechos | 27/29 | ~218 |
| + reescrita da pergunta | 26/29 | ~218 |
| + 2 políticas inteiras | 27/29 | ~411 |
| + 3 políticas inteiras | 28/29 | ~492 |

| rodada completa (32 casos) | passou | fiel | custo copiloto + juiz |
|---|---|---|---|
| trechos, prompt anterior (run 011709) | 30/32 | 28/32 | US$ 0,012 + 0,019 |
| 3 políticas + prompt de promessas (run 013558) | 30/31 (1 erro) | 26/31 | US$ 0,014 + 0,022 |

## Por quê
- **Reescrita**: o LLM acrescenta "prazos, documentos necessários, procedimento" em toda pergunta, o que puxa seções erradas, e não tem como adivinhar termos próprios da política ("data prevista de entrega"). Piorou a busca e não resolveu nenhum dos dois casos.
- **Políticas inteiras**: com 3, a busca ganha 1 caso, mas o modelo passa a "costurar" partes que não deveria. No `saque-exterior` afirmou que a tarifa "depende do tipo de cartão", misturando a tabela de anuidade (que varia por cartão) com a de saque (que não varia). Também pensa mais por pergunta (foi o que estourou os 1024 tokens). Um caso de busca não paga um risco de mistura que já apareceu.

## Consequências
- `produto-nao-chegou` e `produto-diferente` ficam como limite conhecido do embedding atual. Próximas apostas: outro modelo de embedding ou tabelas reescritas como frases no chunking.
- O juiz é a régua das próximas mudanças; comparar sempre com repetições (`julgar_run.py --repeticoes 2`) quando a diferença for pequena.
- A versão definitiva do "Sim" é a da Fase 2: o LLM extrai a data e uma regra no código decide se está no prazo.
