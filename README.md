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

Checks:

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests scripts
```

Avaliação com o golden set (chama o modelo de verdade, uns US$ 0,02 por rodada, ou 0,04 com --juiz):

```bash
uv run python scripts/eval_sugestao.py --verbose
```

Avaliação só da extração (campos esperados por mensagem, uns US$ 0,003):

```bash
uv run python scripts/eval_extracao.py
```

### Eval no CI

O workflow [`ci.yml`](.github/workflows/ci.yml) tem dois jobs:

- `checks` (todo push na `main` e todo PR): ruff, mypy e pytest. Não usa segredo nem chama API.
- `eval` (só manual, em *Actions → CI → Run workflow*): sobe o Postgres como service container, ingere `data/docs/`, roda `eval_sugestao.py --juiz` e falha abaixo dos limiares (padrão: `passou >= 38` e `fiel >= 36` de 42; dá para mudar ao disparar). A rodada salva vai como artifact `eval-run`. Custa uns US$ 0,04.

Para ligar: em *Settings → Secrets and variables → Actions*, crie o secret `ANTHROPIC_API_KEY`. Sem ele, o job para logo no começo com uma mensagem dizendo isso.

Os mesmos limiares funcionam local:

```bash
uv run python scripts/eval_sugestao.py --juiz --min-passou 38 --min-fiel 36
```

## Convenção de nomes

- **Domínio em português**: o que um atendente ou um analista de política reconheceria. Por exemplo `regras`, `Decisao`, `Fatos`, `ExtracaoCaso`, `contestacao`, `cartao`, `sugestao`, `juiz`, `golden`, `montar_prompt_juiz`, `PedidoSugestao`.
- **Infraestrutura e conceitos de LLM em inglês**, quando o nome em inglês é o estabelecido: `Tool`, `ToolCall`, `run_tool`, `ChatProvider`, `complete_structured`, `EmbeddingProvider`, `Retriever`, `max_similarity`, `Settings`, `get_today`, e `store`/`search`/`chunk` na camada de banco.
- **Uma língua por identificador.** Prefixo e sufixo seguem a língua da palavra principal: `montar_prompt_juiz` e não `build_juiz_prompt`; `PedidoSugestao` e não `SugestaoRequest`.
- **Empréstimos que o português técnico usa sem traduzir valem nos dois lados**: prompt, system, token, cache, eval, golden, run, mock, PII. Por isso `EXTRACAO_SYSTEM` e `eval_sugestao.py` estão certos.
- **Variáveis de ambiente e campos do `Settings`**: `<COMPONENTE>_<nome>`. O componente (`LLM_`, `RAG_`, `JUIZ_`) funciona como namespace, e o nome segue a regra acima (`RAG_REGRAS`, `RAG_TOOLS`). Um parâmetro da API mantém o nome da API (`JUIZ_MAX_TOKENS`, `LLM_EFFORT`).
- Comentários, docstrings, logs e mensagens de erro ficam em português.

## Andamento e decisões

- Roadmap e progresso: [`TODO.md`](TODO.md)
- Decisões de arquitetura: [`docs/adr/`](docs/adr/)
