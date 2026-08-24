"""View registry + WebSocket connection manager for the `/ws/ui` control
channel. `broadcast_event()` is the only thing other modules (the gateway's
voice-command bridge, future alert-triggered views, ...) need to call —
everything reaches connected browser tabs through it.

`broadcast_event()` is called from arbitrary threads (e.g. `engine.gateway`
runs on a worker thread via `asyncio.to_thread` from the LiveKit voice
loop — see `providers/llm/livekit_adapter.py`), but WebSocket sends must
happen on the event loop that owns the connection (the FastAPI/uvicorn
loop running in `interfaces.api.run()`'s own thread). `set_event_loop()`
captures that loop once at dashboard startup; `broadcast_event()` hops onto
it via `asyncio.run_coroutine_threadsafe`, mirroring the same cross-thread
pattern already used in `interfaces/voice_agent.py` for mic frames.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket

log = logging.getLogger("jarvis.providers.ui.registry")


@dataclass
class ViewMeta:
    id: str
    name: str
    glyph: str
    description: str
    commands: list[str] = field(default_factory=lambda: ["show", "hide"])


_views: dict[str, ViewMeta] = {}
_clients: set[WebSocket] = set()
_loop: asyncio.AbstractEventLoop | None = None


def register_view(meta: ViewMeta) -> None:
    _views[meta.id] = meta


def list_views() -> list[ViewMeta]:
    return list(_views.values())


def set_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


async def connect(ws: WebSocket) -> None:
    await ws.accept()
    _clients.add(ws)


def disconnect(ws: WebSocket) -> None:
    _clients.discard(ws)


async def _broadcast_async(event: dict) -> None:
    dead = []
    for ws in _clients:
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _clients.discard(ws)


def broadcast_event(event: dict) -> None:
    """Fire-and-forget push to every connected browser tab. Safe to call
    from any thread; a no-op (logged) if the dashboard hasn't started its
    event loop yet or has no clients connected."""
    if _loop is None:
        log.warning("broadcast_event(%s) dropped: UI event loop not started yet.", event)
        return
    asyncio.run_coroutine_threadsafe(_broadcast_async(event), _loop)
