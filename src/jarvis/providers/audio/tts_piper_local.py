"""L1 — default TTS backend: piper-tts running fully offline/local. Voice
models are downloaded once into `.cache/piper_voices/` on first use (~50-
100MB) rather than bundled, keeping the repo light.
"""

from __future__ import annotations

import asyncio
import logging

from livekit import rtc
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.tts_piper_local")

_SAMPLE_RATE = 22050  # overwritten from the loaded voice's config once available


def _ensure_voice_files(voice_name: str):
    from piper.download_voices import download_voice

    voices_dir = settings.cache_dir / "piper_voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    model_path = voices_dir / f"{voice_name}.onnx"
    if not model_path.is_file():
        log.info("Downloading piper voice %r into %s...", voice_name, voices_dir)
        download_voice(voice_name, voices_dir)
    return model_path


class PiperLocalTTS(tts.TTS):
    def __init__(self) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=_SAMPLE_RATE,
            num_channels=1,
        )
        self._voice = None

    def _get_voice(self):
        if self._voice is None:
            from piper import PiperVoice

            model_path = _ensure_voice_files(settings.piper_voice)
            self._voice = PiperVoice.load(model_path)
            self._sample_rate = self._voice.config.sample_rate
        return self._voice

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions | None = None,
    ) -> "PiperChunkedStream":
        return PiperChunkedStream(tts=self, input_text=text, conn_options=conn_options or DEFAULT_API_CONNECT_OPTIONS)


class PiperChunkedStream(tts.ChunkedStream):
    async def _run(self) -> None:
        piper_tts: PiperLocalTTS = self._tts  # type: ignore[assignment]
        voice = piper_tts._get_voice()

        def _synthesize() -> list[bytes]:
            return [chunk.audio_int16_bytes for chunk in voice.synthesize(self._input_text)]

        pcm_chunks = await asyncio.to_thread(_synthesize)
        for pcm in pcm_chunks:
            if not pcm:
                continue
            frame = rtc.AudioFrame(
                data=pcm,
                sample_rate=voice.config.sample_rate,
                num_channels=1,
                samples_per_channel=len(pcm) // 2,
            )
            await self._event_ch.send(
                tts.SynthesizedAudio(frame=frame, request_id="jarvis-piper", is_final=True)
            )
