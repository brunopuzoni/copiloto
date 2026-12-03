"""Stack de aprendizado: um bucket S3 que chama uma Lambda a cada objeto criado."""

from pathlib import Path

from aws_cdk import CfnOutput, Duration, Environment, RemovalPolicy, Stack
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_notifications as s3n
from constructs import Construct

HELLO_CODE = Path(__file__).parent.parent / "lambdas" / "hello"


class HelloStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        stack_name: str | None = None,
        env: Environment | None = None,
    ) -> None:
        super().__init__(scope, construct_id, stack_name=stack_name, env=env)

        # DESTROY + auto_delete_objects: o `cdk destroy` apaga o bucket mesmo com arquivos.
        # Serve para estudo; um bucket com dados que importam ficaria com RETAIN.
        bucket = s3.Bucket(
            self,
            "DocsBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # Log group explícito: sem ele a Lambda criaria um que nunca expira
        # e que continuaria na conta depois do destroy.
        log_group = logs.LogGroup(
            self,
            "HelloLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )

        function = lambda_.Function(
            self,
            "HelloFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="handler.handler",  # arquivo handler.py, função handler
            code=lambda_.Code.from_asset(str(HELLO_CODE), exclude=["__pycache__"]),
            memory_size=128,
            timeout=Duration.seconds(10),
            log_group=log_group,
        )

        # O handler só loga a chave, mas a Lambda de ingestão vai ler o arquivo:
        # o grant já mostra como o CDK escreve a policy da role de execução.
        bucket.grant_read(function)

        # Liga o evento do bucket à Lambda e dá ao S3 permissão de invocá-la.
        bucket.add_event_notification(
            s3.EventType.OBJECT_CREATED,
            s3n.LambdaDestination(function),
        )

        # Outputs aparecem no fim do deploy e servem para os comandos de teste.
        CfnOutput(self, "BucketName", value=bucket.bucket_name)
        CfnOutput(self, "FunctionName", value=function.function_name)
        CfnOutput(self, "LogGroupName", value=log_group.log_group_name)
