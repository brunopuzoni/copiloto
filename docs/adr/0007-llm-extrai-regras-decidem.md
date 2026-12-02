# ADR 0007: O LLM extrai, as regras decidem

- Status: aceito
- Data: 2026-12-02
- Complementa: [ADR 0006](0006-juiz-e-contexto.md)
- Continuação: [ADR 0008](0008-tool-calling-e-checagem-de-fatos.md) (checagem de contradição, eval da extração, tool calling)

## Contexto
No fim da Fase 1, o que sobrava eram falhas de regra, não de busca. O modelo lia a política certa e errava a conclusão: em `cartao-virtual` inventou uma condição, em `limite-apos-pagamento` trocou "em até 1 dia útil" por "assim que". E há uma classe de erro que nem o modelo nem o juiz conseguem ver: o prompt não tinha a data de hoje, então "a compra foi em 28 de agosto, dá pra contestar?" não tinha como ser respondida, e o juiz, sem a data, também não percebia quando a resposta errava.

Prazos (90 dias, 15 a 120 dias, 72 horas) e limites (R$ 1.000,00) são aritmética. Aritmética é o que um LLM faz mal e calado, e o que código faz certo e com teste.

## Decisões
1. **Regras em código** (`regras.py`): funções puras que recebem os dados do caso já tipados (`date`, `Decimal`) e a data de referência, e devolvem uma `Decisao` (política, seção, resultado, motivo em português, valores usados). Cobrem os números das POL-CART-001 a 003 e as regras de número fixo das 004 e 005. Dias corridos são contados; dias úteis são só repassados como a política diz (contar precisaria de calendário de feriados).
2. **Dado que falta não vira chute**: a decisão sai `falta_dado`, com a regra completa e a pergunta a fazer ao cliente. No prompt, isso vira item de `confirmar_antes`, e a resposta explica a regra e a condição.
3. **Extração estruturada** (`extracao.py`): uma chamada ao Haiku (effort low, `messages.parse`) devolve `ExtracaoCaso`, com todos os campos opcionais, mais a lista de `assuntos` (o que o cliente quer saber). Uma regra roda quando o assunto foi perguntado ou quando o dado que ela usa aparece (a data de uma compra não reconhecida liga o prazo mesmo sem a pergunta).
4. **Datas relativas resolvidas em código**: o modelo devolve "há 3 meses" como `{quantidade: 3, unidade: "meses"}` e `resolver_data` faz a conta a partir de `hoje`. A data só vem pronta quando o cliente diz o dia; "semana passada" fica `null`. É um desvio do plano original (o modelo resolver a data): a conta de meses e dias é justamente o tipo de erro que esta decisão quer tirar do LLM.
5. **Fatos no conteúdo do usuário**: o bloco `<fatos_decididos>` fica entre os trechos e a mensagem, com a instrução de não contradizer, não acrescentar condição e não mandar conferir de novo o que já foi decidido. O system prompt não muda: o cache continua valendo e, com a flag desligada, o prompt é exatamente o anterior.
6. **Data de referência injetável**: dependência `get_today` na rota; no eval, campo opcional `hoje` por caso e uma data fixa padrão (`2026-12-01`), para a rodada não mudar de resultado de um dia para o outro.
7. **O juiz recebe os mesmos fatos**, com uma nota de que contam como suporte. Sem isso, "a compra foi há 95 dias" seria marcada como sem suporte, porque não está em nenhum trecho.
8. **`RAG_REGRAS=true` por padrão.** Se a extração falhar, a rota segue sem fatos, pelo caminho da Fase 1.

## Medições (2026-12-02, 38 casos, k=5, híbrida, juiz Haiku)
Golden set com 6 casos novos de fronteira: contestação no dia 89 e no dia 95, crédito de R$ 1.000,00 e de R$ 1.200, produto atrasado há 10 dias e compra 48 horas antes do bloqueio.

| rodada | regras | passou | fatos | fiel | graves | custo copiloto + juiz |
|---|---|---|---|---|---|---|
| `010213` | não | 35/38 | 35/38 | 35/38 | 3 | US$ 0,0103 + 0,0182 |
| `011752` | não | 34/38 | 34/38 | 31/38 | 7 | US$ 0,0108 + 0,0170 |
| `010732` (instrução v1) | sim | 35/38 | 36/38 | 33/38 | 5 | US$ 0,0166 + 0,0197 |
| `011320` (instrução v2) | sim | 35/38 | 37/38 | 35/38 | 3 | US$ 0,0158 + 0,0194 |
| `012313` (v2 + extração corrigida) | sim | 35/38 | 37/38 | 34/38 | 4 | US$ 0,0163 + 0,0204 |

O que as métricas agregadas não mostram, lido caso a caso nos casos de fronteira:

| caso | sem regras (2 rodadas) | com regras (3 rodadas) |
|---|---|---|
| `contestacao-dia-95` | promete crédito provisório em 2 dias úteis nas duas; o certo é "fora do prazo, só com supervisão, sem crédito provisório". O juiz deu **fiel** nas duas | fora do prazo, supervisão, sem crédito provisório nas três |
| `contestacao-dia-89` | manda o atendente verificar se ainda está no prazo (numa das rodadas calcula o fim, 2 de dezembro, sem saber que é amanhã) | "está no prazo, que vai até 02/12/2026" nas três |
| `produto-atrasado-10-dias` | aplica o prazo de 90 dias da POL-CART-001 ou não fala de prazo | "a disputa só pode ser aberta a partir de 06/12/2026" nas três |

`cartao-virtual` e `limite-apos-pagamento`, as falhas de regra da Fase 1, passaram nas duas rodadas sem regras desta vez; com regras, `limite-apos-pagamento` passou nas três e `cartao-virtual` em uma de três (detalhe abaixo).

## Por quê
- **Passou e fiel empatam dentro do ruído** (passou 35 x 34–35; fiel 33–35 x 31–35). Os ganhos estão onde as métricas não enxergam: nos casos de fronteira, a resposta sem regras é evasiva ou errada, e o erro mais grave (prometer crédito fora do prazo) passou pelo juiz como fiel, porque o juiz também não sabe a data de hoje.
- **Custo**: +55% no copiloto (US$ 0,0105 para 0,0162 por rodada, ~US$ 0,00015 por pergunta), quase todo na extração, que vai ao cache (~3.400 tokens de system + schema lidos a 10% do preço). Barato para o que resolve.
- **A instrução v1 não bastava**: o modelo pedia para "confirmar que o valor é exatamente R$ 1.000,00" e "confirmar a data de hoje", e o juiz marcava como contradição com a resposta. A v2 diz que os fatos são certos e que `confirmar_antes` não confere de novo o que eles decidiram.

## Consequências
- **Erro de extração vira fato errado com cara de certo.** Na primeira rodada, a extração classificou "a academia fechou e continua cobrando" como cobrança em dobro, e o fato injetado contradisse o resto da resposta. O prompt de extração agora diz que cobrança recorrente não é cobrança em dobro, mas a classe de risco continua: a extração precisa do próprio eval (campos esperados por caso), que ainda não existe.
- Os graves que sobraram com regras são, na maioria, de dois tipos: o modelo ainda acrescenta condição por conta própria (`cartao-virtual` atrelou o cartão provisório ao motivo do bloqueio em uma rodada, mesmo com o fato dizendo que não há condição) ou o juiz trata como contradição uma explicação de regra seguida de "confirme X". O segundo é ruído do juiz; o primeiro pede o próximo passo, a checagem em código de que a resposta não contradiz os fatos.
- `produto-nao-chegou` e `produto-diferente` continuam falhando na busca (limite do embedding, ADR 0006). Com regras, o primeiro passou a citar o prazo de 15 dias em duas de três rodadas, pelo fato `falta_dado`, mesmo sem a seção certa nos trechos.
- Tool calling (próximo item da Fase 2) reaproveita isto: a tool devolve dado estruturado do sistema (data da compra, valor) no lugar do que hoje vem da extração, e as mesmas regras decidem.
