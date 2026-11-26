# ADR 0003: API da Anthropic enquanto o Bedrock está bloqueado

- Status: aceito
- Data: 2026-11-26
- Altera: [ADR 0002](0002-bedrock-desde-o-inicio.md), só na parte do provedor de LLM e embeddings

## Contexto
A conta AWS recebeu "Error 002: Access to Bedrock models is not allowed for this account". O chamado de liberação está aberto desde 2026-11-21, sem resposta. Sem LLM, a Fase 1 (RAG) não anda. O projeto é de estudo e precisa custar o mínimo possível.

## Decisão
- **Chat via API da Anthropic direto**, com o SDK oficial `anthropic`, atrás de um `ChatProvider` (`typing.Protocol`) em `src/copiloto/llm.py`. O resto do código depende só do `Protocol`.
- **Modelo `claude-haiku-5-5`**: US$ 0,10 por MTok de entrada e US$ 0,50 de saída para prompts até 100 mil tokens (página oficial de preços, 2026-11-26). `max_tokens` 512 e `effort` `low` por padrão, configuráveis no `.env`.
- **Embeddings locais com `fastembed`**, atrás de um `EmbeddingProvider`, porque a Anthropic não tem API de embeddings e o Titan também está bloqueado.
- **Controle de gasto**: créditos pré-pagos mínimos, recarga automática desligada, limite mensal no Console e workspace próprio para a chave. Tokens e custo logados em toda chamada.
- A chave fica em `ANTHROPIC_API_KEY` no `.env` (nunca versionado), lida como `SecretStr` no `Settings` e passada explicitamente ao cliente.

## Consequências
- A Fase 1 segue sem depender da AWS; o desenvolvimento local precisa de rede e da chave.
- Quando o Bedrock liberar, entra um `BedrockChat` com a mesma interface, e a escolha vira configuração. Vale comparar custo e qualidade dos dois com o golden set da Fase 2.
- Trocar o modelo de embedding depois (por exemplo para o Titan) exige recriar a coluna do pgvector e reingerir os documentos.
- Prompt caching só entra quando houver um system prompt fixo com mais de 512 tokens.
