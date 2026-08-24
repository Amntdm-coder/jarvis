"""L1 — picks the active STT/TTS backend from settings."""

from __future__ import annotations

import logging

from livekit.agents import stt, tts

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.factory")


def get_stt() -> stt.STT:
    backend = settings.voice_stt_backend.strip().lower()
    if backend == "elevenlabs":
        from jarvis.providers.audio.stt_elevenlabs import ElevenLabsSTT

        return ElevenLabsSTT()
    if backend != "whisper_local":
        log.warning("Unknown VOICE_STT_BACKEND=%r, defaulting to whisper_local.", backend)
    from jarvis.providers.audio.stt_whisper_local import WhisperLocalSTT

    return WhisperLocalSTT()


def get_tts() -> tts.TTS:
    backend = settings.voice_tts_backend.strip().lower()
    if backend == "elevenlabs":
        from jarvis.providers.audio.tts_elevenlabs import ElevenLabsTTS

        return ElevenLabsTTS()
    if backend == "say":
        from jarvis.providers.audio.tts_say_fallback import SayFallbackTTS

        return SayFallbackTTS()
    if backend != "piper_local":
        log.warning("Unknown VOICE_TTS_BACKEND=%r, defaulting to piper_local.", backend)
    from jarvis.providers.audio.tts_piper_local import PiperLocalTTS

    return PiperLocalTTS()
