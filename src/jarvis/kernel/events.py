"""L0 — process-wide state signal consumed by the FastAPI dashboard.

Deliberately tiny: a single current-state string (mirrors today's
`_jarvis_state` / `_set_state()` globals in jarvis.py) plus the shutdown
event every long-running loop (wakeword listener, double-clap listener,
LiveKit worker) polls to exit cleanly.
"""

from __future__ import annotations

import threading

shutdown_event = threading.Event()

_state_lock = threading.Lock()
_state = "idle"  # idle | listening | thinking | speaking


def set_state(state: str) -> None:
    global _state
    with _state_lock:
        _state = state


def get_state() -> str:
    with _state_lock:
        return _state
