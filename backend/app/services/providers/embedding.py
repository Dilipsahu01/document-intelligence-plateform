"""Jina AI and Cohere cloud embedding provider implementations."""

import httpx

from app.config import get_settings
from app.services.providers.base import EmbeddingProvider


class JinaEmbeddingProvider(EmbeddingProvider):
    """Jina AI Embeddings v3 REST API provider."""

    BASE_URL = "https://api.jina.ai/v1/embeddings"

    def __init__(self, api_key: str, model: str, dimensions: int = 1024) -> None:
        self.api_key = api_key
        self.model = model
        self.dimensions = dimensions

    async def embed_texts(
        self,
        texts: list[str],
        *,
        task: str = "retrieval.passage",
    ) -> list[list[float]]:
        if not texts:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "task": task,
            "dimensions": self.dimensions,
            "input": texts,
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(self.BASE_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()["data"]
            data.sort(key=lambda item: item["index"])
            return [item["embedding"] for item in data]


class CohereEmbeddingProvider(EmbeddingProvider):
    """Cohere Embed v3 REST API provider."""

    BASE_URL = "https://api.cohere.com/v2/embed"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def embed_texts(
        self,
        texts: list[str],
        *,
        task: str = "retrieval.passage",
    ) -> list[list[float]]:
        if not texts:
            return []
        input_type = "search_query" if "query" in task else "search_document"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "texts": texts,
            "input_type": input_type,
            "embedding_types": ["float"],
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(self.BASE_URL, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()["embeddings"]["float"]


def get_embedding_provider() -> EmbeddingProvider:
    """Instantiate the configured cloud embedding provider."""
    settings = get_settings()
    if settings.embedding_provider.lower() == "cohere":
        return CohereEmbeddingProvider(
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
        )
    return JinaEmbeddingProvider(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
    )
