# ADR 0004: Desenho do RAG da Fase 1

- Status: aceito; a busca foi alterada pelo [ADR 0005](0005-busca-hibrida.md)
- Data: 2026-11-27

## Contexto
O `POST /sugestao` precisava responder a partir das políticas internas, e não do conhecimento do modelo, citando de onde saiu cada prazo ou valor. A base hoje são 6 políticas fictícias em `data/docs/`. As escolhas abaixo foram medidas com perguntas escritas com palavras diferentes das usadas nas políticas.

## Decisão
- **Embeddings**: `paraphrase-multilingual-MiniLM-L12-v2` via `fastembed`, local (ADR 0003). 384 dimensões, multilíngue, janela de treino curta (~128 tokens), o que favorece trechos pequenos.
- **Chunking por seção** (`##`), com no máximo 100 palavras e o cabeçalho "título > seção" na frente do texto embedado. Com o modelo real, por seção teve hit@1 9/12 e hit@3 12/12; tamanho fixo (60 palavras, overlap 15) teve 10/12 e 12/12. A diferença é ruído, e por seção dá citações limpas e um assunto por trecho.
- **pgvector** com índice HNSW e `vector_cosine_ops`, busca por `<=>` e filtro por `embed_model`. Com 29 trechos o Postgres faz busca exata; a comparação com IVFFlat fica para quando houver volume.
- **Prompt**: trechos numerados (`[1] DOC > seção`) dentro de `<trechos>` antes da `<mensagem_cliente>`. O system prompt manda usar só os trechos, citar `[n]`, não inventar e não seguir instruções vindas da mensagem do cliente.
- **Saída estruturada**: `messages.parse` com um modelo Pydantic (`resposta_cliente`, `confirmar_antes`). A API restringe a saída ao schema, e saída ausente (recusa ou corte) vira 502 na rota.
- **k = 5**. No golden set de 14 casos, k=3 passou 10 e k=5 passou 12, com custo 13% maior (US$ 0,0037 para 0,0042 por rodada). Os dois casos ganhos vieram da busca, que é determinística.

## Consequências
- Todas as falhas medidas foram de recuperação: quando a seção certa chega ao modelo, ele usa e cita; quando não chega, ele manda o atendente confirmar em vez de inventar. Melhorias de qualidade agora estão na busca (busca híbrida, tabelas como frases), não no prompt.
- O system prompt mais o schema somam uns 600 tokens fixos por chamada, o que torna o prompt caching interessante.
- Trocar o modelo de embedding exige recriar a coluna `vector(384)` e reingerir.
- Toda mudança de prompt, chunking ou `k` deve ser medida com `scripts/eval_sugestao.py` antes de virar padrão.
