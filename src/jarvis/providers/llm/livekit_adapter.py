"""L1/glue — adapts `engine.gateway.run_turn()` to LiveKit Agents' `llm.LLM`
interface, so `VoicePipelineAgent` can use it as its "LLM" step. This is NOT
a real LLM backend: it does no completion itself, it just forwards the
latest user message into our own orchestration choke point (memory recall +
active provider + fact extraction) and reports the reply back as a single
`ChatChunk`. Keeping this thin means every interface (voice, future
text/HTTP) shares identical memory/provider/skill behavior.
"""

from __future__ import annotations

import asyncio
import logging

from livekit.agents import llm as lk_llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

from jarvis.engine.gateway import run_turn

log = logging.getLogger("jarvis.providers.llm.livekit_adapter")


def _last_user_text(chat_ctx: lk_llm.ChatContext) -> str:
    for message in reversed(chat_ctx.messages):
        if message.role != "user":
            continue
        content = message.content
        if isinstance(content, list):
            return " ".join(str(part) for part in content if isinstance(part, str)).strip()
        return str(content or "").strip()
    return ""


class GatewayLLM(lk_llm.LLM):
    """Routes LiveKit's LLM step through `jarvis.engine.gateway.run_turn()`."""

    def chat(
        self,
        *,
        chat_ctx: lk_llm.ChatContext,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        fnc_ctx: lk_llm.function_context.FunctionContext | None = None,
        temperature: float | None = None,
        n: int | None = None,
        parallel_tool_calls: bool | None = None,
        tool_choice=None,
    ) -> "GatewayLLMStream":
        return GatewayLLMStream(
            self,
            chat_ctx=chat_ctx,
            fnc_ctx=fnc_ctx,
            conn_options=conn_options,
        )


class GatewayLLMStream(lk_llm.LLMStream):
    async def _run(self) -> None:
        question = _last_user_text(self._chat_ctx)
        if not question:
            log.warning("No user message found in chat context; skipping turn.")
            return

        turn = await asyncio.to_thread(run_turn, question)

        chunk = lk_llm.ChatChunk(
            request_id="jarvis-gateway",
            choices=[
                lk_llm.Choice(
                    delta=lk_llm.ChoiceDelta(role="assistant", content=turn.reply),
                    index=0,
                )
            ],
        )
        await self._event_ch.send(chunk)
