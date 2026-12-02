from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_parse_none_str: "null" no .env vira None (para desligar o limiar fora do escopo).
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_parse_none_str="null")

    app_env: str = "local"
    aws_region: str = "us-east-1"
    bedrock_chat_model_id: str = ""  # definir via .env (ID do console do Bedrock)
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    database_url: str = "postgresql://copiloto:copiloto@localhost:5432/copiloto"

    # LLM via API da Anthropic (ADR 0003). A chave vem do .env e nunca vai para o git.
    anthropic_api_key: SecretStr = SecretStr("")
    llm_model: str = "claude-haiku-5-5"
    # O raciocínio do modelo (mesmo com effort low) conta no max_tokens. Respostas
    # saíram cortadas no meio do JSON com 512 e, com 3 políticas inteiras no contexto,
    # com 1024 (2026-12-01). O limite só custa quando é usado: 2048 tokens de saída no
    # Haiku são US$ 0,001.
    llm_max_tokens: int = 2048
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    # Juiz das avaliações (LLM-as-judge). Effort maior que o do copiloto: julgar pede
    # conferir frase a frase, e só roda nas avaliações, então o custo extra é pequeno.
    juiz_model: str = "claude-haiku-5-5"
    juiz_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # 4096: o juiz chegou a 1.960 tokens de saída (raciocínio + lista de problemas) e
    # cortava o JSON em ~1 caso por rodada com 2048 (2026-12-02, ADR 0009). O copiloto
    # ficou em até ~550 e não precisa de mais. O limite só custa quando é usado.
    juiz_max_tokens: int = 4096

    # Embeddings locais com fastembed (ADR 0003). Multilíngue, 384 dimensões, ~220 MB.
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    # Quantos trechos a busca manda para o modelo. Mais trechos: mais chance de achar
    # a seção certa, mas mais tokens de entrada e mais ruído no prompt.
    rag_k: int = 5  # medido com o golden set (ADR 0004)
    # "vetorial": só embeddings. "hibrida": embeddings + full-text do Postgres, com RRF.
    rag_busca: Literal["vetorial", "hibrida"] = "hibrida"  # ADR 0005
    # Na híbrida, quanto a lista de palavras pesa no RRF (a vetorial pesa 1).
    rag_peso_texto: float = 0.5
    # Reescrever a mensagem do cliente nos termos das políticas antes da busca. Custa
    # uma chamada curta a mais por pergunta; fica desligado até o golden set mostrar
    # que vale.
    rag_reescrever: bool = False
    # Parent document retrieval: quantas políticas inteiras mandar ao modelo, escolhidas
    # pelos k trechos da busca. 0 = manda só os trechos. As políticas têm ~250 palavras.
    rag_documentos: int = 0
    # "O LLM extrai, as regras decidem" (ADR 0007): uma chamada curta extrai os dados do
    # caso e regras em código decidem prazos e valores, que entram no prompt como fatos.
    rag_regras: bool = True  # medido com o golden set (ADR 0007)
    # Com as regras: a extração pode consultar os sistemas mock (protocolo, final do
    # cartão) via tool calling (ADR 0008).
    rag_ferramentas: bool = True
    # Pergunta fora do escopo (a extração diz que não é cartão e nenhum trecho passa
    # deste cosseno) recebe a resposta padrão, sem o modelo principal (ADR 0009).
    # None (RAG_LIMIAR_FORA_DO_ESCOPO=null) desliga. 0.65: acima do trecho mais parecido
    # das 3 perguntas fora do escopo do golden (0,614) e uma margem de segurança contra
    # erro de classificação.
    rag_limiar_fora_do_escopo: float | None = 0.65


@lru_cache
def get_settings() -> Settings:
    return Settings()
