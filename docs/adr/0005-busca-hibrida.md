# ADR 0005: Busca híbrida com peso menor para o texto

- Status: aceito
- Data: 2026-12-01
- Altera: [ADR 0004](0004-rag-fase-1.md), só na parte da busca

## Contexto
Com a busca vetorial e k=5, o golden set passava 12 de 14, e as duas falhas eram de recuperação. Na `isencao-anuidade-gold`, a tabela de anuidade nunca entrava no top 5: embedding de tabela Markdown é fraco, mas as palavras da pergunta ("anuidade", "gold") estão literalmente nela.

## Decisão
- **Full-text do Postgres** numa coluna gerada `tsvector` (configuração `portuguese`, sobre título, seção e conteúdo) com índice GIN. A pergunta vira uma `tsquery` com OU entre os radicais, ranqueada por `ts_rank_cd`.
- **Fusão por Reciprocal Rank Fusion**: cada busca traz 20 candidatos, e cada trecho soma `peso / (60 + posição)` nas listas em que aparece. Só a posição conta, então não é preciso normalizar notas de escalas diferentes.
- **Peso 0,5 para a lista de palavras** (a vetorial pesa 1). Padrão `RAG_BUSCA=hibrida`, `RAG_PESO_TEXTO=0.5`.

## Medições (k=5, 2026-12-01)
| busca | recuperou (12 casos, só busca) | golden set completo (14) |
|---|---|---|
| vetorial | 10/12 | 12/14 |
| híbrida, peso 1 | 10/12 | 12/14 |
| híbrida, peso 0,1 a 0,3 | 10/12 | não rodado |
| híbrida, peso 0,4 a 0,75 | 11/12 | 13/14 (peso 0,5) |

Com peso 1, a busca por palavras resolvia a anuidade mas perdia "Prazo para contestar": em perguntas vagas, palavras comuns como "compra" puxam seções erradas. Com peso entre 0,4 e 0,75 ela só desempata, e acerta a anuidade sem perder nenhum caso. O 0,5 fica no meio desse platô, longe das bordas. Custo da rodada completa: US$ 0,0042, igual ao da vetorial.

## Consequências
- Ajustes de busca agora são medidos primeiro com `scripts/eval_busca.py` (sem LLM, de graça) e só o melhor vai para o `eval_sugestao.py`.
- O ganho é de 1 caso num golden set de 14. É coerente com a causa (termos raros e exatos) e não houve regressão em 4 pesos seguidos, mas a decisão deve ser revista quando o golden set crescer.
- `produto-nao-chegou` continua falhando: pergunta e seção não têm palavra em comum, e nenhuma das duas buscas resolve isso. Reescrita da pergunta e políticas inteiras foram medidas no [ADR 0006](0006-juiz-e-contexto.md).
- A configuração `portuguese` não remove acentos: "cartao" não casa com "cartão". `unaccent` fica como melhoria.
