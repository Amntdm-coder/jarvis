"""L1 — blocking "speak text out loud" helper for everything outside the
LiveKit conversation pipeline (startup briefing, double-clap morning
routine, market alerts): synthesizes via the configured TTS backend (see
factory.get_tts()) and plays it through `afplay`. The LiveKit voice pipeline
(interfaces/voice_agent.py) does NOT use this — VoicePipelineAgent handles
synthesis/playback/barge-in itself over the room's published track.

`speak_market_report()` additionally caches synthesized audio by a hash of
(text, backend, voice identity), ported from jarvis.py's ElevenLabs-specific
report cache but generalized to whichever backend is active — mainly useful
to avoid re-paying for ElevenLabs synthesis if a report is ever replayed.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

from jarvis.kernel.settings import settings
from jarvis.providers.audio.factory import get_tts

log = logging.getLogger("jarvis.providers.audio.playback")

# Serializes all spoken output (market report, voice replies, alerts) so two
# things never talk over each other.
_speech_lock = threading.Lock()


def _frame_to_wav_bytes(frame) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(frame.num_channels)
        wf.setsampwidth(2)
        wf.setframerate(frame.sample_rate)
        wf.writeframes(bytes(frame.data))
    return buf.getvalue()


async def _synthesize_to_wav_bytes(text: str) -> bytes | None:
    tts = get_tts()
    stream = tts.synthesize(text)
    frame = await stream.collect()
    if frame is None or len(frame.data) == 0:
        return None
    return _frame_to_wav_bytes(frame)


def _afplay(path: Path) -> bool:
    try:
        with _speech_lock:
            subprocess.run(["afplay", str(path)], check=True)
        return True
    except (OSError, subprocess.CalledProcessError) as e:
        log.warning("afplay failed: %s", e)
        return False


def play_clap_ack() -> None:
    """Fire-and-forget short system sound played the instant a double clap is
    confirmed, before the (slow: apps, market data, TTS synthesis) routine
    starts. Without this the user has no feedback that the clap registered at
    all, so during live testing they kept clapping again every few seconds —
    each retrigger stacked another full routine and kept the CPU pinned,
    starving wake-word detection for minutes on end. Uses Popen (not
    _afplay's blocking subprocess.run under _speech_lock) so it returns
    immediately and never delays the routine itself."""
    try:
        subprocess.Popen(
            ["afplay", "/System/Library/Sounds/Pop.aiff"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as e:
        log.warning("Could not play clap ack sound: %s", e)


def speak_blocking(text: str) -> None:
    """Synthesizes `text` with the configured TTS backend and plays it, no
    caching — used for voice-conversation-adjacent replies (alerts, etc.).
    Blocks until playback finishes."""
    text = text.strip()
    if not text:
        return

    try:
        wav_bytes = asyncio.run(_synthesize_to_wav_bytes(text))
    except Exception as e:
        log.warning("Speech synthesis failed: %s", e)
        return

    if not wav_bytes:
        log.warning("No audio produced for: %s", text)
        return

    fd, name = tempfile.mkstemp(suffix=".wav")
    import os

    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(wav_bytes)
        _afplay(path)
    finally:
        path.unlink(missing_ok=True)


def _tts_identity() -> str:
    backend = settings.voice_tts_backend.strip().lower()
    if backend == "elevenlabs":
        return f"elevenlabs:{settings.elevenlabs_voice_id}:{settings.elevenlabs_model_id}"
    if backend == "say":
        return f"say:{settings.jarvis_say_voice}"
    return f"piper_local:{settings.piper_voice}"


def _report_cache_dir() -> Path:
    override = settings.report_cache_dir.strip()
    if override:
        return Path(override).expanduser().resolve()
    return settings.cache_dir / "jarvis_report"


def _report_cache_path(text: str) -> Path:
    key = f"{text}|{_tts_identity()}".encode()
    digest = hashlib.sha256(key).hexdigest()[:24]
    return _report_cache_dir() / f"{digest}.wav"


def speak_market_report(text: str) -> None:
    """Like speak_blocking(), but caches synthesized audio by (text, active
    TTS backend/voice) so an identical report doesn't get resynthesized."""
    text = text.strip()
    if not text:
        return

    cache_path = _report_cache_path(text)
    if settings.report_cache_enabled and cache_path.is_file():
        log.info("Playing market report from cache: %s", cache_path)
        if _afplay(cache_path):
            return
        log.warning("Cache playback failed; fetching fresh audio.")

    try:
        wav_bytes = asyncio.run(_synthesize_to_wav_bytes(text))
    except Exception as e:
        log.warning("Speech synthesis failed: %s", e)
        return

    if not wav_bytes:
        log.warning("No audio produced for market report.")
        return

    if settings.report_cache_enabled:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
            tmp.write_bytes(wav_bytes)
            tmp.replace(cache_path)
            log.info("Saved market report audio to cache: %s", cache_path)
        except OSError as e:
            log.warning("Could not save report cache: %s", e)
            _play_from_bytes(wav_bytes)
            return
        _afplay(cache_path)
    else:
        _play_from_bytes(wav_bytes)


def _play_from_bytes(wav_bytes: bytes) -> None:
    fd, name = tempfile.mkstemp(suffix=".wav")
    import os

    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(wav_bytes)
        _afplay(path)
    finally:
        path.unlink(missing_ok=True)
