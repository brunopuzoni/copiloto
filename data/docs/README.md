# Base de conhecimento de exemplo

Políticas **fictícias** do "Banco Exemplo", escritas só para o estudo de RAG. Prazos, valores e regras foram inventados e não descrevem nenhum banco real. Não use como orientação financeira.

Formato de cada arquivo:

- Um `# título` e um cabeçalho com `id`, `versão` e `vigência`, para a resposta poder citar a fonte.
- Seções `##` curtas, cada uma sobre um assunto. Isso ajuda o chunking por seção.
- Números concretos (prazos, valores, limites), para os evals da Fase 2 conferirem se a resposta usou o documento certo.

| Arquivo | Assunto |
| --- | --- |
| `pol-cart-001-contestacao-compra.md` | Compra no cartão que o cliente não reconhece |
| `pol-cart-002-perda-roubo.md` | Cartão perdido, roubado ou clonado |
| `pol-cart-003-compra-nao-entregue.md` | Produto não entregue ou serviço não prestado |
| `pol-cart-004-estorno-cancelamento.md` | Cancelamento de compra e prazo de estorno |
| `pol-cart-005-limite.md` | Aumento, redução e uso do limite |
| `pol-cart-006-tarifas.md` | Anuidade, segunda via, saque e outras tarifas |
