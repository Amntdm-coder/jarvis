"""L1 — Ollama backend: fully local, no API key, talks to a local
`ollama serve` over plain HTTP (no official lightweight SDK exists)."""

from __future__ import annotations

import logging

import httpx

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.llm.ollama")


class OllamaProvider:
    def complete(self, prompt: str) -> str:
        try:
            resp = httpx.post(
                f"{settings.ollama_host}/api/generate",
                json={"model": settings.ollama_model, "prompt": prompt, "stream": False},
                timeout=120,
            )
            resp.raise_for_status()
            return (resp.json().get("response") or "").strip()
        except Exception as e:
            log.warning("Ollama completion failed (is `ollama serve` running?): %s", e)
            return ""
