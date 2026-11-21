from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    aws_region: str = "us-east-1"
    bedrock_chat_model_id: str = ""  # definir via .env (ID do console do Bedrock)
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    database_url: str = "postgresql://copiloto:copiloto@localhost:5432/copiloto"


@lru_cache
def get_settings() -> Settings:
    return Settings()
