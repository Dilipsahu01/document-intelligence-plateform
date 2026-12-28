# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Cloud LLM provider implementations: Gemini, Groq, and Anthropic Claude."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator

from app.config import get_settings
from app.services.providers.base import LLMProvider
from app.services.providers.http_pool import get_http_client

DEFAULT_MODELS: dict[str, dict[str, str]] = {
    "gemini": {
        "main": "gemini-2.5-flash",
        "fast": "gemini-flash-lite-latest",
        "vision": "gemini-2.5-flash",
    },
    "groq": {
        "main": "qwen/qwen3.8-27b",
        "fast": "qwen/qwen3.8-27b",
        "vision": "",
    },
    "anthropic": {
        "main": "claude-sonnet-5-5",
        "fast": "claude-haiku-5-5",
        "vision": "claude-sonnet-5-5",
    },
}


class GroqLLMProvider(LLMProvider):
    """Groq OpenAI-compatible cloud LLM provider."""

    BASE_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, api_key: str, model: str, vision_model: str) -> None:
        self.api_key = api_key
        self.model = model
        self.vision_model = vision_model

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        client = get_http_client()
        for attempt in range(4):
            resp = await client.post(self.BASE_URL, headers=self._headers(), json=payload)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < 3:
                    retry_after = float(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                    await asyncio.sleep(min(retry_after, 15.0))
                    continue
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        raise RuntimeError("Groq LLM request failed after retries.")

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        client = get_http_client()
        async with client.stream(
            "POST", self.BASE_URL, headers=self._headers(), json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                chunk = line[6:].strip()
                if chunk == "[DONE]":
                    break
                parsed = json.loads(chunk)
                delta = parsed["choices"][0].get("delta", {}).get("content")
                if delta:
                    yield delta

    async def extract_image_text(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        prompt: str = "Transcribe all visible text, tables, and chart data accurately.",
    ) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": self.vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                        },
                    ],
                }
            ],
            "temperature": 0.1,
            "max_tokens": 2048,
        }
        client = get_http_client()
        resp = await client.post(self.BASE_URL, headers=self._headers(), json=payload)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]


class GeminiLLMProvider(LLMProvider):
    """Google Gemini REST API provider."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, api_key: str, model: str, vision_model: str) -> None:
        self.api_key = api_key
        self.model = model
        self.vision_model = vision_model

    @staticmethod
    def _to_gemini_contents(messages: list[dict[str, str]]) -> tuple[str | None, list[dict]]:
        system_instruction = None
        contents = []
        for msg in messages:
            if msg["role"] == "system":
                system_instruction = msg["content"]
            else:
                role = "model" if msg["role"] == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        return system_instruction, contents

    @staticmethod
    def _extract_gemini_text(data: dict) -> str:
        """Safely extract text from Gemini generateContent JSON responses."""
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts") or []
        return "".join(part.get("text", "") for part in parts if isinstance(part, dict))

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        target_model = model or self.model
        system_instruction, contents = self._to_gemini_contents(messages)
        gen_config: dict = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if "2.5" in target_model:
            gen_config["thinkingConfig"] = {"thinkingBudget": 256}
            gen_config["maxOutputTokens"] = max_tokens + 256
        payload: dict = {
            "contents": contents,
            "generationConfig": gen_config,
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

        url = f"{self.BASE_URL}/{target_model}:generateContent?key={self.api_key}"
        client = get_http_client()
        for attempt in range(4):
            resp = await client.post(url, json=payload)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < 3:
                    retry_after = float(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                    await asyncio.sleep(min(retry_after, 15.0))
                    continue
            resp.raise_for_status()
            return self._extract_gemini_text(resp.json())
        raise RuntimeError("Gemini LLM request failed after retries.")

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        target_model = model or self.model
        system_instruction, contents = self._to_gemini_contents(messages)
        gen_config: dict = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if "2.5" in target_model:
            gen_config["thinkingConfig"] = {"thinkingBudget": 256}
            gen_config["maxOutputTokens"] = max_tokens + 256
        payload: dict = {
            "contents": contents,
            "generationConfig": gen_config,
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

        url = f"{self.BASE_URL}/{target_model}:streamGenerateContent?alt=sse&key={self.api_key}"
        client = get_http_client()
        async with client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                parsed = json.loads(line[6:].strip())
                parts = (
                    parsed.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                for part in parts:
                    text = part.get("text")
                    if text:
                        yield text

    async def extract_image_text(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        prompt: str = "Transcribe all visible text, tables, and chart data accurately.",
    ) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime_type, "data": b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
        }
        url = f"{self.BASE_URL}/{self.vision_model}:generateContent?key={self.api_key}"
        client = get_http_client()
        for attempt in range(4):
            resp = await client.post(url, json=payload)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < 3:
                    retry_after = float(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                    await asyncio.sleep(min(retry_after, 15.0))
                    continue
            resp.raise_for_status()
            return self._extract_gemini_text(resp.json())
        raise RuntimeError("Gemini Vision request failed after retries.")


class AnthropicLLMProvider(LLMProvider):
    """Anthropic Claude Messages API provider."""

    BASE_URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, vision_model: str) -> None:
        self.api_key = api_key
        self.model = model
        self.vision_model = vision_model

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    @staticmethod
    def _split_system(messages: list[dict[str, str]]) -> tuple[str | None, list[dict]]:
        system_prompt = None
        chat_msgs = []
        for m in messages:
            if m["role"] == "system":
                system_prompt = m["content"]
            else:
                chat_msgs.append({"role": m["role"], "content": m["content"]})
        return system_prompt, chat_msgs

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        system_prompt, chat_msgs = self._split_system(messages)
        payload: dict = {
            "model": model or self.model,
            "messages": chat_msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if system_prompt:
            payload["system"] = system_prompt
        client = get_http_client()
        resp = await client.post(self.BASE_URL, headers=self._headers(), json=payload)
        resp.raise_for_status()
        return resp.json()["content"][0]["text"]

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        system_prompt, chat_msgs = self._split_system(messages)
        payload: dict = {
            "model": model or self.model,
            "messages": chat_msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if system_prompt:
            payload["system"] = system_prompt
        client = get_http_client()
        async with client.stream(
            "POST", self.BASE_URL, headers=self._headers(), json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                parsed = json.loads(line[6:].strip())
                if parsed.get("type") == "content_block_delta":
                    delta = parsed.get("delta", {}).get("text")
                    if delta:
                        yield delta

    async def extract_image_text(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        prompt: str = "Transcribe all visible text, tables, and chart data accurately.",
    ) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": self.vision_model,
            "max_tokens": 2048,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime_type, "data": b64},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        client = get_http_client()
        resp = await client.post(self.BASE_URL, headers=self._headers(), json=payload)
        resp.raise_for_status()
        return resp.json()["content"][0]["text"]


def resolve_provider_key(provider_name: str) -> str:
    """Return the API key for a given provider, falling back to generic LLM_API_KEY."""
    settings = get_settings()
    name = provider_name.lower()
    if name == "gemini":
        return settings.gemini_api_key or (
            settings.llm_api_key if settings.llm_provider.lower() == "gemini" else ""
        )
    if name == "groq":
        return settings.groq_api_key or (
            settings.llm_api_key if settings.llm_provider.lower() == "groq" else ""
        )
    if name == "anthropic":
        return settings.anthropic_api_key or (
            settings.llm_api_key if settings.llm_provider.lower() == "anthropic" else ""
        )
    return ""


def get_provider_status() -> list[dict]:
    """Return configuration status for all supported LLM providers."""
    settings = get_settings()
    default = settings.llm_provider.lower()
    return [
        {
            "id": "gemini",
            "label": "Gemini 2.5 Flash (Default)",
            "configured": bool(resolve_provider_key("gemini")),
            "is_default": default == "gemini",
            "model": DEFAULT_MODELS["gemini"]["main"],
        },
        {
            "id": "groq",
            "label": "Groq (Qwen 3.8 27B)",
            "configured": bool(resolve_provider_key("groq")),
            "is_default": default == "groq",
            "model": DEFAULT_MODELS["groq"]["main"],
        },
        {
            "id": "anthropic",
            "label": "Anthropic Claude",
            "configured": bool(resolve_provider_key("anthropic")),
            "is_default": default == "anthropic",
            "model": DEFAULT_MODELS["anthropic"]["main"],
        },
    ]


def get_fast_model_for_provider(provider_name: str) -> str:
    """Return the fast model name for query rewrite/expansion for the given provider."""
    settings = get_settings()
    name = provider_name.lower()
    if name == settings.llm_provider.lower() and settings.llm_fast_model:
        return settings.llm_fast_model
    return DEFAULT_MODELS.get(name, DEFAULT_MODELS["gemini"])["fast"]


def get_llm_provider(provider_override: str | None = None) -> LLMProvider:
    """Instantiate the requested or default cloud LLM provider, falling back to any configured key."""
    settings = get_settings()
    provider = (provider_override or settings.llm_provider).lower()
    api_key = resolve_provider_key(provider)
    if not api_key and not provider_override:
        for fallback in ("gemini", "groq", "anthropic"):
            fb_key = resolve_provider_key(fallback)
            if fb_key:
                provider = fallback
                api_key = fb_key
                break
    defaults = DEFAULT_MODELS.get(provider, DEFAULT_MODELS["gemini"])

    use_env_models = provider == settings.llm_provider.lower()
    main_model = (settings.llm_model if use_env_models else "") or defaults["main"]
    vision_model = (settings.llm_vision_model if use_env_models else "") or defaults["vision"]

    if provider == "anthropic":
        return AnthropicLLMProvider(api_key=api_key, model=main_model, vision_model=vision_model)
    if provider == "groq":
        return GroqLLMProvider(api_key=api_key, model=main_model, vision_model=vision_model)
    return GeminiLLMProvider(api_key=api_key, model=main_model, vision_model=vision_model)
