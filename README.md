# Copiloto de Atendimento

Projeto de estudo: um copiloto de IA para o **atendente humano** de um banco fictício (o "Banco Exemplo", com 6 políticas de cartão em [`data/docs/`](data/docs/)). O atendente cola a mensagem do cliente e recebe uma sugestão de resposta com as fontes citadas, os pontos que ainda precisa confirmar e avisos. Quem responde ao cliente continua sendo o atendente.

A ideia central: **o LLM entende, o código decide**. O modelo lê a mensagem e redige a resposta, mas prazos, valores e situações de sistema são calculados em Python, com testes, e entram no prompt como fatos que a resposta não pode contradizer.

## O que acontece numa sugestão

Ingestão (uma vez): as políticas são quebradas por seção, viram embeddings locais com `fastembed` e vão para o Postgres com pgvector.

A cada `POST /sugestao` ([`rag.py`](src/copiloto/rag.py), função `sugerir`):

1. **Mascara dados pessoais** (cartão, CPF, CVV, telefone, e-mail) em código, antes de qualquer chamada ao modelo ou log.
2. **Extrai os dados do caso**: o LLM devolve um JSON com tipo de caso, data, valor, motivo etc. Se precisar, consulta os sistemas mock via tool calling (contestação pelo protocolo, cartão pelo final).
3. **Regras em código decidem** prazos, valores e o próximo passo a partir desses dados ([`regras.py`](src/copiloto/regras.py)). Se falta um dado, a regra diz o que perguntar ao cliente, em vez de chutar.
4. **Busca híbrida** nas políticas: vetor + full-text do Postgres, combinados com RRF (peso 0,5 no texto).
5. **Gera a sugestão**: o LLM recebe os trechos numerados e os fatos decididos e responde em JSON, citando as fontes com `[n]`. Pergunta fora do escopo recebe uma resposta padrão, sem essa chamada.
6. **Confere em código**: se a resposta contradiz um fato decidido, ou abre com "Sim"/"Não" enquanto ainda há algo a confirmar, gera de novo uma vez; se insistir, sai com um aviso.
7. **O atendente revisa** e decide o que enviar.

O LLM hoje é o Claude Haiku 5.5 pela API da Anthropic, atrás de uma interface trocável em [`llm.py`](src/copiloto/llm.py); o plano é usar o AWS Bedrock quando a conta for liberada ([ADR 0003](docs/adr/0003-anthropic-api-enquanto-bedrock-bloqueado.md)).

## Como a qualidade é medida

- **Golden set** ([`data/eval/golden.jsonl`](data/eval/golden.jsonl)): casos com o que a resposta precisa conter e a fonte esperada.
- **LLM como juiz**: confere frase a frase se a resposta é fiel às fontes e dá gravidade a cada problema (grave ou leve); "fiel" quer dizer nenhum problema grave.
- Evals separados para a busca (sem LLM, de graça) e para a extração.
- Toda mudança de prompt ou parâmetro é medida antes de virar padrão, e as decisões ficam nos [ADRs](docs/adr/).

## Stack

Python 3.12, uv, FastAPI, Pydantic, Postgres + pgvector, fastembed, API da Anthropic (Bedrock depois), pytest, ruff, mypy e AWS CDK em Python ([`infra/`](infra/)).

Hoje roda local. A versão na AWS (us-east-1) está sendo montada aos poucos: ingestão por S3 → Lambda → RDS com pgvector já foi testada, e a API vai para o ECS Fargate. Diagrama em [`docs/arquitetura/`](docs/arquitetura/copiloto-aws-fase3.svg).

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
