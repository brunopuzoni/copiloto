"""Stack de dados: rede sem NAT, RDS com pgvector e ingestão S3 -> Lambda -> RDS."""

from pathlib import Path

from aws_cdk import CfnOutput, Duration, Environment, RemovalPolicy, Stack
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_notifications as s3n
from constructs import Construct

REPO_ROOT = Path(__file__).parents[2]
DB_NAME = "copiloto"
APP_USER = "copiloto_app"  # o mesmo de copiloto.handlers.rds


class DadosStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        stack_name: str | None = None,
        env: Environment | None = None,
    ) -> None:
        super().__init__(scope, construct_id, stack_name=stack_name, env=env)
        self.vpc = self._create_vpc()
        self.lambda_sg = ec2.SecurityGroup(self, "LambdaSg", vpc=self.vpc)
        self.database = self._create_database()

        migrate = self._create_function("Migrate", "migrate")
        self._allow_master_login(migrate)

        ingest = self._create_function("Ingest", "ingest")
        eval_busca = self._create_function("EvalBusca", "eval_busca")
        for function in (ingest, eval_busca):
            # Permissão rds-db:connect: gerar token e entrar só como este usuário.
            self.database.grant_connect(function, APP_USER)

        bucket = self._create_bucket(ingest)

        CfnOutput(self, "BucketName", value=bucket.bucket_name)
        CfnOutput(self, "MigrateName", value=migrate.function_name)
        CfnOutput(self, "IngestName", value=ingest.function_name)
        CfnOutput(self, "EvalBuscaName", value=eval_busca.function_name)

    def _create_vpc(self) -> ec2.Vpc:
        return ec2.Vpc(
            self,
            "Vpc",
            # AZs fixas, para a rede não mudar se a lista da conta mudar. São 2 porque o
            # RDS exige subnets em pelo menos duas.
            availability_zones=["us-east-1a", "us-east-1b"],
            nat_gateways=0,  # NAT cobra ~US$ 33/mês (ADR 0010)
            subnet_configuration=[
                ec2.SubnetConfiguration(name="publica", subnet_type=ec2.SubnetType.PUBLIC),
                ec2.SubnetConfiguration(
                    name="isolada", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED
                ),
            ],
            # Gateway endpoints são rotas na tabela da subnet, e não cobram.
            gateway_endpoints={
                "S3": ec2.GatewayVpcEndpointOptions(service=ec2.GatewayVpcEndpointAwsService.S3),
                "DynamoDb": ec2.GatewayVpcEndpointOptions(
                    service=ec2.GatewayVpcEndpointAwsService.DYNAMODB
                ),
            },
        )

    def _create_database(self) -> rds.DatabaseInstance:
        database = rds.DatabaseInstance(
            self,
            "Database",
            engine=rds.DatabaseInstanceEngine.postgres(version=rds.PostgresEngineVersion.VER_17_9),
            instance_type=ec2.InstanceType("t4g.micro"),
            vpc=self.vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            publicly_accessible=False,
            multi_az=False,
            allocated_storage=20,
            storage_type=rds.StorageType.GP3,
            storage_encrypted=True,
            database_name=DB_NAME,
            # Gera a senha mestre e guarda no Secrets Manager.
            credentials=rds.Credentials.from_generated_secret("postgres"),
            iam_authentication=True,
            # Ambiente de estudo: o destroy apaga tudo, sem backup nem snapshot final.
            backup_retention=Duration.days(0),
            delete_automated_backups=True,
            deletion_protection=False,
            removal_policy=RemovalPolicy.DESTROY,
        )
        # O banco só aceita 5432 de quem está no security group das Lambdas.
        database.connections.allow_default_port_from(self.lambda_sg)
        return database

    def _create_function(self, construct_id: str, module: str) -> lambda_.DockerImageFunction:
        """Todas usam a mesma imagem; só muda o handler."""
        return lambda_.DockerImageFunction(
            self,
            construct_id,
            code=lambda_.DockerImageCode.from_image_asset(
                str(REPO_ROOT),
                file="infra/lambdas/ingestao/Dockerfile",
                platform=ecr_assets.Platform.LINUX_ARM64,
                cmd=[f"copiloto.handlers.{module}.handler"],
            ),
            architecture=lambda_.Architecture.ARM_64,
            memory_size=2048,  # a CPU cresce com a memória, e o embedding usa CPU
            timeout=Duration.minutes(3),
            vpc=self.vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            security_groups=[self.lambda_sg],
            environment={
                "DB_HOST": self.database.db_instance_endpoint_address,
                "DB_PORT": self.database.db_instance_endpoint_port,
                "DB_NAME": DB_NAME,
            },
            log_group=logs.LogGroup(
                self,
                f"{construct_id}Logs",
                retention=logs.RetentionDays.ONE_WEEK,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )

    def _allow_master_login(self, migrate: lambda_.Function) -> None:
        # A Lambda isolada não alcança o Secrets Manager. unsafe_unwrap grava no template
        # só a referência {{resolve:secretsmanager:...}}; o CloudFormation a troca pela
        # senha no deploy. Trade-off no ADR 0010: a senha fica no env desta Lambda.
        secret = self.database.secret
        assert secret is not None
        password = secret.secret_value_from_json("password").unsafe_unwrap()
        migrate.add_environment("DB_MASTER_USER", "postgres")
        migrate.add_environment("DB_MASTER_PASSWORD", password)

    def _create_bucket(self, ingest: lambda_.Function) -> s3.Bucket:
        bucket = s3.Bucket(
            self,
            "DocsBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        bucket.grant_read(ingest)
        bucket.add_event_notification(
            s3.EventType.OBJECT_CREATED,
            s3n.LambdaDestination(ingest),
            s3.NotificationKeyFilter(suffix=".md"),
        )
        return bucket
