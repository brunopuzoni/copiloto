# Imagem das Lambdas que falam com o RDS. O contexto do build é a raiz do repositório.
FROM public.ecr.aws/lambda/python:3.12

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

# Dependências antes do código: mudar um .py não reinstala tudo (cache de camadas).
COPY pyproject.toml uv.lock README.md ./
RUN uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt -q \
    && uv pip install --system --no-cache -r /tmp/requirements.txt

# O modelo vai dentro da imagem: a Lambda na subnet isolada não tem internet.
# Ele é copiado do cache do Mac (veja o ADR 0010), e não baixado no build.
COPY infra/.model-cache /opt/fastembed
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
RUN chmod -R a+rX /opt/fastembed
# Usar só o que já está no disco.
ENV HF_HUB_OFFLINE=1

COPY src/copiloto ./copiloto
COPY scripts/eval_busca.py ./scripts/
COPY data/eval/golden.jsonl ./data/eval/
# A Lambda roda sem root, e alguns arquivos do Mac só o dono consegue ler.
RUN chmod -R a+rX /var/task

# Padrão; o CDK troca o handler de cada função.
CMD ["copiloto.handlers.ingest.handler"]
