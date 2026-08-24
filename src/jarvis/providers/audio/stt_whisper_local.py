"""L1 — default STT backend: faster-whisper running fully offline/local.
Non-streaming (`capabilities.streaming=False`); LiveKit's `PipelineAgent`
auto-wraps it with a VAD-driven `StreamAdapter`, so we only need to
implement single-shot recognition.
"""

from __future__ import annotations

import logging

import numpy as np
from livekit.agents import stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions
from livekit.agents.utils import AudioBuffer, combine_frames

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.stt_whisper_local")


def _frame_to_float32(buffer: AudioBuffer) -> tuple[np.ndarray, int]:
    frame = combine_frames(buffer)
    pcm16 = np.frombuffer(frame.data, dtype=np.int16)
    return pcm16.astype(np.float32) / 32768.0, frame.sample_rate


class WhisperLocalSTT(stt.STT):
    def __init__(self) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self._model = None

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            log.info("Loading faster-whisper model %r...", settings.whisper_model_size)
            self._model = WhisperModel(settings.whisper_model_size, device="auto", compute_type="default")
        return self._model

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: str | None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        import asyncio

        audio, sample_rate = _frame_to_float32(buffer)
        if sample_rate != 16000:
            log.warning("Expected 16kHz audio for whisper, got %dHz.", sample_rate)

        def _transcribe() -> str:
            model = self._get_model()
            segments, _info = model.transcribe(audio, language=language or "fr", beam_size=1)
            return " ".join(seg.text.strip() for seg in segments).strip()

        text = await asyncio.to_thread(_transcribe)
        log.info("Whisper transcribed: %r", text)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(language=language or "fr", text=text)],
        )
