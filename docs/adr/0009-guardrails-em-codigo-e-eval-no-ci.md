# ADR 0009: Guardrails em código, JSON cortado e eval no CI

- Status: aceito
- Data: 2026-12-02
- Complementa: [ADR 0008](0008-tool-calling-e-checagem-de-fatos.md)

## Contexto
Com regras, checagem de contradição e tools ([ADR 0007](0007-llm-extrai-regras-decidem.md) e [ADR 0008](0008-tool-calling-e-checagem-de-fatos.md)), faltavam três coisas para fechar a Fase 2:
- a mensagem do cliente ia inteira para o modelo, para os logs e para as rodadas salvas, com CPF, número de cartão ou telefone se o cliente escrevesse;
- pergunta fora do escopo (Pix, poupança, consignado) passava pelo caminho inteiro e dependia do modelo para dizer "não é comigo";
- cerca de 1 caso por rodada terminava em JSON cortado, e o eval só rodava à mão.

## Decisões
1. **Mascarar dados pessoais antes de tudo** (`pii.py`), sem LLM. É a primeira coisa que o `sugerir` faz: o que vai para a extração, a busca, o modelo, o juiz e a rodada salva é o texto mascarado. Mascara:
   - cartão de 13 a 19 dígitos, só se passar no Luhn, mantendo o final de 4 dígitos (`[cartão final 4821]`), que a tool `consultar_cartao` e o atendente usam;
   - CPF formatado, e CPF só com dígitos quando os dígitos verificadores batem;
   - CVV só quando vem com rótulo ("cvv 123", "código de segurança: 1234");
   - telefone só com DDD e separador, e e-mail.

   A validação existe para não mascarar um protocolo ou um valor que só parece documento. Onze dígitos colados sem CPF válido ficam como estão, porque podem ser um protocolo. Nome e endereço não são mascarados, porque uma regex erraria demais. O que foi mascarado (só o tipo, nunca o valor) vai em `avisos` e no campo `pii` da rodada.
2. **Fora do escopo respondido em código**, sem o modelo principal. São três condições, e todas precisam valer:
   - a extração classifica como `fora_do_escopo`, um valor novo no `TipoCaso`, separado de `outro`, que continua sendo "cartão, mas sem regra";
   - nenhuma regra decidiu nada e nenhuma tool foi chamada;
   - o trecho mais parecido tem cosseno abaixo de 0,65.

   A resposta é fixa: diz que não é um assunto de cartão e manda o atendente encaminhar. O cosseno é a rede de segurança contra erro de classificação. Os números no golden: as 3 perguntas fora do escopo têm o trecho mais parecido em 0,27, 0,41 e 0,61, e a pergunta de cartão do tipo `outro` mais distante fica em 0,55. Por isso o cosseno sozinho não serviria como filtro, e o tipo sozinho seria frágil. O score híbrido (RRF) não serve de limiar, porque é posição no ranking e não semelhança. `RAG_LIMIAR_FORA_DO_ESCOPO=null` desliga.
3. **JSON cortado era o juiz, não o copiloto.** Medindo os tokens de saída de cada chamada, a sugestão do copiloto nunca passou de ~550 tokens, enquanto o `Veredito` do juiz chegou a 1.960 dos 2.048 permitidos: com muitas frases para julgar, ele estoura e o JSON sai cortado. A correção foi `JUIZ_MAX_TOKENS=4096`, que não muda o custo, porque só se paga o que é gerado. A mensagem de erro agora diz qual schema cortou, para o próximo caso não precisar de instrumentação.
4. **Eval no CI só manual.** O job `eval` do `ci.yml` roda só por `workflow_dispatch` e faz isto:
   - sobe o pgvector como service container e ingere `data/docs/`;
   - roda `eval_sugestao.py --juiz` com `--min-passou 38 --min-fiel 36`, que dá código 1 abaixo do limiar;
   - publica a rodada como artifact.

   O job `checks` continua sem segredo. É manual porque cada rodada custa ~US$ 0,04 e precisa do secret `ANTHROPIC_API_KEY`. A lógica do limiar fica em `copiloto.evals` e tem teste.

## Medições (2026-12-02, 42 casos, k=5, híbrida, regras + tools + guardrails, juiz Haiku)

| rodada | passou | recuperou | citou | fatos | fiel | graves | erros | copiloto + juiz |
|---|---|---|---|---|---|---|---|---|
| `020148` (ADR 0008) | 38 * | 39 | 42 | 39 * | 38 | 4 | 0 | US$ 0,0197 + 0,0215 |
| `021901` (final) | **38** | 39 | 41 | 41 | **41** | 1 | 0 | US$ 0,0191 + 0,0217 |

\* Como a rodada foi avaliada; com o ajuste posterior na regex de `tool-protocolo-inexistente` ([ADR 0008](0008-tool-calling-e-checagem-de-fatos.md)), passou 39 e fatos 40.

- As 3 perguntas fora do escopo receberam a resposta padrão e passaram. Nenhuma pergunta de cartão caiu na trava.
- Eval da extração com 21 mensagens (5 novas: Pix, consignado, saque no crédito, anuidade, assinatura recorrente): 20/21 mensagens e 43/44 campos, com `tipo_caso` 19/19. O erro foi `comprovante_contato_loja` vir `null` em `entrega-dia-5`, variação do modelo. Custo: US$ 0,0035.
- Nenhum JSON cortado na rodada final.

## Por quê
- **Custo**: mascarar e decidir o fora do escopo não fazem chamada a mais, e o fora do escopo até economiza a chamada principal. O copiloto ficou em US$ 0,0191 por rodada contra 0,0197; o JSON cortado foi corrigido sem custo.
- **Regex com validação e não um modelo de NER**: os formatos que importam num banco (cartão, CPF) têm dígito verificador, e é ele que separa dado pessoal de protocolo. Um modelo a mais em toda mensagem custaria latência para pegar justamente o que a regex não pega bem (nome e endereço), que aqui não vai a sistema nenhum.
- **Limiar no CI mais baixo que a rodada**: 38/42 e 36/42 deixam folga para o ruído do juiz, que muda de ideia em ~3 casos entre repetições ([ADR 0006](0006-juiz-e-contexto.md)). O objetivo é pegar regressão, não variação.

## Consequências
- O texto mascarado é o que fica nas rodadas e nos logs. Para depurar um caso real, o dado original não está lá, e isso é de propósito.
- Um CPF que o cliente digita errado, com dígito verificador inválido, não é mascarado. É o custo de não mascarar protocolos.
- O que ainda falha na rodada final:
  - `produto-nao-chegou`, `produto-diferente` e `produto-atrasado-10-dias` não recuperam a seção esperada da POL-CART-003, o mesmo limite do embedding do [ADR 0006](0006-juiz-e-contexto.md);
  - `tool-protocolo-inexistente` não citou nenhum trecho nesta rodada, porque a resposta só pede o número certo;
  - `credito-provisorio-1200` teve 1 grave: um item de `confirmar_antes` separou "prazo da análise" de "prazo da devolução" sem suporte.
- `confirmar_antes` ainda pede para conferir o que o sistema já disse ("confirmar se o bloqueio foi por perda"), um ponto já anotado no [ADR 0008](0008-tool-calling-e-checagem-de-fatos.md).
