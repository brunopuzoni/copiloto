# ADR 0008: Tool calling com sistemas mock, checagem de contradição e eval da extração

- Status: aceito
- Data: 2026-12-02
- Complementa: [ADR 0007](0007-llm-extrai-regras-decidem.md)
- Continuação: [ADR 0009](0009-guardrails-em-codigo-e-eval-no-ci.md) (guardrails, JSON cortado, eval no CI)

## Contexto
Com o [ADR 0007](0007-llm-extrai-regras-decidem.md), as regras decidem prazos e valores, mas só com o que o cliente escreve. Ficaram três pontas soltas:
- o modelo às vezes ainda contradiz um fato decidido (`cartao-virtual` atrelou o cartão provisório ao motivo do bloqueio);
- um erro de extração vira fato errado com cara de certo, e só o eval da sugestão via isso, de forma indireta;
- perguntas que dependem de dado do banco ("como está a contestação CT-2026-0412?", "meu cartão final 4821") não tinham de onde tirar a resposta.

## Decisões
1. **Checagem de contradição em código** (`contradicoes.py`). Cada resultado de regra tem padrões, por regex, do que a resposta ao cliente não pode afirmar: crédito provisório fora do prazo, condição no cartão virtual, "já pode abrir a disputa" antes do dia 15, limite liberado "na hora" etc. A checagem é por frase e ignora frases com negação ou com exceção. Se acha uma contradição, gera de novo uma vez com uma nota, como o guarda-corpo do "Sim,"; se o modelo insistir, a resposta sai com um aviso em `avisos`. Não usa LLM: reaplicada às rodadas anteriores, a regex marca as 3 contradições reais e nenhuma resposta fiel.
2. **Eval da extração** (`data/eval/extracao.jsonl` e `scripts/eval_extracao.py`): 16 mensagens com os campos esperados depois da conversão, conferidos campo a campo. Cobrem datas resolvidas, valores com vírgula, "não fui eu", perda x roubo, datas vagas que têm de ficar `null`, instrução injetada e a academia que continua cobrando.
3. **Tool calling com sistemas mock** (`sistemas.py`, `data/mock/`): `consultar_contestacao(protocolo)` e `consultar_cartao(final)`, com entrada e saída em pydantic. O loop fica no `AnthropicChat.complete_structured_with_tools`, atrás do `ChatProvider`, então troca-se por Bedrock Converse sem mexer no resto. Tem limite de 4 chamadas à API por pedido, e tool desconhecida ou entrada inválida volta ao modelo como `is_error`, sem derrubar a requisição. O `FakeChat` executa as tools pedidas, para os testes rodarem sem rede.
4. **Quem chama as tools é a extração, e o resultado vai direto para os `Fatos`**. O modelo decide consultar e o código leva o resultado estruturado da tool para os `Fatos` (`aplicar_consultas`), sem passar pela reescrita do modelo. Dado do sistema vence o que o cliente disse: se o sistema registra perda e o cliente fala em roubo, vale a perda. As regras decidem em cima disso: dias desde a abertura contra os 30 ou 60 dias de resposta, e 2ª via por perda a R$ 15,00.
5. **Protocolo e final do cartão não são campos da extração.** O schema de saída já estava no limite da API: com mais um campo de texto, até obrigatório, a API recusou com "Schema is too complex". E a entrada da tool já carrega esses números. Consequência: sem tools, o sistema não sabe se o cliente deu o protocolo, então a regra "falta o protocolo" só roda quando havia tools (`Fatos.consultou_sistemas`).
6. **`RAG_FERRAMENTAS=true` por padrão**, junto com `RAG_REGRAS`.

## Medições (2026-12-02, k=5, híbrida, regras ligadas, juiz Haiku)
Golden set com 42 casos: os 38 de antes e 4 que precisam de tool (protocolo existente em análise, protocolo inexistente, cartão bloqueado por perda, pergunta de status sem protocolo).

| rodada | tools | casos | passou (38 antigos) | fiel (38 antigos) | 4 de tool: passou / fiel | graves | copiloto + juiz |
|---|---|---|---|---|---|---|---|
| `012313` (ADR 0007, base) | não | 38 | 35 | 34 | n/a | 4 | US$ 0,0163 + 0,0204 |
| `014932` | sim | 41 (1 erro) | 34 de 37 | 33 de 37 | 4 / 4 * | 4 | US$ 0,0188 + 0,0211 |
| `015516` | não | 41 (1 erro) | 35 | 36 | 2 de 3 / 3 de 3 ** | 2 | US$ 0,0172 + 0,0190 |
| `020148` | sim | 42 | 35 | 34 | 4 / 4 * | 4 | US$ 0,0197 + 0,0215 |

\* Reavaliado depois de dois ajustes no golden, que não mudam a resposta: `tool-sem-protocolo` passou a ser "sem política esperada" (a resposta certa só pede o protocolo e não tem o que citar), e a regex de `tool-protocolo-inexistente` passou a aceitar "não encontramos". Como as rodadas foram avaliadas, sem esses ajustes: 3/4 em cada.
\** Nesta rodada, `tool-protocolo-inexistente` pediu o protocolo que o cliente tinha dado: era o bug do item 5, corrigido depois dela.

Os erros (1 por rodada, em casos diferentes) são JSON cortado no limite de tokens. Era o juiz, não o copiloto, corrigido no [ADR 0009](0009-guardrails-em-codigo-e-eval-no-ci.md).

Eval da extração (1 rodada, `20261202-013003`): 16/16 mensagens e 39/39 campos, US$ 0,0028.

Checagem de contradição nas 3 rodadas: 7 respostas geradas de novo (por "Sim," ou por contradição) e nenhuma contradição que sobrou depois disso. `cartao-virtual` foi fiel nas 3 rodadas (antes, 1 de 3).

O que cada tool mudou, lido caso a caso:

| caso | sem tools | com tools |
|---|---|---|
| `tool-protocolo-em-analise` | não tem como saber a data de abertura | "aberta em 10/11/2026, conclusão até 10/12/2026" nas 2 rodadas |
| `tool-protocolo-inexistente` | não tem como saber que o protocolo não existe | "não encontramos o protocolo, confirme o número" |
| `tool-cartao-bloqueado` | explica as duas tarifas e pergunta o motivo | "bloqueado por perda em 28/11, a segunda via custa R$ 15,00" |

## Por quê
- **A régua não muda nos 38 antigos** (passou 35 nas três rodadas completas; fiel 33 a 36). As tools agregam onde o dado está no sistema e não na mensagem, que é exatamente o que os 4 casos novos medem.
- **Custo**: com tools, o copiloto custa ~10% a mais (US$ 0,00042 a 0,00043 por pergunta sem tools, 0,00047 com). A chamada extra só acontece quando o modelo pede uma tool: 3 das 42 mensagens.
- **Regex e não LLM na checagem de contradição**: os casos vistos têm forma fixa ("crédito provisório ... 2 dias úteis", "depende do motivo"), e um juiz a mais em toda resposta dobraria o custo do caminho quente para pegar 1 caso em 40.

## Consequências
- **Ainda não está resolvido:** com o fato "nacional" na mão, o modelo continua acrescentando "se for no exterior, 60 dias" e pede para confirmar o que o sistema já disse. Não chega a ser contradição (o juiz deu leve ou nada), mas é ruído para o atendente. Dá para cobrir com uma checagem nova quando incomodar.
- A checagem de contradição é estreita de propósito: pega só o que já apareceu. Cada falha nova de regra vira um padrão e um teste (`tests/test_contradicoes.py` usa frases reais das rodadas).
- O eval da extração passou 100% na primeira rodada. Isso diz mais sobre o tamanho do conjunto do que sobre a extração: ele cresce a cada erro novo que aparecer na sugestão.
- **Trade-off a revisitar:** para consulta por um número que está na mensagem, o código poderia chamar o sistema direto (extrair o número e consultar), sem depender do modelo decidir. O tool calling compensa quando o modelo precisa escolher qual sistema consultar, em que ordem, ou com que parâmetro derivado. Aqui ele serve para aprender o loop e deixar a interface pronta para o Bedrock Converse.
