"""L1 — wake-word gate ("Hey Jarvis"), ported unchanged from jarvis.py's
`_wait_for_wakeword()`/`run_wakeword_listener()`. LiveKit's own turn
detection only runs once we're already in a room; deciding *when* to join
a room in the first place still needs this always-on local listener, so it
stays outside the LiveKit pipeline rather than becoming a LiveKit plugin.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd

log = logging.getLogger("jarvis.providers.audio.wakeword")

try:
    import openwakeword
    from openwakeword.model import Model as WakeWordModel
except ImportError:  # pragma: no cover - optional dependency
    openwakeword = None
    WakeWordModel = None

CHANNELS = 1
WAKEWORD_SAMPLE_RATE = 16000
WAKEWORD_BLOCK_SAMPLES = 1280  # 80ms at 16kHz, openWakeWord's expected chunk size
WAKEWORD_MODEL_NAME = "hey_jarvis_v0.1.onnx"
WAKEWORD_THRESHOLD = 0.5
WAKEWORD_CHIME = Path("/System/Library/Sounds/Pop.aiff")


def load_model() -> "WakeWordModel | None":
    if WakeWordModel is None:
        log.warning("openwakeword not installed; wake-word detection disabled.")
        return None
    model_path = (
        Path(openwakeword.__file__).resolve().parent
        / "resources"
        / "models"
        / WAKEWORD_MODEL_NAME
    )
    if not model_path.is_file():
        log.warning("Wake-word model not found at %s; wake-word detection disabled.", model_path)
        return None
    return WakeWordModel(wakeword_models=[str(model_path)], inference_framework="onnx")


def wakeword_key(model: "WakeWordModel") -> str:
    return next(iter(model.models.keys()))


def wait_for_wakeword(
    stream: sd.InputStream,
    model: "WakeWordModel",
    key: str,
    shutdown_event: threading.Event,
    debug: bool = False,
) -> bool:
    """Blocks until 'Hey Jarvis' is detected. Returns False on shutdown."""
    model.reset()
    while not shutdown_event.is_set():
        block, overflowed = stream.read(WAKEWORD_BLOCK_SAMPLES)
        if overflowed:
            log.warning("Wake-word input overflow.")
        scores = model.predict(block.reshape(-1))
        score = scores.get(key, 0.0)
        if debug and score > 0.05:
            log.info("wakeword score=%.2f", score)
        if score >= WAKEWORD_THRESHOLD:
            model.reset()
            return True
    return False


def play_chime() -> None:
    if WAKEWORD_CHIME.is_file():
        import subprocess

        subprocess.run(["afplay", str(WAKEWORD_CHIME)], check=False)
