"""L1 — opt-in STT backend: ElevenLabs, ported from jarvis.py's
`transcribe()`."""

from __future__ import annotations

import asyncio
import io
import logging
import wave

from livekit.agents import stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions
from livekit.agents.utils import AudioBuffer, combine_frames

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.stt_elevenlabs")


def _frame_to_wav_bytes(buffer: AudioBuffer) -> tuple[bytes, int]:
    frame = combine_frames(buffer)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(frame.num_channels)
        wf.setsampwidth(2)
        wf.setframerate(frame.sample_rate)
        wf.writeframes(bytes(frame.data))
    return buf.getvalue(), frame.sample_rate


class ElevenLabsSTT(stt.STT):
    def __init__(self) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: str | None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        if not settings.elevenlabs_api_key.get_secret_value():
            log.warning("ELEVENLABS_API_KEY not configured; no transcript produced.")
            return stt.SpeechEvent(type=stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[stt.SpeechData(language=language or "fr", text="")])

        wav_bytes, _sample_rate = _frame_to_wav_bytes(buffer)

        def _transcribe() -> str:
            from elevenlabs.client import ElevenLabs

            client = ElevenLabs(api_key=settings.elevenlabs_api_key.get_secret_value())
            result = client.speech_to_text.convert(
                model_id="scribe_v1",
                file=("audio.wav", io.BytesIO(wav_bytes), "audio/wav"),
                file_format="other",
            )
            return (getattr(result, "text", "") or "").strip()

        try:
            text = await asyncio.to_thread(_transcribe)
        except Exception as e:
            log.warning("ElevenLabs speech-to-text failed: %s", e)
            text = ""

        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(language=language or "fr", text=text)],
        )
