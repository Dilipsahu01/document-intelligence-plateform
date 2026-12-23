# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Abstract provider interfaces for LLM, Embeddings, and Reranking."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(slots=True)
class RerankResult:
    """Single reranked candidate."""

    index: int
    score: float


class LLMProvider(ABC):
    """Abstract cloud LLM provider supporting chat completion, streaming, and vision."""

    @abstractmethod
    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        """Generate a complete response."""

    @abstractmethod
    def stream(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        """Yield text tokens as they stream from the provider."""

    @abstractmethod
    async def extract_image_text(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        prompt: str = "Transcribe all visible text, tables, and chart data accurately.",
    ) -> str:
        """Extract text/data from a complex scan or chart image."""


class EmbeddingProvider(ABC):
    """Abstract cloud embedding provider."""

    @abstractmethod
    async def embed_texts(
        self,
        texts: list[str],
        *,
        task: str = "retrieval.passage",
    ) -> list[list[float]]:
        """Embed a batch of texts into fixed-dimension float vectors."""


class RerankProvider(ABC):
    """Abstract cloud cross-encoder reranking provider."""

    @abstractmethod
    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int = 5,
    ) -> list[RerankResult]:
        """Score and return top_n document indices ordered by relevance."""
