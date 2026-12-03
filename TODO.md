# TODO

Roadmap de estudo, uma fase por vez. Cada fase termina com algo demonstrável e, quando houver decisão, um ADR em [`docs/adr/`](docs/adr/).

## Fase 0: Python + AWS
- [x] Um endpoint novo com pydantic de entrada/saída e testes (`POST /sugestao`, ainda sem RAG)
- [x] Conta AWS: MFA no root, Budget com alertas, Cost Anomaly Detection
- [x] IAM Identity Center + AWS CLI via SSO (profile `copiloto`, us-east-1)
- [x] CI no GitHub Actions: ruff, mypy e pytest com uv a cada push e PR, sem secrets
- [ ] Liberação do Bedrock pelo suporte (case aberto) e primeira chamada `converse` funcionando
- [x] Conta Anthropic: créditos mínimos, recarga automática desligada, limite mensal e API key do workspace `copiloto` no `.env` ([ADR 0003](docs/adr/0003-anthropic-api-enquanto-bedrock-bloqueado.md))
- [x] Primeira chamada ao `claude-haiku-5-5` via `llm.py`, logando tokens e custo

## Fase 1: RAG com banco local (LLM via Anthropic até o Bedrock liberar)

**Fechada em 2026-12-01.** Linha de base final com 32 casos (run `20261201-014627`, k=5, busca híbrida, trechos): 30/32 passando, 29/32 fiéis pelo juiz, US$ 0,022 por rodada com juiz. Decisões nos ADRs [0004](docs/adr/0004-rag-fase-1.md), [0005](docs/adr/0005-busca-hibrida.md) e [0006](docs/adr/0006-juiz-e-contexto.md). Os itens abertos abaixo ficaram como melhorias, não bloqueiam a Fase 2.

- [x] Docs de exemplo em `data/docs/`: 6 políticas fictícias de cartão do "Banco Exemplo", sem dados reais
- [x] `ChatProvider` como `typing.Protocol`, com `AnthropicChat` e `FakeChat` para testes
- [x] `EmbeddingProvider` como `typing.Protocol`, com embeddings locais (`fastembed`) e fake para testes
- [ ] Implementações Bedrock (chat e embeddings) quando o case for liberado
- [x] `ANTHROPIC_API_KEY` como `SecretStr` no `Settings`, passada explicitamente ao `anthropic.Anthropic(api_key=...)` (mesmo motivo do item abaixo)
- [ ] Ler `AWS_PROFILE` no `Settings` e usar em `boto3.Session(profile_name=...)`: o pydantic-settings lê o `.env`, mas não exporta para o ambiente, então o boto3 não vê essa variável sozinho
- [x] Ingestão: parse → chunking → embeddings (`fastembed` local) → pgvector, idempotente (`scripts/ingest.py`)
- [x] Comparar chunking por seção e tamanho fixo (`scripts/compare_chunking.py`): ficou por seção ([ADR 0004](docs/adr/0004-rag-fase-1.md))
- [x] Tabela `chunks` + índice HNSW (`vector_cosine_ops`), filtrando por `embed_model`
- [ ] Comparar HNSW e IVFFlat de verdade, com volume suficiente para o índice ser usado (hoje, com 29 linhas, a busca é exata)
- [x] `POST /sugestao`: busca top-k → prompt com trechos numerados → resposta **com citações** `[n]` e lista de fontes (`citada` por trecho)
- [x] Saída estruturada (`messages.parse` + Pydantic): `resposta_cliente` separado de `confirmar_antes`; saída inválida vira 502
- [x] `k` configurável (`RAG_K`), padrão 5 escolhido com o golden set: 12/14 contra 10/14 com k=3, custo +13%
- [x] Busca híbrida (vetor + full-text do Postgres, RRF com peso 0,5 no texto): 13/14 contra 12/14 da vetorial ([ADR 0005](docs/adr/0005-busca-hibrida.md))
- [x] Avaliação só da busca, sem LLM (`scripts/eval_busca.py`), para ajustar parâmetros de graça
- [x] Reescrita da pergunta e políticas inteiras no contexto: medidas e desligadas; trechos continuam o padrão ([ADR 0006](docs/adr/0006-juiz-e-contexto.md))
- [ ] `produto-nao-chegou` e `produto-diferente`: pergunta e seção sem palavra em comum. Testar outro modelo de embedding
- [ ] `unaccent` no full-text: hoje "cartao" sem acento não casa com "cartão"
- [x] Não abrir com "sim"/"não" quando a resposta depende de algo a confirmar: regra no prompt e, como o modelo às vezes ignora, checagem no código que gera de novo uma vez e, se insistir, devolve um aviso em `avisos`
- [ ] Tabelas das políticas como frases no chunking (embedding de tabela Markdown é fraco)
- [x] Erros da API da Anthropic na rota: 429, 5xx, 529 e rede viram 503 com Retry-After; chave inválida e sem crédito viram 503 sem Retry-After; JSON cortado vira 502; 400 continua 500 (é bug nosso)
- [x] Prompt caching do system prompt + schema (`cache_control` no system; mínimo de 512 tokens no Haiku 5.5, a reescrita fica abaixo e não entra)
- [ ] Pool de conexões do Postgres (hoje abre uma conexão por pergunta)
- [ ] Python idiomático: async, typing estrito, pydantic, DI do FastAPI, pytest com fixtures
- [x] Logar tokens e custo desde a primeira chamada

## Fase 2: Agente, tools e evals

**Fechada em 2026-12-02.** Linha de base final com 42 casos (run `20261202-021901`, k=5, híbrida, regras + tools + guardrails, juiz Haiku): 38/42 passando, 41/42 fiéis pelo juiz, 0 erros, US$ 0,041 por rodada com juiz (copiloto 0,019 + juiz 0,022). Extração: 43/44 campos em 21 mensagens. Decisões nos ADRs [0007](docs/adr/0007-llm-extrai-regras-decidem.md), [0008](docs/adr/0008-tool-calling-e-checagem-de-fatos.md) e [0009](docs/adr/0009-guardrails-em-codigo-e-eval-no-ci.md). As 4 falhas: 3 de busca na POL-CART-003 (limite do embedding, Fase 1) e 1 citação. Os itens abertos abaixo ficaram como melhorias.

Ponto de partida: as falhas que sobraram na Fase 1 são de regra, não de busca. O modelo lê a política certa e erra a conclusão (`cartao-virtual` inventou condição; `limite-apos-pagamento` trocou "em até 1 dia útil" por "assim que"). Por isso a Fase 2 começa pelo "LLM extrai, regras decidem".

- [x] Extração estruturada da mensagem do cliente (`extracao.py`: Haiku, todos os campos opcionais, datas relativas resolvidas em código) e regras em código para prazos e valores (`regras.py`, funções puras com testes de fronteira; dado que falta vira `falta_dado`, nunca chute). Ligado no `/sugestao` como `<fatos_decididos>` no conteúdo do usuário, `RAG_REGRAS=true` por padrão ([ADR 0007](docs/adr/0007-llm-extrai-regras-decidem.md))
- [x] Medido com 38 casos (32 + 6 de fronteira de prazo e valor): passou 35/38 com regras nas 3 rodadas x 34–35/38 sem; fiel 33–35 x 31–35 (empate no ruído). Nos casos de fronteira, sem regras a resposta promete crédito provisório fora do prazo (e o juiz dá fiel); com regras, acerta prazo, data e crédito nas 3 rodadas. Custo do copiloto +55% (US$ 0,0105 → 0,0162 por rodada)
- [x] Eval da extração (`data/eval/extracao.jsonl`, `scripts/eval_extracao.py`): 16 mensagens, acerto por campo; 39/39 na primeira rodada, US$ 0,003 ([ADR 0008](docs/adr/0008-tool-calling-e-checagem-de-fatos.md))
- [x] Checagem em código de contradição com os fatos (`contradicoes.py`, regex por frase, sem LLM): gera de novo uma vez com nota, depois avisa. `cartao-virtual` fiel em 3/3 rodadas (antes 1/3)
- [x] Tool calling com sistemas mock (`consultar_contestacao`, `consultar_cartao`, dados em `data/mock/`): loop no `AnthropicChat` atrás do `ChatProvider`, limite de 4 chamadas, `FakeChat` com tools nos testes. O resultado estruturado vai direto para os `Fatos` e `regras.py` decide (prazo de resposta 30/60 dias, 2ª via pelo motivo registrado). 42 casos: 38 antigos estáveis (passou 35), 4 de tool 4/4 com tools; copiloto +10% de custo
- [ ] Mesmo loop via Bedrock Converse API quando o case for liberado
- [ ] Checagem de "confirmar o que o sistema já disse" (com contestação nacional, o modelo ainda menciona os 60 dias do exterior)
- [x] Guardrails próprios em código, sem chamada a mais: PII mascarada antes do modelo, dos logs e das rodadas (cartão com Luhn e final visível, CPF com dígito verificador, CVV com rótulo, telefone, e-mail); fora do escopo com resposta padrão sem o modelo principal (tipo `fora_do_escopo` na extração + cosseno < 0,65). Nenhum caso do golden quebrou ([ADR 0009](docs/adr/0009-guardrails-em-codigo-e-eval-no-ci.md))
- [x] JSON cortado (~1 por rodada): era o `Veredito` do juiz, que chegava a 1.960 de 2.048 tokens. `JUIZ_MAX_TOKENS=4096`, sem custo a mais
- [x] Golden set inicial: 14 casos em `data/eval/golden.jsonl` (2 fora do escopo) e checagens determinísticas: seção recuperada, citação e fatos por regex (`scripts/eval_sugestao.py`, resultados em `data/eval/runs/`)
- [x] Golden set com 32 casos (3 fora do escopo, 1 com instrução injetada): com 14, 1 caso = 7 pontos percentuais e o ruído do juiz já mudava 2
- [x] LLM-as-judge de fidelidade (`juiz.py`, `scripts/julgar_run.py`): problemas por frase com gravidade, fiel = nenhum grave. O juiz muda de ideia em ~3/14 casos entre repetições, então diferença de até 2 em "fiel" é ruído
- [ ] Juiz por maioria de 3 repetições, se o ruído atrapalhar as comparações
- [x] Evals no CI com limiar mínimo: job manual (`workflow_dispatch`) com pgvector como service, ingestão no job, `--juiz --min-passou 38 --min-fiel 36` e a rodada como artifact. Falta só o secret `ANTHROPIC_API_KEY` no repositório
- [ ] (Opcional) Qdrant no Docker comparado ao pgvector com o golden set

## Fase 3: AWS de verdade
Desenho e alternativas no [ADR 0010](docs/adr/0010-infra-fase-3.md).

- [x] 3.0 Preparação: projeto CDK em `infra/` (uv próprio), `cdk bootstrap` em us-east-1 e ADR 0010
- [x] 3.1 Primeiro stack (`copiloto-hello`): upload no S3 → Lambda que loga bucket e chave, com deploy, teste e `cdk destroy`
- [x] 3.2 Rede sem NAT + RDS com pgvector e login IAM (`copiloto-dados`): deploy, migração e `cdk destroy`
- [x] 3.3 Ingestão S3 → Lambda (imagem Docker) → RDS: 29 chunks, sem duplicar no reenvio, e `eval_busca` rodando na VPC
- [ ] Desempate da busca por `doc_id` e `chunk_index` em vez de `id`: a híbrida 0,5 vai de 35/38 a 33/38 só por mudar a ordem de ingestão ([ADR 0010](docs/adr/0010-infra-fase-3.md))
- [ ] Rodar o lint e os testes do `infra/` no CI (hoje só o ruff da raiz cobre a pasta)
- [ ] CDK (Python): VPC sem NAT Gateway, RDS, ECS Fargate, API Gateway, DynamoDB
- [ ] Estado da conversa no DynamoDB (modelagem PK/SK, TTL)
- [ ] Evento `atendimento.encerrado` → EventBridge → SQS (+DLQ) → Lambda de resumo/classificação
- [x] Ingestão via S3 event → Lambda
- [ ] Idempotência e retry no consumidor (o que acontece se a Lambda processar 2x?)
- [ ] Bedrock chamado por role IAM, sem access key no código
- [ ] Bedrock Guardrails vs guardrails próprios, medido com o golden set

## Fase 4: Produção
- [ ] Logs estruturados, dashboards e alarmes no CloudWatch
- [ ] Custo e tokens por atendimento como métrica
- [ ] Teste de carga simples (Locust ou k6) e ver onde gargala
- [ ] Front React mínimo (atendente vê sugestão + fontes)
- [ ] Comparar a versão manual com Bedrock Knowledge Bases / LangGraph
- [ ] ADRs com trade-offs e um diagrama final

## Custos (ler antes da Fase 3)
- Lambda, DynamoDB on-demand e SQS têm cota "always free", que vale mesmo em conta antiga.
- NAT Gateway, ALB e RDS ligados 24/7 são o que mais pesa. Use `cdk destroy` no fim do dia.
- Bedrock em volume de estudo custa centavos; mesmo assim, logar tokens desde o início.
- API da Anthropic: pré-pago sem recarga automática e limite mensal no Console. Haiku 5.5 a US$ 0,10 / 0,50 por MTok de entrada/saída (2026-11-26).
