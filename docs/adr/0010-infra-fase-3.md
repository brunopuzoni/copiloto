# ADR 0010: Desenho da infra da Fase 3

- Status: aceito; os passos 3.0 e 3.1 foram executados, o resto ainda não foi implantado
- Data: 2026-12-03
- Complementa: [ADR 0002](0002-bedrock-desde-o-inicio.md)

## Contexto
Até a Fase 2 tudo roda no Mac: FastAPI, Postgres com pgvector no Docker, fastembed local e a API da Anthropic. A Fase 3 leva cada peça para a AWS. A conta é de estudo e não tem mais os 12 meses grátis, então o que cobra por hora ligado pesa mais do que o uso. O desenho precisa ser barato, subir e cair com um comando e continuar parecido com o que se usa em produção.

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

## Consequências
- **Roles criadas pelo CDK são o padrão de permissão.** O `grant_read` gerou leitura só daquele bucket, e o S3 ganhou permissão de invocar só aquela Lambda.
- **O bootstrap usa a policy de execução padrão, `AdministratorAccess`**, para o CloudFormation. É aceitável numa conta de estudo de uma pessoa; num time, seria restrita.
- **O destroy não apaga tudo.** As Lambdas auxiliares do CDK (esvaziar o bucket, ligar a notificação) criam os próprios log groups, sem expiração. Ficam vazios ou quase, mas sobram a cada deploy.
- **A task da API tem IP público**, então o security group vira a única barreira. Uma regra aberta por engano expõe a API sem passar pelo API Gateway.

## A decidir
- **Passo 3.2/3.3, senha do RDS na Lambda de ingestão.** O CDK guarda a senha no Secrets Manager, que a Lambda isolada não alcança sem um interface endpoint, e esse cobra por hora. A opção a testar primeiro é a autenticação IAM do RDS, em que o token é assinado localmente.
- **Passo 3.4, destino do VPC Link.** Sem ALB, o HTTP API precisa encontrar a task pelo Cloud Map, que tem um custo pequeno a conferir.
