"""Ponto de entrada do CDK: o CLI roda este arquivo para gerar os templates."""

import os

import aws_cdk as cdk

from copiloto_infra.dados_stack import DadosStack
from copiloto_infra.hello_stack import HelloStack

app = cdk.App()

# O CLI preenche CDK_DEFAULT_ACCOUNT com a conta do profile; a região é sempre a mesma.
env = cdk.Environment(account=os.getenv("CDK_DEFAULT_ACCOUNT"), region="us-east-1")

HelloStack(app, "HelloStack", stack_name="copiloto-hello", env=env)
DadosStack(app, "DadosStack", stack_name="copiloto-dados", env=env)

app.synth()
