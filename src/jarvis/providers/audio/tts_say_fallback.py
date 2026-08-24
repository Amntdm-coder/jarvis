"""L1 — last-resort TTS backend: macOS `say`, ported from jarvis.py's
`_say_blocking()`. `say` normally speaks straight to the local audio
device, which can't become a LiveKit-published `AudioFrame` — so instead we
render to a temp WAV via `say -o file --data-format=LEI16@<rate>` and read
that back as PCM. No network dependency, always available on macOS.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
import wave
from pathlib import Path

from livekit import rtc
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.providers.audio.tts_say_fallback")

_SAMPLE_RATE = 22050


class SayFallbackTTS(tts.TTS):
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
    ) -> "SayChunkedStream":
        return SayChunkedStream(tts=self, input_text=text, conn_options=conn_options or DEFAULT_API_CONNECT_OPTIONS)


class SayChunkedStream(tts.ChunkedStream):
    async def _run(self) -> None:
        def _synthesize() -> bytes:
            fd, name = tempfile.mkstemp(suffix=".wav")
            import os

            os.close(fd)
            path = Path(name)
            try:
                subprocess.run(
                    [
                        "say",
                        "-v", settings.jarvis_say_voice,
                        "-o", str(path),
                        f"--data-format=LEI16@{_SAMPLE_RATE}",
                        self._input_text,
                    ],
                    check=True,
                )
                with wave.open(str(path), "rb") as w:
                    return w.readframes(w.getnframes())
            finally:
                path.unlink(missing_ok=True)

        try:
            pcm = await asyncio.to_thread(_synthesize)
        except (OSError, subprocess.CalledProcessError) as e:
            log.warning("say fallback failed: %s", e)
            return

        if not pcm:
            return

        frame = rtc.AudioFrame(
            data=pcm,
            sample_rate=_SAMPLE_RATE,
            num_channels=1,
            samples_per_channel=len(pcm) // 2,
        )
        await self._event_ch.send(
            tts.SynthesizedAudio(frame=frame, request_id="jarvis-say", is_final=True)
        )
