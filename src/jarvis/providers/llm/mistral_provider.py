"""L1 — Mistral backend. Requires MISTRAL_API_KEY; import is deferred so the
`mistralai` package only needs to be installed if this backend is selected."""

from __future__ import annotations

import logging

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.llm.mistral")


class MistralProvider:
    def __init__(self) -> None:
        self._client = None

    def _get_client(self):
        if self._client is None:
            from mistralai import Mistral

            self._client = Mistral(api_key=settings.mistral_api_key.get_secret_value())
        return self._client

    def complete(self, prompt: str) -> str:
        if not settings.mistral_api_key.get_secret_value():
            log.warning("Set MISTRAL_API_KEY in the environment to use the mistral backend.")
            return ""
        try:
            client = self._get_client()
            resp = client.chat.complete(
                model=settings.mistral_model,
                messages=[{"role": "user", "content": prompt}],
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning("Mistral completion failed: %s", e)
            return ""
