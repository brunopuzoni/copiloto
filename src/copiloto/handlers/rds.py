"""Monta a URL de conexão com o RDS a partir das variáveis de ambiente da Lambda."""

import os
from urllib.parse import quote

import boto3

APP_USER = "copiloto_app"


def build_url(user: str, password: str) -> str:
    # quote: o token IAM e a senha têm caracteres (/, &, =) que quebrariam a URL.
    # sslmode=require: criptografa a conexão, e o token IAM só é aceito com SSL.
    host, port, name = os.environ["DB_HOST"], os.environ["DB_PORT"], os.environ["DB_NAME"]
    return f"postgresql://{user}:{quote(password, safe='')}@{host}:{port}/{name}?sslmode=require"


def iam_url() -> str:
    """URL com token IAM no lugar da senha.

    O token vale 15 minutos e é assinado localmente com as credenciais da role da
    Lambda, sem chamada de rede. Por isso funciona numa subnet sem internet.
    """
    token = boto3.client("rds").generate_db_auth_token(
        DBHostname=os.environ["DB_HOST"],
        Port=int(os.environ["DB_PORT"]),
        DBUsername=APP_USER,
    )
    return build_url(APP_USER, token)
