"""L1 — picks the active LLM backend from settings.api_backend."""

from __future__ import annotations

from jarvis.kernel.settings import settings
from jarvis.providers.llm.base import LLMProvider

_instance: LLMProvider | None = None


def get_llm_provider() -> LLMProvider:
    global _instance
    if _instance is not None:
        return _instance

    backend = settings.api_backend.strip().lower()
    if backend == "claude":
        from jarvis.providers.llm.claude_provider import ClaudeProvider

        _instance = ClaudeProvider()
    elif backend == "openai":
        from jarvis.providers.llm.openai_provider import OpenAIProvider

        _instance = OpenAIProvider()
    elif backend == "mistral":
        from jarvis.providers.llm.mistral_provider import MistralProvider

        _instance = MistralProvider()
    elif backend == "ollama":
        from jarvis.providers.llm.ollama_provider import OllamaProvider

        _instance = OllamaProvider()
    else:
        raise ValueError(f"Unknown API_BACKEND={backend!r} (expected claude|openai|mistral|ollama)")
    return _instance
