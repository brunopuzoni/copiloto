# ADR 0002: Bedrock desde a Fase 1, infra local até a Fase 3

- Status: aceito; provedor de LLM e embeddings alterado temporariamente pelo [ADR 0003](0003-anthropic-api-enquanto-bedrock-bloqueado.md)
- Data: 2026-11-21

## Contexto
A primeira versão do plano previa LLM e embeddings locais (Ollama) até a Fase 3, para custo zero. Mas o objetivo é ganhar prática com Bedrock, e em volume de estudo ele custa centavos, sem custo fixo.

## Decisão
- LLM e embeddings vêm do **Bedrock desde a Fase 1**, atrás de interfaces (`typing.Protocol`), com uma implementação fake para os testes não gastarem tokens.
- Banco (Postgres + pgvector no Docker), API e filas rodam **local até a Fase 3**, porque é aí que estão os custos fixos (RDS, NAT, ALB, Fargate).
- A conta AWS é preparada na Fase 0: MFA no root, Budget com alertas, Cost Anomaly Detection, IAM Identity Center e CLI via SSO em us-east-1.

## Consequências
- O desenvolvimento local depende de `aws sso login` e de rede.
- O golden set roda em job manual, não a cada push, para controlar o gasto com tokens.
- Ollama fica como opção para trabalhar offline, sem ser o caminho principal.
