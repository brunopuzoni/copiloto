# ADR 0010: Desenho da infra da Fase 3

- Status: aceito; os passos 3.0 a 3.3 foram executados e a stack foi destruída no fim
- Data: 2026-12-03
- Complementa: [ADR 0002](0002-bedrock-desde-o-inicio.md)

## Contexto
Até a Fase 2 tudo roda no Mac: FastAPI, Postgres com pgvector no Docker, fastembed local e a API da Anthropic. A Fase 3 leva cada peça para a AWS. A conta é de estudo e não tem mais os 12 meses grátis, então o que cobra por hora ligado pesa mais do que o uso. O desenho precisa ser barato, subir e cair com um comando e continuar parecido com o que se usa em produção.

## Diagrama
![Arquitetura da Fase 3 na AWS](../arquitetura/copiloto-aws-fase3.svg)

O [`copiloto-aws-fase3.drawio`](../arquitetura/copiloto-aws-fase3.drawio) abre e edita em app.diagrams.net. Para regenerar os dois arquivos (sobrescreve edições manuais), rode na raiz: `uv run python docs/arquitetura/gerar_diagrama.py`.

## Decisões
1. **VPC em 2 AZs, sem NAT Gateway.** Subnets públicas (com rota para a internet) e isoladas (sem rota). S3 e DynamoDB são acessados por gateway endpoints, que são gratuitos. São 2 AZs porque o RDS exige subnets em pelo menos duas.
2. **RDS PostgreSQL `db.t4g.micro`, single-AZ, com pgvector**, nas subnets isoladas. Só aceita conexão na 5432 vinda dos security groups da API e da Lambda de ingestão. `store.py` e os índices continuam iguais.
3. **API no ECS Fargate ARM**, em subnet pública e com IP público, porque ela precisa chamar a API da Anthropic. A entrada é por **API Gateway HTTP API + VPC Link**. O security group da task só aceita tráfego do VPC Link: ter IP público não quer dizer estar aberta.
4. **Lambda de ingestão dentro da VPC**, como imagem Docker com o fastembed e o modelo embutidos. Ela precisa do RDS e do S3, e não da internet.
5. **Lambda de resumo fora da VPC.** Ela precisa da API da Anthropic e não do RDS. Uma Lambda dentro da VPC não tem internet sem NAT, nem em subnet pública.
6. **`ANTHROPIC_API_KEY` no SSM Parameter Store** (`SecureString`, nível padrão, sem custo), lida por role IAM. O CloudFormation não cria `SecureString`, então o parâmetro é criado uma vez pelo CLI e o CDK só o referencia. Assim o valor não passa pelo template.
7. **DynamoDB on-demand** para o estado da conversa.
8. **CDK em Python**, em `infra/`, um projeto uv separado para o `aws-cdk-lib` não entrar na API. O `cdk.json` fixa o profile `copiloto`.
9. **Hábito de `cdk destroy` no fim do dia.** Os recursos de estudo usam `removal_policy=DESTROY`. O bootstrap fica.

## Custo estimado (us-east-1)
Preços do plano da fase, levantados em 2026-12-03. São estimativas, não valores de fatura.

| recurso | por hora | 24/7 por mês |
|---|---|---|
| Fargate ARM, 0,25 vCPU + 0,5 GB | ~US$ 0,0099 | ~US$ 7,20 |
| IPv4 público (1 task) | US$ 0,005 | ~US$ 3,65 |
| RDS `db.t4g.micro` single-AZ | ~US$ 0,016 | ~US$ 12 |
| disco do RDS, 20 GB | | ~US$ 2 (a conferir) |

Os 0,5 GB do Fargate são um ponto de partida: o fastembed carrega o modelo na memória e pode pedir mais.

## Alternativas consideradas
- **NAT Gateway**: é o desenho clássico, com a API em subnet privada. Custa ~US$ 33/mês ligado, mais o tráfego, e passaria do custo de todo o resto junto.
- **ALB na frente do Fargate**: também cobra por hora, mesmo sem tráfego. Para uma task só, o API Gateway cobra por requisição e já traz throttling.
- **API toda em Lambda**: custo zero parada, mas o fastembed carrega o modelo em cada cold start, e o atendente espera pela resposta.
- **Terraform**: é mais usado em ambientes com várias nuvens. O CDK deixa a infra na linguagem que o projeto já estuda, gera as policies IAM com `grant_*` e não exige cuidar de um arquivo de state.

## Medições (passos 3.0 e 3.1, 2026-12-03)
- `cdk bootstrap` criou a stack `CDKToolkit`: bucket de assets, repositório ECR, 5 roles e um parâmetro SSM. Nada cobra por hora.
- `copiloto-hello` (S3 → Lambda): deploy em 58 s. Um upload gerou o log da Lambda com 87 ms de init e 2,6 ms de execução, usando 33 MB.
- `cdk destroy` removeu a stack, o bucket (com o arquivo dentro) e o log group da Lambda.

## Passos 3.2 e 3.3: banco e ingestão (stack `copiloto-dados`)
Como a Lambda isolada não alcança o Secrets Manager, o acesso ao RDS se divide em dois:
- **Ingestão e eval entram com token IAM**, como `copiloto_app`. O token é assinado localmente com as credenciais da role, sem chamada de rede, e vale 15 minutos. O usuário só tem `SELECT`, `INSERT` e `DELETE` em `chunks`, e a role só pode gerar token para ele (`rds-db:connect`).
- **Só a Lambda de migração usa a senha mestre.** Ela cria a extensão, a tabela e o `copiloto_app` com `GRANT rds_iam`, e é invocada à mão depois do deploy. A senha chega por dynamic reference do CloudFormation (`{{resolve:secretsmanager:...}}`).
  - **Trade-off:** a senha não aparece no template, mas fica no env da função, legível por quem tem `lambda:GetFunctionConfiguration`. Vale para uma conta de uma pessoa, com banco apagado no fim do dia.
  - **Alternativas:** um interface endpoint do Secrets Manager cobra por hora. Mandar a senha no payload do invoke exigiria lê-la no Mac.
- **SSL com `sslmode=require`:** criptografa, mas não confere o certificado do banco. `verify-full` pediria o bundle de CAs do RDS na imagem. Fica para produção.

A imagem é uma só, e cada função troca o `CMD`. Os handlers ficam em `copiloto.handlers`, e não em `infra/`, para o mypy e os testes do CI os cobrirem. O `.dockerignore` é uma lista do que entra, então o `.env` fica fora. O eval roda o próprio `scripts/eval_busca.py` dentro da VPC, sem cópia da lógica.

**O modelo vem do cache do Mac, e não de um download no build.** A rede deste Mac passa por inspeção TLS corporativa (Netskope), e o container não confia nessa CA. Desligar a verificação ou pôr a CA na imagem seria pior. O cache fica em `infra/.model-cache/` (fora do git), e os arquivos grandes foram conferidos pelo SHA-256 que dá nome a eles. Para recriar:

```bash
mkdir -p infra/.model-cache
cp -R "${TMPDIR}fastembed_cache/models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q" infra/.model-cache/
```

Medições locais (2026-12-03):
- imagem ARM: 1,67 GB pelo `docker image inspect`; sem rede e com disco só leitura, o modelo carrega e gera um vetor em 1,6 s;
- num Postgres descartável, entrando como `copiloto_app`: 29 chunks, e reprocessar os 6 arquivos manteve 29;
- `eval_busca` pelo handler: 33/38 na vetorial e 35/38 na híbrida 0,5, igual ao script local.

Medições na AWS (2026-12-03, Lambdas com 2 GB):

| medida | valor |
|---|---|
| imagem no ECR (comprimida) | 517 MB |
| deploy / destroy da stack | 10 min / 21 min |
| migração, primeira execução | init estourou os 10 s e a execução levou 58 s |
| ingestão a frio (6 Lambdas em paralelo) | 12 a 24 s por arquivo |
| ingestão a quente | 1,0 a 1,5 s por arquivo |
| memória usada | ~1,0 GB de 2 GB |
| chunks | 29; com o reenvio dos 6 arquivos, continua 29 |
| `pgvector` | 0.8.1 no RDS, 0.8.7 no Docker local |

- **O cold start é o motivo de a API não ir para a Lambda.** O init estourou os 10 s em parte das execuções, e aí o Lambda inicializa de novo, dentro da invocação. Para ingestão assíncrona, tudo bem.
- **A busca híbrida depende da ordem de ingestão.** Com as 6 Lambdas gravando em paralelo, a híbrida 0,5 deu 33/38, contra 35/38 local; a vetorial deu 33/38 nos dois. Reenviando os arquivos um a um, na ordem local, o RDS voltou a 35/38 e todas as colunas de acertos ficaram iguais. A explicação provável é o desempate por `id` no `search_text` e no `search_hybrid`, já que o `id` muda com a ordem de gravação. Então parte da vantagem da híbrida no golden set vem da ordem, e não da qualidade. Desempatar por `doc_id` e `chunk_index` deixaria o resultado reproduzível. Falta medir.
- **O destroy demorou por causa das interfaces de rede das Lambdas**, que a AWS libera devagar.

O `cdk diff` por template mostra como recursos cobrados com o tempo só o RDS com o disco e o segredo do Secrets Manager (US$ 0,40 por mês, proporcional). Os dois endpoints são do tipo Gateway, e não há NAT, ALB nem Multi-AZ.

## Consequências
- **Roles criadas pelo CDK são o padrão de permissão.** O `grant_read` gerou leitura só daquele bucket, e o S3 ganhou permissão de invocar só aquela Lambda.
- **O bootstrap usa a policy de execução padrão, `AdministratorAccess`**, para o CloudFormation. É aceitável numa conta de estudo de uma pessoa; num time, seria restrita.
- **O destroy não apaga tudo.** As Lambdas auxiliares do CDK (esvaziar o bucket, ligar a notificação, restringir o security group padrão) criam os próprios log groups, sem expiração. Ficam vazios ou quase, mas sobram a cada deploy.
- **A task da API tem IP público**, então o security group vira a única barreira. Uma regra aberta por engano expõe a API sem passar pelo API Gateway.

## A decidir
- **Passo 3.4, destino do VPC Link.** Sem ALB, o HTTP API precisa encontrar a task pelo Cloud Map, que tem um custo pequeno a conferir.
