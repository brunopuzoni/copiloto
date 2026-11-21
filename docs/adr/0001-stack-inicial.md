# ADR 0001: Stack inicial

- Status: aceito
- Data: 2026-11-20

## Contexto
Projeto de estudo focado em Python backend, AWS e GenAI (RAG, tool calling, evals), simulando um copiloto para atendentes humanos.

## Decisão
- **Python 3.12 + FastAPI + pydantic**, gerenciado com **uv**; ruff + mypy strict + pytest.
- **Bedrock** como provedor de LLM e embeddings, chamado via **boto3** direto (Converse API), sem LangChain no início, para entender o que os frameworks abstraem.
- **Postgres + pgvector** como vector store (local no Docker, RDS na AWS) em vez de OpenSearch: mais barato e permite busca híbrida no mesmo banco.
- **AWS CDK em Python** para infra.

## Consequências
- Mais código "na mão" para RAG e tool loop, o que é intencional para aprender.
- Reavaliar frameworks (LangGraph, Bedrock Agents/Knowledge Bases) na Fase 4, comparando com a versão manual.
