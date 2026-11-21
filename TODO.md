# TODO

Roadmap de estudo, uma fase por vez. Cada fase termina com algo demonstrável e, quando houver decisão, um ADR em [`docs/adr/`](docs/adr/).

## Fase 0: Python + AWS
- [ ] Um endpoint novo com pydantic de entrada/saída e testes
- [x] Conta AWS: MFA no root, Budget com alertas, Cost Anomaly Detection
- [x] IAM Identity Center + AWS CLI via SSO (profile `copiloto`, us-east-1)
- [ ] Liberação do Bedrock pelo suporte (case aberto) e primeira chamada `converse` funcionando

## Fase 1: RAG com Bedrock e banco local
- [ ] Docs de exemplo em `data/docs/` (políticas públicas, por exemplo regras de contestação e termos de cartão, ou docs sintéticos; **nada de dados reais**)
- [ ] `EmbeddingProvider` e `ChatProvider` como `typing.Protocol`, com implementação Bedrock e uma fake para testes
- [ ] Ler `AWS_PROFILE` no `Settings` e usar em `boto3.Session(profile_name=...)`: o pydantic-settings lê o `.env`, mas não exporta para o ambiente, então o boto3 não vê essa variável sozinho
- [ ] Ingestão: parse → chunking (testar tamanho e overlap) → embeddings no Bedrock → pgvector
- [ ] Modelar tabela de chunks + índice (HNSW vs IVFFlat: anotar num ADR)
- [ ] `POST /sugestao`: busca top-k → prompt com contexto → resposta **com citações**
- [ ] Busca híbrida (vetor + full-text do Postgres) e comparar
- [ ] Python idiomático: async, typing estrito, pydantic, DI do FastAPI, pytest com fixtures
- [ ] Logar tokens e custo desde a primeira chamada

## Fase 2: Agente, tools e evals
- [ ] Tool calling via Bedrock Converse API com sistemas mock (`consultar_contestacao`, `consultar_cartao`)
- [ ] Padrão "LLM extrai, regras decidem": a tool retorna dado estruturado e uma regra determinística decide
- [ ] Guardrails próprios: mascarar PII, recusar fora de escopo
- [ ] Golden set (~30 casos) + métricas: recall@k do retrieval, fidelidade e relevância (LLM-as-judge)
- [ ] Evals no CI com limiar mínimo (golden set completo em job manual, para controlar custo)
- [ ] (Opcional) Qdrant no Docker comparado ao pgvector com o golden set

## Fase 3: AWS de verdade
- [ ] CDK (Python): VPC sem NAT Gateway, RDS, ECS Fargate, API Gateway, DynamoDB
- [ ] Estado da conversa no DynamoDB (modelagem PK/SK, TTL)
- [ ] Evento `atendimento.encerrado` → EventBridge → SQS (+DLQ) → Lambda de resumo/classificação
- [ ] Ingestão via S3 event → Lambda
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
