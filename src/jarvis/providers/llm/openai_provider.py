"""L1 — OpenAI backend. Requires OPENAI_API_KEY; import is deferred so the
`openai` package only needs to be installed if this backend is selected."""

from __future__ import annotations

import logging

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.llm.openai")


class OpenAIProvider:
    def __init__(self) -> None:
        self._client = None

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=settings.openai_api_key.get_secret_value())
        return self._client

    def complete(self, prompt: str) -> str:
        if not settings.openai_api_key.get_secret_value():
            log.warning("Set OPENAI_API_KEY in the environment to use the openai backend.")
            return ""
        try:
            client = self._get_client()
            resp = client.chat.completions.create(
                model=settings.openai_model,
                messages=[{"role": "user", "content": prompt}],
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning("OpenAI completion failed: %s", e)
            return ""
