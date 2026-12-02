# Copiloto de Atendimento

Projeto de estudo: um copiloto de IA para o **atendente humano**. Ele recebe a mensagem do cliente, busca nas políticas internas (RAG), consulta sistemas via tool calling e sugere uma resposta com as fontes citadas. Quando o atendimento termina, um pipeline assíncrono gera resumo e classificação.

Stack: Python 3.12, FastAPI, Postgres + pgvector, AWS Bedrock, AWS CDK.

## Arquitetura alvo

```
Atendente (React)
   │
API Gateway ──► ECS Fargate (FastAPI)
                  ├─► Bedrock (chat + tool calling)
                  ├─► RDS Postgres + pgvector (base de conhecimento)
                  ├─► DynamoDB (estado da conversa)
                  └─► EventBridge "atendimento.encerrado"
                           └─► SQS (+DLQ) ──► Lambda: resumo/classificação ──► DynamoDB

S3 (upload de docs) ──► Lambda: chunk + embed ──► pgvector
CloudWatch: logs estruturados, métricas (latência, tokens, custo), alarmes
```

## Rodando local

```bash
cp .env.example .env          # e preencha ANTHROPIC_API_KEY
docker compose up -d          # Postgres com pgvector
uv sync
uv run python scripts/ingest.py   # carrega data/docs/ no pgvector
uv run uvicorn copiloto.main:app --reload
```

Pedindo uma sugestão:

```bash
curl -s localhost:8000/sugestao -H 'content-type: application/json' \
  -d '{"mensagem_cliente": "perdi meu cartão, quanto custa outro?"}' | uv run python -m json.tool --no-ensure-ascii
```

Testes e avaliação:

```bash
uv run pytest
uv run python scripts/eval_sugestao.py --juiz --verbose   # chama o modelo de verdade, ~US$ 0,04
```

O CI ([`ci.yml`](.github/workflows/ci.yml)) roda ruff, mypy e pytest a cada push e PR, sem segredo. O eval com juiz é um job manual (*Actions → CI → Run workflow*) que falha abaixo de um limiar. Para ligá-lo, crie o secret `ANTHROPIC_API_KEY` em *Settings → Secrets and variables → Actions*.

## Andamento e decisões

- Roadmap e progresso: [`TODO.md`](TODO.md)
- Decisões de arquitetura: [`docs/adr/`](docs/adr/)
- Guia para agentes de código (mapa do código, comandos, convenções): [`AGENTS.md`](AGENTS.md)
