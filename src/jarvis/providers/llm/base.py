"""L1 — LLM provider contract. Every backend implements this Protocol so
engine/gateway.py can call whichever one settings.api_backend selects
without knowing the difference."""

from __future__ import annotations

from typing import Protocol


class LLMProvider(Protocol):
    def complete(self, prompt: str) -> str:
        """Send `prompt`, return the reply text (empty string on failure —
        never raises for ordinary failures, callers treat "" as 'no answer')."""
        ...
