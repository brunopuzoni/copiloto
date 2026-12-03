# AGENTS.md

Guia para agentes de código neste repositório. Para humanos, comece pelo [README](README.md).

## O projeto
- Projeto de estudo: copiloto de IA para o **atendente** de um banco fictício ("Banco Exemplo"), não para o cliente.
- `POST /sugestao` recebe a mensagem do cliente, extrai os dados do caso, decide prazos e valores em código, consulta sistemas mock via tool calling, busca nas políticas (RAG híbrido no pgvector) e sugere uma resposta com citações `[n]`.
- LLM: Haiku 5.5 pela API da Anthropic, atrás do `ChatProvider`. O Bedrock entra quando a conta liberar ([ADR 0003](docs/adr/0003-anthropic-api-enquanto-bedrock-bloqueado.md)).
- Qualidade medida com o golden set e um LLM-as-judge.
- Roadmap, fase atual e linha de base vigente: [`TODO.md`](TODO.md). As decisões e os números de cada uma ficam em [`docs/adr/`](docs/adr/).

## Mapa

`src/copiloto/`
- `main.py`: FastAPI, rota `/sugestao`, dependências (`get_chat`, `get_retriever`, `get_tools`, `get_today`) e tradução de erro para 502/503.
- `config.py`: `Settings` (pydantic-settings, lê o `.env`).
- `rag.py`: orquestra o `sugerir` (mascarar PII → extrair → regras → buscar → trava de fora do escopo → gerar → revisar) e define o `Retriever`.
- `extracao.py`: o LLM extrai a `ExtracaoCaso`. As datas relativas são resolvidas em código e o resultado vira `Fatos`.
- `regras.py`: regras de negócio puras (prazos, valores, 2ª via). Recebem `Fatos` e `hoje` e devolvem uma `Decisao`.
- `sistemas.py`: sistemas mock (contestação, cartão), as `Tool`s e o `aplicar_consultas`, que leva o resultado das tools para os `Fatos`.
- `contradicoes.py`: regex que pega uma resposta que contradiz um fato decidido.
- `pii.py`: mascara CPF, cartão, CVV, telefone e e-mail antes de tudo.
- `llm.py`: `ChatProvider`, `AnthropicChat` (saída estruturada, loop de tools, cache), `FakeChat`, custo por chamada.
- `prompts.py`: system prompts da sugestão, da extração e da reescrita.
- `juiz.py`: LLM-as-judge de fidelidade.
- `evals.py`: golden set, checagens determinísticas e limiares do CI.
- `embeddings.py`: `EmbeddingProvider` (fastembed local) e o fake.
- `store.py`: pgvector, com busca vetorial, full-text e híbrida (RRF).
- `handlers/`: entradas das Lambdas (ingestão, migração, eval da busca) e a URL do RDS com token IAM ([ADR 0010](docs/adr/0010-infra-fase-3.md)).
- `chunking.py`: parse das políticas em Markdown e chunking por seção.

`scripts/`
- `ingest.py`: carrega `data/docs/` no pgvector.
- `eval_busca.py`, `eval_extracao.py`, `eval_sugestao.py`: os evals.
- `julgar_run.py`: julga de novo uma rodada salva.
- `search.py`, `compare_chunking.py`, `explore_embeddings.py`, `smoke_llm.py`: exploração e diagnóstico.

`data/`
- `docs/`: políticas fictícias, que são a base do RAG.
- `eval/golden.jsonl`: casos da sugestão.
- `eval/extracao.jsonl`: campos esperados da extração.
- `eval/runs/`: rodadas salvas, fora do git.
- `mock/`: dados dos sistemas mock.

`infra/`: projeto uv separado com a infra AWS em CDK ([ADR 0010](docs/adr/0010-infra-fase-3.md)).
- `app.py`: ponto de entrada. `copiloto_infra/`: os stacks. `lambdas/`: o código das Lambdas. `tests/`: pytest.

`docs/arquitetura/`: diagrama da Fase 3 na AWS (`.drawio` e `.svg`) e o script que gera os dois.

`docs/adr/`: um ADR por decisão. `db/init.sql`: extensão vector. `.github/workflows/ci.yml`: checks e eval manual.

## Comandos

```bash
uv sync
docker compose up -d                  # Postgres + pgvector
uv run python scripts/ingest.py       # depois de mudar data/docs/ ou o chunking
uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy src tests scripts
```

Infra (dentro de `infra/`, depois de `aws sso login --profile copiloto`):

```bash
uv run pytest && uv run ruff check . && uv run mypy .
npx aws-cdk@latest diff --profile copiloto      # sempre antes do deploy: confira se algo cobra por hora
npx aws-cdk@latest deploy HelloStack --profile copiloto
npx aws-cdk@latest destroy HelloStack --profile copiloto
```

Evals:

| comando | custo aproximado |
|---|---|
| `uv run python scripts/eval_busca.py` | grátis (sem LLM; com `--reescrever`, < US$ 0,001) |
| `uv run python scripts/eval_extracao.py` | ~US$ 0,004 |
| `uv run python scripts/eval_sugestao.py --verbose` | ~US$ 0,02 |
| `uv run python scripts/eval_sugestao.py --juiz --verbose` | ~US$ 0,04 |
| `uv run python scripts/julgar_run.py data/eval/runs/ARQUIVO.json --repeticoes 2` | ~US$ 0,02 por repetição |

- Os limiares do CI rodam local com `--min-passou N --min-fiel N`.
- Se os testes de banco forem pulados ou a conexão em `localhost:5432` falhar, o container pode estar de pé sem a porta publicada. Rode `docker compose up -d` (os dados ficam).

## Convenções

**Nomes**
- O domínio fica em português: o que um atendente ou um analista de política reconheceria. Por exemplo `regras`, `Decisao`, `Fatos`, `ExtracaoCaso`, `contestacao`, `cartao`, `sugestao`, `juiz`, `golden`, `montar_prompt_juiz`, `PedidoSugestao`.
- Infraestrutura e conceitos de LLM ficam em inglês quando o nome em inglês é o estabelecido: `Tool`, `ToolCall`, `run_tool`, `ChatProvider`, `complete_structured`, `EmbeddingProvider`, `Retriever`, `max_similarity`, `Settings`, `get_today`, e `store`/`search`/`chunk` na camada de banco.
- Use uma língua por identificador, nunca híbrido. Prefixo e sufixo seguem a língua da palavra principal: `montar_prompt_juiz`, não `build_juiz_prompt`; `PedidoSugestao`, não `SugestaoRequest`.
- Empréstimos que o português técnico usa sem traduzir valem nos dois lados: prompt, system, token, cache, eval, golden, run, mock, PII. Ex.: `EXTRACAO_SYSTEM`, `eval_sugestao.py`.
- Variáveis de ambiente e campos do `Settings` seguem `<COMPONENTE>_<nome>`. O componente (`LLM_`, `RAG_`, `JUIZ_`) é um namespace, e o nome segue as regras acima (`RAG_REGRAS`, `RAG_TOOLS`). Um parâmetro da API mantém o nome da API (`JUIZ_MAX_TOKENS`, `LLM_EFFORT`).

**Texto e git**
- Escreva docs, comentários, docstrings, logs e mensagens de erro em português.
- Commits em inglês, no formato conventional commits (`feat(rag): ...`), com o porquê no corpo. Um commit por item.
- Nunca ponha `Co-Authored-By`, "Generated with" ou qualquer menção a Claude ou IA em commits e PRs.
- Não versione `.env` nem `data/eval/runs/`. Só dê push se pedirem.
- Mypy strict e ruff (linha de 100) passam antes de qualquer commit.

## Regras de trabalho
- **O LLM extrai, as regras decidem.** Prazos, valores e datas ficam só em `regras.py`, com teste de fronteira. Não ponha esses números no prompt e não deixe o modelo fazer conta ([ADR 0007](docs/adr/0007-llm-extrai-regras-decidem.md)). Dado que falta vira `falta_dado`, nunca chute.
- **Meça toda mudança de prompt, busca, regra ou extração** com o eval, contra a linha de base vigente, que fica no topo da fase atual em [`TODO.md`](TODO.md). Registre o resultado no ADR ou no TODO.
- **Ruído do juiz:** uma diferença de até 2 em "fiel" é ruído. Para comparar de verdade, repita a rodada ou use `julgar_run.py --repeticoes`.
- **Testes nunca chamam a API.** Use `FakeChat`, `FakeRetriever` e `FakeEmbeddingProvider`, e troque as dependências com `app.dependency_overrides`.
- **Falha nova vira teste.** Erro de regra vira caso de fronteira em `test_regras.py`. Contradição real vira padrão em `contradicoes.py` com a frase real no teste. Erro de extração vira linha em `extracao.jsonl`.
- **Decisão com trade-off ganha ADR novo** em `docs/adr/`, numerado, com contexto, decisão, medições e consequências.
- O schema de `ExtracaoCaso` está no limite da API ("Schema is too complex"). Antes de adicionar campo, veja o [ADR 0008](docs/adr/0008-tool-calling-e-checagem-de-fatos.md).

## Custo
- A conta tem créditos pré-pagos pequenos, sem recarga automática. O modelo padrão é o Haiku 5.5.
- Não rode eval pago sem necessidade. Prefira `eval_busca.py` (grátis), um teste com `FakeChat` ou reler uma rodada salva.
- O system prompt vai para o cache (`cache_control`). Não ponha conteúdo variável no system, como a data, os fatos ou os trechos: isso vai no conteúdo do usuário.
- Todo custo é logado por chamada (`ChatResult.cost_usd`). Informe o gasto de cada rodada que rodar.
