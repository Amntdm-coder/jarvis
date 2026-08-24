"""L3 — voice conversation loop: wake-word gate (unchanged from jarvis.py)
+ a local LiveKit room used purely as a two-participant loopback so
`VoicePipelineAgent` can own STT->LLM->TTS turn-taking, VAD-based
end-of-utterance detection, and barge-in natively, replacing today's manual
`_speak_with_barge_in()` polling loop.

Topology (all on this one machine, self-hosted `livekit-server --dev`):
  - "jarvis-human" participant: publishes the live mic track, and plays back
    whatever audio the agent publishes (auto-subscribed) through local
    speakers via sounddevice.
  - "jarvis-agent" participant: driven by `VoicePipelineAgent`, listens to
    "jarvis-human"'s track, replies through `stt -> GatewayLLM -> tts`.

No acoustic echo cancellation is set up (same caveat as the legacy script):
Jarvis's own playback can be picked up by the mic. LiveKit's VAD-based
interruption is more trigger-happy about this than the old wake-word-gated
barge-in was — if false interruptions show up in practice, first thing to
tune is `interrupt_speech_duration`/`interrupt_min_words` below.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import numpy as np
import sounddevice as sd
from livekit import api, rtc
from livekit.agents.pipeline import VoicePipelineAgent
from livekit.plugins import silero

from jarvis.kernel.events import set_state, shutdown_event
from jarvis.kernel.settings import settings
from jarvis.providers.audio import wakeword
from jarvis.providers.audio.factory import get_stt, get_tts
from jarvis.providers.llm.livekit_adapter import GatewayLLM

log = logging.getLogger("jarvis.interfaces.voice_agent")

ROOM_NAME = "jarvis"
MIC_SAMPLE_RATE = 16000
PLAYBACK_SAMPLE_RATE = 24000
IDLE_TIMEOUT_S = 8.0


def _token(identity: str) -> str:
    return (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret.get_secret_value())
        .with_identity(identity)
        .with_grants(
            api.VideoGrants(room_join=True, room=ROOM_NAME, can_publish=True, can_subscribe=True)
        )
        .to_jwt()
    )


async def _connect(identity: str) -> rtc.Room:
    room = rtc.Room()
    await room.connect(settings.livekit_url, _token(identity))
    return room


async def _play_remote_audio(room: rtc.Room, out_stream: sd.OutputStream) -> None:
    """Plays any audio track the agent publishes (its spoken replies) to
    local speakers. Runs for the lifetime of the room connection."""

    loop = asyncio.get_running_loop()

    async def _play_track(track: rtc.Track) -> None:
        audio_stream = rtc.AudioStream(track, sample_rate=PLAYBACK_SAMPLE_RATE, num_channels=1)
        async for event in audio_stream:
            if shutdown_event.is_set():
                break
            pcm = np.frombuffer(event.frame.data, dtype=np.int16)
            await loop.run_in_executor(None, out_stream.write, pcm)

    @room.on("track_subscribed")
    def _on_track(track: rtc.Track, publication, participant) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            asyncio.create_task(_play_track(track))


def _publish_mic_track(room: rtc.Room) -> rtc.AudioSource:
    source = rtc.AudioSource(sample_rate=MIC_SAMPLE_RATE, num_channels=1)
    track = rtc.LocalAudioTrack.create_audio_track("mic", source)
    asyncio.ensure_future(
        room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )
    )
    return source


def _build_agent(room_agent: rtc.Room) -> VoicePipelineAgent:
    agent = VoicePipelineAgent(
        vad=silero.VAD.load(),
        stt=get_stt(),
        llm=GatewayLLM(),
        tts=get_tts(),
    )
    agent.start(room_agent, participant="jarvis-human")
    return agent


async def _run_async(device: int | str | None) -> None:
    model = wakeword.load_model()
    if model is None:
        return
    key = wakeword.wakeword_key(model)

    room_human = await _connect("jarvis-human")
    room_agent = await _connect("jarvis-agent")
    mic_source = _publish_mic_track(room_human)

    out_stream = sd.OutputStream(samplerate=PLAYBACK_SAMPLE_RATE, channels=1, dtype="int16")
    out_stream.start()
    await _play_remote_audio(room_human, out_stream)

    loop = asyncio.get_running_loop()
    session_active = threading.Event()
    last_activity = {"t": 0.0}

    # Built once and kept alive for the process lifetime: repeatedly closing
    # and rebuilding a VoicePipelineAgent on the same room between wake-word
    # sessions segfaulted inside liblivekit_ffi on the second session (native
    # FFI state left dangling by aclose() then re-registered by a fresh
    # start()). Session boundaries are instead enforced purely by whether
    # _feed_mic pushes frames into the track — the agent just sees silence
    # between sessions and naturally stays quiet.
    agent = _build_agent(room_agent)

    @agent.on("user_started_speaking")
    def _on_user_speaking() -> None:
        set_state("listening")
        last_activity["t"] = time.monotonic()

    @agent.on("agent_started_speaking")
    def _on_agent_speaking() -> None:
        set_state("speaking")
        last_activity["t"] = time.monotonic()

    @agent.on("agent_stopped_speaking")
    def _on_agent_done() -> None:
        set_state("listening")
        last_activity["t"] = time.monotonic()

    def _feed_mic() -> None:
        """Blocking sounddevice read loop, run in a worker thread. Always
        feeds the wake-word detector; only pushes frames into the LiveKit
        mic track while a conversation session is active, so the pipeline
        agent never "hears" anything before/after its session window."""
        # latency="high": this stream shares the physical device with
        # double_clap's own concurrent InputStream (see providers/audio/device.py
        # docstring) — the default ring buffer is too small to absorb a GIL/CPU
        # stall in either thread, which is what caused the wake-word overflow
        # warnings.
        with sd.InputStream(
            device=device,
            samplerate=MIC_SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=wakeword.WAKEWORD_BLOCK_SAMPLES,
            latency="high",
        ) as stream:
            while not shutdown_event.is_set():
                if not session_active.is_set():
                    set_state("idle")
                    if not wakeword.wait_for_wakeword(
                        stream, model, key, shutdown_event, debug=settings.debug
                    ):
                        break
                    log.info("Wake word detected — starting voice session.")
                    wakeword.play_chime()
                    set_state("listening")
                    last_activity["t"] = time.monotonic()
                    session_active.set()
                    continue

                block, overflowed = stream.read(wakeword.WAKEWORD_BLOCK_SAMPLES)
                if overflowed:
                    log.warning("Mic input overflow during session.")
                frame = rtc.AudioFrame(
                    data=block.tobytes(),
                    sample_rate=MIC_SAMPLE_RATE,
                    num_channels=1,
                    samples_per_channel=block.shape[0],
                )
                asyncio.run_coroutine_threadsafe(mic_source.capture_frame(frame), loop)

    mic_thread = threading.Thread(target=_feed_mic, daemon=True, name="jarvis-mic-feed")
    mic_thread.start()

    try:
        while not shutdown_event.is_set():
            await loop.run_in_executor(None, session_active.wait, 0.5)
            if not session_active.is_set():
                continue

            await asyncio.sleep(0.5)
            if time.monotonic() - last_activity["t"] >= IDLE_TIMEOUT_S:
                log.info("Voice session idle — returning to wake-word listening.")
                session_active.clear()
    finally:
        await agent.aclose()
        out_stream.stop()
        out_stream.close()
        await room_human.disconnect()
        await room_agent.disconnect()


def run(device: int | str | None = None) -> None:
    """Blocking entry point — call from a dedicated thread in bootstrap."""
    try:
        asyncio.run(_run_async(device))
    except Exception:
        log.exception("Voice agent loop crashed.")
