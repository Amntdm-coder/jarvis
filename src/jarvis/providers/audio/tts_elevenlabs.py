"""L1 — opt-in TTS backend: ElevenLabs, ported from jarvis.py's
`_fetch_tts_audio()`. Requests raw PCM output directly (rather than mp3) so
no audio-decoding dependency is needed to build a LiveKit `AudioFrame`.
"""

from __future__ import annotations

import asyncio
import logging

from livekit import rtc
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.tts_elevenlabs")

_SAMPLE_RATE = 24000
_PCM_FORMAT = f"pcm_{_SAMPLE_RATE}"


class ElevenLabsTTS(tts.TTS):
    def __init__(self) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=_SAMPLE_RATE,
            num_channels=1,
        )

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions | None = None,
    ) -> "ElevenLabsChunkedStream":
        return ElevenLabsChunkedStream(
            tts=self, input_text=text, conn_options=conn_options or DEFAULT_API_CONNECT_OPTIONS
        )


class ElevenLabsChunkedStream(tts.ChunkedStream):
    async def _run(self) -> None:
        if not settings.elevenlabs_api_key.get_secret_value() or not settings.elevenlabs_voice_id:
            log.warning("ELEVENLABS_API_KEY/ELEVENLABS_VOICE_ID not configured; no audio produced.")
            return

        def _fetch() -> bytes:
            from elevenlabs.client import ElevenLabs

            client = ElevenLabs(api_key=settings.elevenlabs_api_key.get_secret_value())
            chunks = client.text_to_speech.convert(
                voice_id=settings.elevenlabs_voice_id,
                text=self._input_text,
                model_id=settings.elevenlabs_model_id,
                output_format=_PCM_FORMAT,
            )
            return b"".join(chunks)

        try:
            raw = await asyncio.to_thread(_fetch)
        except Exception as e:
            log.warning("ElevenLabs TTS failed: %s", e)
            return

        if not raw:
            log.warning("ElevenLabs returned empty audio.")
            return

        frame = rtc.AudioFrame(
            data=raw,
            sample_rate=_SAMPLE_RATE,
            num_channels=1,
            samples_per_channel=len(raw) // 2,
        )
        await self._event_ch.send(
            tts.SynthesizedAudio(frame=frame, request_id="jarvis-elevenlabs", is_final=True)
        )
