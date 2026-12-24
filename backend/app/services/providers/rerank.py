# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Jina AI and Cohere cloud reranker provider implementations."""

from app.config import get_settings
from app.services.providers.base import RerankProvider, RerankResult
from app.services.providers.http_pool import get_http_client


class JinaRerankProvider(RerankProvider):
    """Jina AI Reranker REST API provider."""

    BASE_URL = "https://api.jina.ai/v1/rerank"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int = 5,
    ) -> list[RerankResult]:
        if not documents:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }
        client = get_http_client()
        resp = await client.post(self.BASE_URL, headers=headers, json=payload, timeout=30.0)
        resp.raise_for_status()
        results = resp.json()["results"]
        return [
            RerankResult(index=item["index"], score=item["relevance_score"])
            for item in results
        ]


class CohereRerankProvider(RerankProvider):
    """Cohere Rerank v2 REST API provider."""

    BASE_URL = "https://api.cohere.com/v2/rerank"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int = 5,
    ) -> list[RerankResult]:
        if not documents:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }
        client = get_http_client()
        resp = await client.post(self.BASE_URL, headers=headers, json=payload, timeout=30.0)
        resp.raise_for_status()
        results = resp.json()["results"]
        return [
            RerankResult(index=item["index"], score=item["relevance_score"])
            for item in results
        ]


def get_rerank_provider() -> RerankProvider:
    """Instantiate the configured cloud reranker provider with backup key/provider fallback."""
    settings = get_settings()
    provider = settings.rerank_provider.lower()
    api_key = settings.rerank_api_key
    model = settings.rerank_model

    if not api_key:
        if provider == "jina" and settings.embedding_api_key.startswith("jina_"):
            api_key = settings.embedding_api_key
        elif provider == "cohere":
            if settings.embedding_provider.lower() == "cohere" and settings.embedding_api_key:
                api_key = settings.embedding_api_key
            elif settings.embedding_api_key.startswith("jina_"):
                provider = "jina"
                api_key = settings.embedding_api_key
                model = "jina-reranker-v2-base-multilingual"

    if provider == "cohere":
        return CohereRerankProvider(api_key=api_key, model=model)
    return JinaRerankProvider(api_key=api_key, model=model)
