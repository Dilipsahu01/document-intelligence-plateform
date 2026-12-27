# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the API server and ARQ worker."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "postgresql+asyncpg://docintel:docintel@localhost:5432/docintel"

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_url_2: str = ""

    # Object Storage (S3 / MinIO / R2)
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key_id: str = "minioadmin"
    s3_secret_access_key: str = "minioadmin"
    s3_bucket_name: str = "documents"
    s3_region: str = "us-east-1"

    # Cloud LLM Providers (gemini | groq | anthropic)
    llm_provider: str = "gemini"
    llm_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    anthropic_api_key: str = ""
    llm_model: str = "gemini-2.5-flash"
    llm_fast_model: str = "gemini-flash-lite-latest"
    llm_vision_model: str = "gemini-2.5-flash"
    enable_vision_fallback: bool = True

    # Cloud Embedding Provider
    embedding_provider: str = "jina"
    embedding_api_key: str = ""
    embedding_model: str = "jina-embeddings-v3"
    embedding_dimensions: int = 1024

    # Cloud Reranker Provider
    rerank_provider: str = "jina"
    rerank_api_key: str = ""
    rerank_model: str = "jina-reranker-v2-base-multilingual"
    rerank_confidence_threshold: float = 0.25

    # App & Security
    environment: str = "development"
    cors_origins: str = "http://localhost:3000"
    worker_url: str = "http://localhost:8001"
    worker_secret: str = ""
    rate_limit_requests_per_minute: int = 30
    ip_chat_rate_limit_per_minute: int = 15
    ip_upload_rate_limit_per_hour: int = 5
    max_output_tokens: int = 1024
    max_upload_size_mb: int = 15
    low_memory_mode: bool = True
    access_codes: str = ""
    turnstile_secret_key: str = ""
    port: int = 8001


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


def normalize_redis_dsn(raw: str) -> str:
    """Normalize a Redis DSN, extracting the URL if pasted as a redis-cli command."""
    val = raw.strip().strip('"').strip("'")
    if not val:
        return ""
    if "://" in val and not val.startswith(("redis://", "rediss://")):
        has_tls = "--tls" in val
        for token in val.split():
            if token.startswith(("redis://", "rediss://")):
                val = token
                break
        if has_tls and val.startswith("redis://"):
            val = "rediss://" + val[len("redis://") :]
    return val
