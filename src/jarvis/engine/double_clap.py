"""L2 — double-clap "morning routine" detector + action sequence, ported
unchanged from jarvis.py's `main()` clap-detection state machine and
`run_double_clap_actions()`.

The RMS-spike/shape-filter constants below were retuned in a prior session
after false triggers on close/loud speech (plosives like "Hey!") were
observed getting accepted at peak_ratio=1.17, decay=0.081s — real claps are
a much sharper, faster transient than that, so both bars were raised with
margin. DO NOT change these values without a real retune session.

2026-08-19 retune: live [clap-debug] capture (61 real spikes across several
deliberate double-clap attempts) showed CLAP_SHAPE_MAX_DECAY_S=0.07s was
essentially unsatisfiable — with BLOCK_MS=40, block-level RMS averaging
smears a clap's decay tail so it almost always resolves 2 block-reads later
(~80-90ms), just over the old cutoff. peak_ratio was never the bottleneck
(observed up to 43x on real claps, comfortably above 2.2). Raised the decay
cutoff to 0.12s (covers the full observed real-clap range, max 0.118s) —
this does NOT reopen the original speech false-trigger case, since that one
failed on peak_ratio (1.17 < 2.2) independent of decay.
"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np
import sounddevice as sd

from jarvis.capabilities.tools.apps import open_brave_tradingview, open_mail, open_terminal_with_claude
from jarvis.capabilities.tools.desktop import force_audio_output_to_builtin, get_screens, pick_builtin_and_external
from jarvis.capabilities.tools.spotify import pause_spotify, play_spotify_album
from jarvis.engine.briefing import build_market_report
from jarvis.kernel.settings import settings
from jarvis.providers.audio.playback import play_clap_ack, speak_market_report

log = logging.getLogger("jarvis.engine.double_clap")

SAMPLE_RATE = 48000
BLOCK_MS = 40
CHANNELS = 1

SPIKE_RATIO = 7.0
COOLDOWN_S = 1.2
MIN_DOUBLE_GAP_S = 0.05
MAX_DOUBLE_GAP_S = 0.35
RETRIGGER_RATIO = 0.55
NOISE_FLOOR_ALPHA = 0.992
MIN_RMS = 0.012
QUIET_GATE_MULT = 2.2

# Shape check: a spike only counts as a clap if it decays back under its own trigger
# threshold within this many seconds, with a peak at least this far above threshold.
CLAP_SHAPE_MAX_DECAY_S = 0.12
CLAP_SHAPE_MIN_PEAK_RATIO = 2.2

# Music plays for this long before being paused for the briefing.
SPOTIFY_INTRO_S = 10.0


def _block_samples() -> int:
    n = int(SAMPLE_RATE * BLOCK_MS / 1000)
    return max(n, 1)


def _rms_mono(block: np.ndarray) -> float:
    if block.ndim > 1:
        block = np.mean(block.astype(np.float64), axis=1)
    else:
        block = block.astype(np.float64)
    if block.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(block**2)))


_routine_lock = threading.Lock()


def _run_double_clap_actions_guarded() -> None:
    """Wraps `run_double_clap_actions()` with a non-blocking lock so a second
    double-clap fired while the routine is still running (e.g. the user
    clapping twice because nothing seemed to react yet) is dropped instead of
    stacking a second full routine on top of the first — two concurrent runs
    doubled CPU load (market report build + Piper TTS + Spotify twice over)
    and stretched wake-word-starving overflow storms past 3 minutes, so "Hey
    Jarvis" right after a clap was reliably lost."""
    if not _routine_lock.acquire(blocking=False):
        log.info("Morning routine already running — ignoring extra double clap.")
        return
    try:
        run_double_clap_actions()
    finally:
        _routine_lock.release()


def run_double_clap_actions() -> None:
    """Run outside the mic loop so subprocess calls / sleeps do not stall capture."""
    screens = get_screens()
    builtin, external = pick_builtin_and_external(screens)
    force_audio_output_to_builtin()
    play_spotify_album(settings.spotify_uri)
    open_terminal_with_claude(builtin)
    open_brave_tradingview(external)
    open_mail(external)

    if settings.spotify_uri.strip():
        time.sleep(SPOTIFY_INTRO_S)
        pause_spotify()

    try:
        report = build_market_report()
    except Exception as e:
        log.warning("Could not build market report: %s", e)
        return
    if settings.spotify_uri.strip():
        pause_spotify()  # final safety check right before speaking
    speak_market_report(report)


def run_double_clap_listener(device: int) -> int:
    """Blocking entry point: listens on `device` for a double clap and spawns
    `run_double_clap_actions()` in its own thread on detection. Intended to
    run on a dedicated thread (or the main thread) from bootstrap.py."""
    from jarvis.kernel.events import shutdown_event

    blocksize = _block_samples()
    noise_floor = 1e-4
    first_clap_time: float | None = None
    last_logged_double = 0.0
    spike_armed = True
    pending_spike: dict | None = None

    log.info(
        "Listening (double clap: %.2f-%.2fs apart, rate=%d, block=%d ms, "
        "spike_ratio=%.1f, cooldown=%.2fs, shape: peak>=%.2fx / decay<=%.2fs). Ctrl+C to stop.",
        MIN_DOUBLE_GAP_S,
        MAX_DOUBLE_GAP_S,
        SAMPLE_RATE,
        BLOCK_MS,
        SPIKE_RATIO,
        COOLDOWN_S,
        CLAP_SHAPE_MIN_PEAK_RATIO,
        CLAP_SHAPE_MAX_DECAY_S,
    )
    if settings.spotify_uri.strip():
        log.info("Double clap plays: %s", settings.spotify_uri.strip())

    def handle_confirmed_clap(t: float) -> None:
        nonlocal first_clap_time, last_logged_double
        if first_clap_time is None:
            first_clap_time = t
            return
        gap = t - first_clap_time
        if gap < MIN_DOUBLE_GAP_S:
            return
        if gap <= MAX_DOUBLE_GAP_S:
            first_clap_time = None
            last_logged_double = t
            log.info("Double clap detected (gap=%.3fs) — running morning routine.", gap)
            play_clap_ack()
            threading.Thread(target=_run_double_clap_actions_guarded, daemon=True).start()
        else:
            first_clap_time = t

    last_debug_log = time.monotonic()
    peak_since_log = 0.0

    try:
        # latency="high": this stream and the wake-word thread's InputStream both
        # read the same physical device concurrently (see device.py docstring) —
        # PortAudio's default (low) ring buffer is too small to absorb either
        # thread stalling for a moment under GIL/CPU contention, which is exactly
        # the overflow storm documented above in _run_double_clap_actions_guarded.
        with sd.InputStream(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=blocksize,
            latency="high",
        ) as stream:
            while not shutdown_event.is_set():
                data, overflowed = stream.read(blocksize)
                if overflowed:
                    log.warning("Input overflow; try a larger BLOCK_MS")

                level = _rms_mono(data)
                now = time.monotonic()
                peak_since_log = max(peak_since_log, level)

                if settings.debug and (now - last_debug_log) >= 2.0:
                    log.info(
                        "[clap-debug] level=%.5f peak2s=%.5f noise_floor=%.6f threshold=%.5f",
                        level, peak_since_log, noise_floor, max(noise_floor * SPIKE_RATIO, MIN_RMS),
                    )
                    last_debug_log = now
                    peak_since_log = 0.0

                quiet_gate = noise_floor * QUIET_GATE_MULT
                if level < quiet_gate:
                    noise_floor = NOISE_FLOOR_ALPHA * noise_floor + (1.0 - NOISE_FLOOR_ALPHA) * level
                    noise_floor = max(noise_floor, 1e-7)

                threshold = max(noise_floor * SPIKE_RATIO, MIN_RMS)
                retrigger_level = threshold * RETRIGGER_RATIO
                if level < retrigger_level:
                    spike_armed = True

                if pending_spike is not None:
                    pending_spike["peak_level"] = max(pending_spike["peak_level"], level)
                    decayed = level < pending_spike["threshold"]
                    timed_out = (now - pending_spike["peak_time"]) > CLAP_SHAPE_MAX_DECAY_S
                    if decayed or timed_out:
                        decay_time = now - pending_spike["peak_time"]
                        peak_ratio = pending_spike["peak_level"] / pending_spike["threshold"]
                        shaped_like_clap = (
                            decayed
                            and decay_time <= CLAP_SHAPE_MAX_DECAY_S
                            and peak_ratio >= CLAP_SHAPE_MIN_PEAK_RATIO
                        )
                        if settings.debug:
                            log.info(
                                "spike peak_ratio=%.2f decay=%.3fs -> %s",
                                peak_ratio,
                                decay_time,
                                "ACCEPTED" if shaped_like_clap else "rejected",
                            )
                        if shaped_like_clap and (pending_spike["peak_time"] - last_logged_double) >= COOLDOWN_S:
                            handle_confirmed_clap(pending_spike["peak_time"])
                        pending_spike = None
                elif spike_armed and level >= threshold:
                    spike_armed = False
                    pending_spike = {
                        "peak_time": now,
                        "peak_level": level,
                        "threshold": threshold,
                    }

    except KeyboardInterrupt:
        log.info("Stopped.")
        return 0
    except sd.PortAudioError as e:
        log.error("Audio error: %s", e)
        log.error("If PortAudio fails, check macOS microphone permissions for Terminal/iTerm.")
        return 1

    return 0
