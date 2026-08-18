#!/usr/bin/env python3
"""
macOS morning routine, triggered by a double clap:
  - Spotify: plays your album
  - Terminal: opens on the built-in screen running `claude`
  - Brave: opens 3 TradingView tabs (Nasdaq / Gold / DXY) on the left half of the
    external screen
  - Mail: opens on the right half of the external screen
  - Spoken market briefing (ElevenLabs TTS): US indices, gold, EUR/USD + trend,
    top financial headlines, a risk-management reminder, and "discipline over talent"

Run:
  python -m pip install -r requirements.txt
  python jarvis.py

Setup notes:
  - .env next to this script holds ELEVENLABS_API_KEY / ELEVENLABS_VOICE_ID (see below).
  - Positioning Terminal/Brave uses each app's own AppleScript "bounds"; positioning Mail
    falls back to System Events, which needs Accessibility access granted to the app
    running this script (System Settings > Privacy & Security > Accessibility).
  - If no external screen is attached, Brave/Mail just open unpositioned on the main screen.

Clap detection tuning (constants below):
  SAMPLE_RATE / BLOCK_MS  — mic capture settings.
  SPIKE_RATIO             — how many times louder than the noise floor counts as a spike.
  CLAP_SHAPE_MAX_DECAY_S / CLAP_SHAPE_MIN_PEAK_RATIO — a real clap is a sharp transient:
    the level must rise above threshold and fall back below it again within
    CLAP_SHAPE_MAX_DECAY_S. Sustained loud sound (talking, music) fails this and is
    rejected, so detection is based on the shape of the spike, not just its volume.
  MIN_DOUBLE_GAP_S / MAX_DOUBLE_GAP_S — allowed time between the two confirmed claps.
  JARVIS_DEBUG=1 (env var) — logs every accepted/rejected spike with its peak ratio and
    decay time, useful for tuning the constants above to your room/mic.

Voice conversation ("Hey Jarvis"):
  Say "Hey Jarvis" to start a question; ElevenLabs transcribes it, `claude -p` answers
  (session persisted across restarts in .cache/jarvis_session_id, self-healing if that
  session is later invalidated), and the reply is spoken back. Saying "Hey Jarvis" again
  while Jarvis is still talking interrupts playback (barge-in) and immediately starts
  recording the next question — there's no acoustic echo cancellation, so the mic hears
  Jarvis's own voice during playback; a false barge-in on its own reply is possible in
  principle (tune WAKEWORD_THRESHOLD if it happens in practice). Spotify pauses for the
  whole back-and-forth, not per individual turn.

Dashboard (http://127.0.0.1:8765/ by default, JARVIS_DASHBOARD_PORT to change):
  Live market cards with intraday sparklines, headlines, and a status dot (idle/
  listening/thinking/speaking) reflecting the voice pipeline in real time.

Market alerts (jarvis_alerts.json, tracked in git, edit freely):
  A JSON list of rules: [{"symbol": "VIX", "condition": "above", "value": 25,
  "cooldown_min": 60}]. condition is "above" or "below". Valid symbols are exactly the
  keys fetch_market_data() produces: S&P 500, Dow Jones, Nasdaq, Or, EUR/USD, VIX,
  US10Y. Alerts are edge-triggered (fire once when the condition newly becomes true,
  then re-arm after cooldown_min if it's still true) and spoken through the same voice
  as everything else. Malformed rules are skipped with a warning, never crash the app.

Auto-start at login (LaunchAgent, optional):
  Install:   launchctl load ~/Library/LaunchAgents/com.anthony.jarvis.plist
  Uninstall: launchctl unload ~/Library/LaunchAgents/com.anthony.jarvis.plist
  Status:    launchctl list | grep com.anthony.jarvis
  Logs:      .cache/jarvis.log / .cache/jarvis.err.log
  While loaded, jarvis.py runs permanently in the background and holds the mic and
  port 8765 — unload it first before running `python jarvis.py` manually, or the two
  will conflict over the same device/port.
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import logging
import os
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

import certifi
from dotenv import load_dotenv
import numpy as np
import sounddevice as sd
import yfinance as yf

try:
    import openwakeword
    from openwakeword.model import Model as WakeWordModel
except ImportError:
    openwakeword = None
    WakeWordModel = None

try:
    import Quartz
except ImportError:
    Quartz = None

# --- tuning knobs -----------------------------------------------------------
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
INPUT_PROBE_S = 0.5
INPUT_SILENT_RMS = 0.001

# Shape check: a spike only counts as a clap if it decays back under its own trigger
# threshold within this many seconds, with a peak at least this far above threshold.
CLAP_SHAPE_MAX_DECAY_S = 0.10
CLAP_SHAPE_MIN_PEAK_RATIO = 1.15

DEBUG = (os.environ.get("JARVIS_DEBUG") or "").strip().lower() in ("1", "true", "yes")

# --- wake-word / voice conversation config -----------------------------------
WAKEWORD_SAMPLE_RATE = 16000
WAKEWORD_BLOCK_SAMPLES = 1280  # 80ms at 16kHz, openWakeWord's expected chunk size
WAKEWORD_MODEL_NAME = "hey_jarvis_v0.1.onnx"
WAKEWORD_THRESHOLD = 0.5
WAKEWORD_COOLDOWN_S = 1.5
WAKEWORD_CHIME = Path("/System/Library/Sounds/Pop.aiff")

# End-of-utterance silence detection during voice recording (reuses the same
# RMS/noise-floor approach as clap detection, just tuned for speech pauses).
VOICE_SILENCE_HOLD_S = 0.8
VOICE_MIN_UTTERANCE_S = 0.6
VOICE_MAX_RECORD_S = 12.0
VOICE_SILENCE_GATE_MULT = 2.5

CLAUDE_BIN = os.environ.get("JARVIS_CLAUDE_BIN", "claude")

# Set on shutdown so run_wakeword_listener can close its InputStream cleanly —
# without this, killing the daemon thread abruptly on process exit while
# PortAudio is mid-read segfaults the interpreter.
_shutdown_event = threading.Event()

# --- dashboard config ----------------------------------------------------------
DASHBOARD_PORT = int(os.environ.get("JARVIS_DASHBOARD_PORT", "8765"))
DASHBOARD_REFRESH_S = 60.0

# --- morning routine config --------------------------------------------------
# Set SPOTIFY_URI in .env, e.g. "spotify:album:XXXXXXXXXXXXXXXXXXXXXX"
SPOTIFY_URI = os.environ.get("SPOTIFY_URI", "")

BRAVE_BIN = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"

# Futures (continuous contracts), not cash indices.
TRADINGVIEW_URLS = [
    os.environ.get("TRADINGVIEW_URL_NASDAQ")
    or "https://www.tradingview.com/chart/?symbol=CME_MINI%3ANQ1%21",
    os.environ.get("TRADINGVIEW_URL_GOLD")
    or "https://www.tradingview.com/chart/?symbol=COMEX%3AGC1%21",
    os.environ.get("TRADINGVIEW_URL_DXY")
    or "https://www.tradingview.com/chart/?symbol=ICEUS%3ADX1%21",
]

# Futures, not cash indices (matches what's traded).
MARKET_SYMBOLS = {
    "S&P 500": "ES=F",
    "Dow Jones": "YM=F",
    "Nasdaq": "NQ=F",
    "Or": "GC=F",
    "EUR/USD": "EURUSD=X",
}
# Macro risk gauges, reported separately (no simple pct-change framing).
VIX_SYMBOL = "^VIX"
US10Y_SYMBOL = "^TNX"

# Markets-focused feed (not MarketWatch's general "top stories", which is mostly
# personal-finance content unrelated to what moves the market).
MARKETWATCH_RSS_URL = "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"
NEWS_HEADLINE_COUNT = 3
NEWS_FETCH_TIMEOUT_S = 6

# Exactly one French line and one English line, as requested.
FRENCH_MOTIVATION_LINE = (
    "Rappel : jamais plus de un pour cent de risque par trade, pas d'entrée sans "
    "setup clair, et c'est la discipline qui fait la différence sur la durée."
)
ENGLISH_MOTIVATION_LINE = "Discipline over talent."

# Music plays for this long before being paused for the briefing.
SPOTIFY_INTRO_S = 10.0

# Connecting an external screen can make macOS switch system audio output to its
# speakers. Force output back to a device matching this (case-insensitive) substring
# before playing anything, so Spotify + the briefing are always audible on the Mac.
AUDIO_OUTPUT_MATCH = os.environ.get("JARVIS_AUDIO_OUTPUT_MATCH", "macbook")

load_dotenv(Path(__file__).resolve().parent / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("jarvis")


# --- audio input --------------------------------------------------------------

def block_samples() -> int:
    n = int(SAMPLE_RATE * BLOCK_MS / 1000)
    return max(n, 1)


def rms_mono(block: np.ndarray) -> float:
    if block.ndim > 1:
        block = np.mean(block.astype(np.float64), axis=1)
    else:
        block = block.astype(np.float64)
    if block.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(block**2)))


def _input_devices() -> list[tuple[int, dict]]:
    return [
        (i, dev)
        for i, dev in enumerate(sd.query_devices())
        if dev["max_input_channels"] >= 1
    ]


def _resolve_input_device_index(spec: str) -> int:
    spec = spec.strip()
    if spec.isdigit():
        idx = int(spec)
        sd.query_devices(idx)
        return idx
    needle = spec.lower()
    for idx, dev in _input_devices():
        if needle in dev["name"].lower():
            return idx
    raise ValueError(f"No input device matches {spec!r}")


def _probe_input_max_rms(device: int, blocksize: int) -> float | None:
    try:
        with sd.InputStream(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=blocksize,
        ) as stream:
            peak = 0.0
            deadline = time.monotonic() + INPUT_PROBE_S
            while time.monotonic() < deadline:
                data, _ = stream.read(blocksize)
                peak = max(peak, rms_mono(data))
            return peak
    except sd.PortAudioError:
        return None


def _choose_input_device(blocksize: int) -> int:
    log.info("Audio devices:\n%s", sd.query_devices())

    override = (os.environ.get("JARVIS_INPUT_DEVICE") or "").strip()
    if override:
        try:
            idx = _resolve_input_device_index(override)
        except ValueError as e:
            log.error("%s", e)
            log.error("Set JARVIS_INPUT_DEVICE to a device index or name substring.")
            raise SystemExit(1) from e
        name = sd.query_devices(idx)["name"]
        peak = _probe_input_max_rms(idx, blocksize)
        log.info("Using JARVIS_INPUT_DEVICE [%d]: %s", idx, name)
        if peak is None:
            log.warning("Could not open configured mic; trying anyway.")
        elif peak < INPUT_SILENT_RMS:
            log.warning(
                "Configured mic looks silent (probe rms=%.5f). "
                "Check macOS mic permissions or try another JARVIS_INPUT_DEVICE.",
                peak,
            )
        else:
            log.info("Mic probe OK (rms=%.5f).", peak)
        return idx

    default = sd.default.device[0]
    if default is not None and default >= 0:
        default_name = sd.query_devices(default)["name"]
        peak = _probe_input_max_rms(default, blocksize)
        if peak is not None and peak >= INPUT_SILENT_RMS:
            log.info(
                "Using default microphone [%d]: %s (probe rms=%.5f)",
                default,
                default_name,
                peak,
            )
            return default
        log.warning(
            "Default mic [%d] %s is silent or unavailable (probe rms=%s); "
            "scanning other inputs...",
            default,
            default_name,
            f"{peak:.5f}" if peak is not None else "unopenable",
        )

    best_idx: int | None = None
    best_peak = -1.0
    for idx, dev in _input_devices():
        if default is not None and idx == default:
            continue
        peak = _probe_input_max_rms(idx, blocksize)
        if peak is not None and peak > best_peak:
            best_peak = peak
            best_idx = idx

    if best_idx is not None and best_peak >= INPUT_SILENT_RMS:
        log.info(
            "Auto-selected microphone [%d]: %s (probe rms=%.5f)",
            best_idx,
            sd.query_devices(best_idx)["name"],
            best_peak,
        )
        return best_idx

    if default is not None and default >= 0:
        log.warning("No active mic found; falling back to default [%d].", default)
        return default
    inputs = _input_devices()
    if not inputs:
        log.error("No input devices found.")
        raise SystemExit(1)
    idx, dev = inputs[0]
    log.warning("No active mic found; falling back to [%d] %s.", idx, dev["name"])
    return idx


# --- screen geometry -----------------------------------------------------------

def get_screens() -> list[dict]:
    """Screens in global display coordinates (top-left origin, y-down) — same space
    AppleScript window `bounds` expects."""
    if Quartz is None:
        log.warning("pyobjc-framework-Quartz not installed; cannot detect screens.")
        return []
    err, display_ids, _count = Quartz.CGGetActiveDisplayList(16, None, None)
    if err:
        log.warning("CGGetActiveDisplayList failed (err=%s).", err)
        return []
    screens = []
    for did in display_ids:
        b = Quartz.CGDisplayBounds(did)
        screens.append(
            {
                "id": int(did),
                "x": b.origin.x,
                "y": b.origin.y,
                "w": b.size.width,
                "h": b.size.height,
                "builtin": bool(Quartz.CGDisplayIsBuiltin(did)),
            }
        )
    return screens


def pick_builtin_and_external(
    screens: list[dict],
) -> tuple[dict | None, dict | None]:
    builtin = next((s for s in screens if s["builtin"]), None)
    if builtin is None and screens:
        builtin = screens[0]
    external = next((s for s in screens if s is not builtin), None)
    return builtin, external


# --- app launching / positioning ------------------------------------------------

def _run_osascript(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, timeout=15
    )


def open_terminal_with_claude(screen: dict | None) -> None:
    bounds = ""
    if screen is not None:
        x0, y0 = int(screen["x"]), int(screen["y"])
        x1, y1 = int(screen["x"] + screen["w"]), int(screen["y"] + screen["h"])
        bounds = f'\n        set bounds of front window to {{{x0}, {y0}, {x1}, {y1}}}'
    script = f'''
    tell application "Terminal"
        activate
        do script "claude"{bounds}
    end tell
    '''
    r = _run_osascript(script)
    if r.returncode != 0:
        log.warning("Could not open/position Terminal: %s", r.stderr.strip())


def open_brave_tradingview(screen: dict | None) -> None:
    if not os.path.isfile(BRAVE_BIN):
        log.warning("Brave not found at %s", BRAVE_BIN)
        return
    dashboard_url = f"http://127.0.0.1:{DASHBOARD_PORT}/"
    args = [BRAVE_BIN, "--new-window", *TRADINGVIEW_URLS, dashboard_url]
    try:
        subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except OSError as e:
        log.warning("Could not launch Brave: %s", e)
        return
    if screen is None:
        log.warning("No external screen detected; opening Brave unpositioned.")
        return
    # --window-position/--window-size are unreliable once Brave already has a
    # running process (Chromium single-instance quirk), so position via AppleScript
    # instead, like Mail/Terminal.
    x0 = int(screen["x"])
    y0 = int(screen["y"])
    x1 = int(screen["x"] + screen["w"] / 2)
    y1 = int(screen["y"] + screen["h"])
    time.sleep(1.5)
    r = _run_osascript(
        f'tell application "Brave Browser" to set bounds of front window to {{{x0}, {y0}, {x1}, {y1}}}'
    )
    if r.returncode != 0:
        log.warning("Could not position Brave window: %s", r.stderr.strip())


def open_mail(screen: dict | None) -> None:
    try:
        subprocess.run(["open", "-a", "Mail"], check=False)
    except OSError as e:
        log.warning("Could not open Mail: %s", e)
        return
    if screen is None:
        return
    x = int(screen["x"] + screen["w"] / 2)
    y = int(screen["y"])
    x1 = int(screen["x"] + screen["w"])
    y1 = int(screen["y"] + screen["h"])
    w, h = x1 - x, y1 - y
    time.sleep(1.2)  # give Mail time to open its main window
    r = _run_osascript(f'tell application "Mail" to set bounds of front window to {{{x}, {y}, {x1}, {y1}}}')
    if r.returncode == 0:
        return
    script2 = f'''
    tell application "System Events"
        tell process "Mail"
            set position of front window to {{{x}, {y}}}
            set size of front window to {{{w}, {h}}}
        end tell
    end tell
    '''
    r2 = _run_osascript(script2)
    if r2.returncode != 0:
        log.warning(
            "Could not position Mail window (grant Accessibility access to the app "
            "running this script in System Settings > Privacy & Security > "
            "Accessibility): %s",
            r2.stderr.strip(),
        )


def play_spotify_album(uri: str) -> None:
    u = uri.strip()
    if not u:
        return
    # `play track <uri>` alone can leave Spotify in "stopped" state (loads the
    # track but doesn't start it); a follow-up plain `play` reliably starts it.
    script = f'''
    tell application "Spotify"
        play track "{u}"
        delay 0.4
        play
    end tell
    '''
    r = _run_osascript(script)
    if r.returncode != 0:
        log.warning("Could not start Spotify: %s", r.stderr.strip())


def force_audio_output_to_builtin() -> None:
    if not AUDIO_OUTPUT_MATCH.strip():
        return
    try:
        out = subprocess.run(
            ["SwitchAudioSource", "-a", "-t", "output"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode != 0:
            return
        needle = AUDIO_OUTPUT_MATCH.strip().lower()
        target = next(
            (line.strip() for line in out.stdout.splitlines() if needle in line.lower()),
            None,
        )
        if not target:
            log.warning("No audio output device matched %r; leaving output as-is.", AUDIO_OUTPUT_MATCH)
            return
        subprocess.run(["SwitchAudioSource", "-s", target], capture_output=True, text=True, timeout=5)
        log.info("Audio output forced to: %s", target)
    except FileNotFoundError:
        log.warning("SwitchAudioSource not found (brew install switchaudio-osx) — audio output not forced.")
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Could not set audio output device: %s", e)


def pause_spotify() -> None:
    """Pause and confirm — retries since a single `pause` occasionally doesn't
    take effect immediately."""
    for attempt in range(3):
        r = _run_osascript('tell application "Spotify" to pause')
        if r.returncode != 0:
            log.warning("Could not pause Spotify: %s", r.stderr.strip())
            return
        time.sleep(0.3)
        state = _run_osascript('tell application "Spotify" to get player state')
        if state.returncode == 0 and state.stdout.strip() != "playing":
            return
    log.warning("Spotify still reports 'playing' after %d pause attempts.", attempt + 1)


def spotify_is_playing() -> bool:
    state = _run_osascript('tell application "Spotify" to get player state')
    return state.returncode == 0 and state.stdout.strip() == "playing"


def resume_spotify() -> None:
    r = _run_osascript('tell application "Spotify" to play')
    if r.returncode != 0:
        log.warning("Could not resume Spotify: %s", r.stderr.strip())


# --- market briefing -------------------------------------------------------------

def _trend_word(pct: float) -> str:
    if pct >= 0.5:
        return "en nette hausse"
    if pct > 0.05:
        return "en hausse"
    if pct <= -0.5:
        return "en nette baisse"
    if pct < -0.05:
        return "en baisse"
    return "stable"


def fetch_market_data() -> dict[str, tuple[float, float]]:
    """name -> (last, pct_change_vs_prev_close)."""
    symbols = list(MARKET_SYMBOLS.values()) + [VIX_SYMBOL, US10Y_SYMBOL]
    out: dict[str, tuple[float, float]] = {}
    try:
        df = yf.download(
            symbols, period="5d", interval="1d", progress=False, group_by="ticker", auto_adjust=True
        )
    except Exception as e:
        log.warning("yfinance download failed: %s", e)
        return out
    all_symbols = dict(MARKET_SYMBOLS, VIX=VIX_SYMBOL, US10Y=US10Y_SYMBOL)
    for name, sym in all_symbols.items():
        try:
            closes = df[sym]["Close"].dropna()
            if len(closes) < 2:
                continue
            last = float(closes.iloc[-1])
            prev = float(closes.iloc[-2])
            pct = (last - prev) / prev * 100.0
            out[name] = (last, pct)
        except Exception as e:
            log.warning("Could not parse market data for %s: %s", name, e)
    return out


_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


def fetch_top_headlines(count: int = NEWS_HEADLINE_COUNT) -> list[str]:
    try:
        req = urllib.request.Request(
            MARKETWATCH_RSS_URL, headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(
            req, timeout=NEWS_FETCH_TIMEOUT_S, context=_SSL_CONTEXT
        ) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
        titles = [
            (item.findtext("title") or "").strip()
            for item in root.iter("item")
        ]
        return [t for t in titles if t][:count]
    except Exception as e:
        log.warning("Could not fetch headlines: %s", e)
        return []


def _fmt_thousands(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def build_market_report() -> str:
    data = fetch_market_data()
    parts: list[str] = ["Bonjour. Voici ton point macro avant l'ouverture."]

    for name in ("S&P 500", "Dow Jones", "Nasdaq"):
        if name in data:
            last, pct = data[name]
            parts.append(
                f"Le {name} est {_trend_word(pct)}, à {_fmt_thousands(last)} points, {pct:+.2f} pour cent."
            )
    if "Or" in data:
        last, pct = data["Or"]
        parts.append(
            f"L'or est {_trend_word(pct)}, à {_fmt_thousands(last)} dollars l'once, {pct:+.2f} pour cent."
        )
    if "EUR/USD" in data:
        last, pct = data["EUR/USD"]
        parts.append(f"L'EUR dollar est {_trend_word(pct)}, à {last:.4f}, {pct:+.2f} pour cent.")
    if "US10Y" in data:
        last, pct = data["US10Y"]
        parts.append(f"Le taux à dix ans américain est {_trend_word(pct)}, à {last:.2f} pour cent.")
    if "VIX" in data:
        last, pct = data["VIX"]
        mood = "la nervosité remonte sur les marchés" if last >= 20 else "le marché reste calme"
        parts.append(f"Le VIX est à {last:.1f}, {mood}.")

    if not data:
        parts.append("Je n'ai pas pu récupérer les données de marché ce matin.")

    headlines = fetch_top_headlines()
    if headlines:
        parts.append("Les actus qui peuvent bouger le marché aujourd'hui :")
        ordinals = ["Premièrement,", "Deuxièmement,", "Troisièmement,"]
        for ordinal, title in zip(ordinals, headlines):
            parts.append(f"{ordinal} {title}.")

    parts.append(FRENCH_MOTIVATION_LINE)
    parts.append(ENGLISH_MOTIVATION_LINE)
    return " ".join(parts)


# --- text-to-speech (ElevenLabs, mp3 + afplay) ------------------------------------

def elevenlabs_env_config() -> tuple[str, str, str]:
    voice = (os.environ.get("ELEVENLABS_VOICE_ID") or "").strip()
    model = (os.environ.get("ELEVENLABS_MODEL_ID") or "eleven_multilingual_v2").strip()
    fmt = (os.environ.get("ELEVENLABS_OUTPUT_FORMAT") or "mp3_44100_128").strip()
    return voice, model, fmt


def _report_cache_dir() -> Path:
    override = (os.environ.get("JARVIS_REPORT_CACHE_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent / ".cache" / "jarvis_report"


def _report_cache_path(text: str, voice_id: str, model_id: str, output_format: str) -> Path:
    key = f"{text}|{voice_id}|{model_id}|{output_format}".encode()
    digest = hashlib.sha256(key).hexdigest()[:24]
    return _report_cache_dir() / f"{digest}.mp3"


# Serializes all spoken output (market report, voice replies, alerts) so two
# things never talk over each other.
_speech_lock = threading.Lock()


def _afplay(path: Path) -> bool:
    try:
        with _speech_lock:
            subprocess.run(["afplay", str(path)], check=True)
        return True
    except (OSError, subprocess.CalledProcessError) as e:
        log.warning("afplay failed: %s", e)
        return False


def _fetch_tts_audio(text: str, voice_id: str, model_id: str, output_format: str) -> bytes | None:
    api_key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
    if not api_key:
        log.warning("Set ELEVENLABS_API_KEY in the environment for spoken output.")
        return None
    try:
        from elevenlabs.client import ElevenLabs
    except ImportError:
        log.warning("Install dependencies: pip install -r requirements.txt")
        return None
    try:
        client = ElevenLabs(api_key=api_key)
        chunks = client.text_to_speech.convert(
            voice_id=voice_id, text=text, model_id=model_id, output_format=output_format
        )
        raw = b"".join(chunks)
    except Exception as e:
        log.warning("ElevenLabs TTS failed: %s", e)
        return None
    if not raw:
        log.warning("ElevenLabs returned empty audio.")
        return None
    return raw


def speak(text: str) -> None:
    """Synthesize and play arbitrary text immediately, no caching — used for
    voice-conversation replies (the market report has its own cached path)."""
    voice_id, model_id, output_format = elevenlabs_env_config()
    if not voice_id:
        log.warning("Set ELEVENLABS_VOICE_ID in the environment for spoken output.")
        log.info("Text: %s", text)
        return
    raw = _fetch_tts_audio(text, voice_id, model_id, output_format)
    if raw is None:
        log.info("Text: %s", text)
        return
    _afplay(_write_temp_mp3(raw))


def speak_market_report(text: str) -> None:
    voice_id, model_id, output_format = elevenlabs_env_config()
    if not voice_id:
        log.warning("Set ELEVENLABS_VOICE_ID in the environment for the spoken briefing.")
        log.info("Market report text: %s", text)
        return

    cache_enabled = (os.environ.get("JARVIS_REPORT_CACHE_ENABLED") or "true").strip().lower() not in (
        "0",
        "false",
        "no",
    )
    cache_path = _report_cache_path(text, voice_id, model_id, output_format)
    if cache_enabled and cache_path.is_file():
        log.info("Playing market report from cache: %s", cache_path)
        if _afplay(cache_path):
            return
        log.warning("Cache playback failed; fetching fresh audio.")

    raw = _fetch_tts_audio(text, voice_id, model_id, output_format)
    if raw is None:
        log.info("Market report text: %s", text)
        return
    if cache_enabled:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
            tmp.write_bytes(raw)
            tmp.replace(cache_path)
            log.info("Saved market report audio to cache: %s", cache_path)
        except OSError as e:
            log.warning("Could not save report cache: %s", e)
    _afplay(cache_path if cache_path.is_file() else _write_temp_mp3(raw))


def _write_temp_mp3(raw: bytes) -> Path:
    import tempfile

    fd, name = tempfile.mkstemp(suffix=".mp3")
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return Path(name)


# --- speech-to-text (ElevenLabs) --------------------------------------------------

def _wav_bytes_from_int16(samples: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.astype(np.int16).tobytes())
    return buf.getvalue()


def transcribe(samples: np.ndarray, sample_rate: int = WAKEWORD_SAMPLE_RATE) -> str:
    api_key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
    if not api_key:
        log.warning("Set ELEVENLABS_API_KEY in the environment for speech-to-text.")
        return ""
    try:
        from elevenlabs.client import ElevenLabs
    except ImportError:
        log.warning("Install dependencies: pip install -r requirements.txt")
        return ""
    wav_bytes = _wav_bytes_from_int16(samples, sample_rate)
    try:
        client = ElevenLabs(api_key=api_key)
        result = client.speech_to_text.convert(
            model_id="scribe_v1",
            file=("audio.wav", io.BytesIO(wav_bytes), "audio/wav"),
            file_format="other",
        )
        return (getattr(result, "text", "") or "").strip()
    except Exception as e:
        log.warning("ElevenLabs speech-to-text failed: %s", e)
        return ""


# --- claude conversation -----------------------------------------------------------

def _session_id_path() -> Path:
    return Path(__file__).resolve().parent / ".cache" / "jarvis_session_id"


def _persist_session_id(session_id: str) -> None:
    try:
        path = _session_id_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(session_id)
    except OSError as e:
        log.warning("Could not persist Claude session id: %s", e)


def _load_or_create_session_id() -> tuple[str, bool]:
    """(session_id, resumable) — resumable=True means it was loaded from a
    previous run and should be passed to `--resume`, not `--session-id`."""
    try:
        existing = _session_id_path().read_text().strip()
        if existing:
            return existing, True
    except OSError:
        pass
    new_id = str(uuid.uuid4())
    _persist_session_id(new_id)
    return new_id, False


_claude_session_id, _claude_session_started = _load_or_create_session_id()


def ask_claude(text: str) -> str:
    global _claude_session_started, _claude_session_id
    cwd = Path(__file__).resolve().parent
    args = [CLAUDE_BIN, "-p", text]
    if _claude_session_started:
        args += ["--resume", _claude_session_id]
    else:
        args += ["--session-id", _claude_session_id]
    try:
        r = subprocess.run(args, capture_output=True, text=True, cwd=cwd, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("claude -p failed: %s", e)
        return ""
    if r.returncode != 0:
        if _claude_session_started:
            log.warning(
                "claude --resume failed (stale session?), starting a fresh session: %s",
                r.stderr.strip(),
            )
            _claude_session_id = str(uuid.uuid4())
            _claude_session_started = False
            _persist_session_id(_claude_session_id)
            return ask_claude(text)
        log.warning("claude -p exited %d: %s", r.returncode, r.stderr.strip())
        return ""
    _claude_session_started = True
    return r.stdout.strip()


# --- wake-word voice conversation --------------------------------------------------
#
# Barge-in: while Jarvis is speaking a reply, saying "Hey Jarvis" again stops
# playback and immediately starts recording the next question (no need to
# wait for the reply to finish). There is no acoustic echo cancellation, so
# the mic hears Jarvis's own voice during playback — a false barge-in on its
# own reply is possible in principle; tune WAKEWORD_THRESHOLD if it happens
# in practice.

def _play_chime() -> None:
    if WAKEWORD_CHIME.is_file():
        _afplay(WAKEWORD_CHIME)


def _wait_for_wakeword(stream: sd.InputStream, model: "WakeWordModel", wakeword_key: str) -> bool:
    """Blocks until 'Hey Jarvis' is detected. Returns False on shutdown."""
    model.reset()
    while not _shutdown_event.is_set():
        block, overflowed = stream.read(WAKEWORD_BLOCK_SAMPLES)
        if overflowed:
            log.warning("Wake-word input overflow.")
        scores = model.predict(block.reshape(-1))
        score = scores.get(wakeword_key, 0.0)
        if DEBUG and score > 0.05:
            log.info("wakeword score=%.2f", score)
        if score >= WAKEWORD_THRESHOLD:
            model.reset()
            return True
    return False


def _record_utterance(stream: sd.InputStream) -> np.ndarray:
    """Records until a pause in speech (or a hard cap), reusing the same
    RMS/noise-floor idea as clap detection, tuned for speech pauses instead
    of transients."""
    recorded: list[np.ndarray] = []
    noise_floor = 1e-4
    silence_since: float | None = None
    start = time.monotonic()
    while not _shutdown_event.is_set():
        chunk, overflowed = stream.read(WAKEWORD_BLOCK_SAMPLES)
        if overflowed:
            log.warning("Wake-word input overflow during recording.")
        recorded.append(chunk.reshape(-1).copy())
        level = rms_mono(chunk.astype(np.float32) / 32768.0)
        elapsed = time.monotonic() - start

        gate = max(noise_floor * VOICE_SILENCE_GATE_MULT, MIN_RMS)
        if level < gate:
            noise_floor = NOISE_FLOOR_ALPHA * noise_floor + (1.0 - NOISE_FLOOR_ALPHA) * level
            noise_floor = max(noise_floor, 1e-7)
            if silence_since is None:
                silence_since = time.monotonic()
        else:
            silence_since = None

        if elapsed >= VOICE_MAX_RECORD_S:
            break
        if (
            elapsed >= VOICE_MIN_UTTERANCE_S
            and silence_since is not None
            and (time.monotonic() - silence_since) >= VOICE_SILENCE_HOLD_S
        ):
            break
    return np.concatenate(recorded) if recorded else np.zeros(0, dtype=np.int16)


def _speak_with_barge_in(
    text: str, stream: sd.InputStream, model: "WakeWordModel", wakeword_key: str
) -> bool:
    """Speaks `text`, watching the mic for a repeat 'Hey Jarvis' while it
    plays. Returns True if interrupted (caller should record the next
    question immediately), False once playback finishes naturally."""
    voice_id, model_id, output_format = elevenlabs_env_config()
    if not voice_id:
        log.warning("Set ELEVENLABS_VOICE_ID in the environment for spoken output.")
        log.info("Text: %s", text)
        return False
    raw = _fetch_tts_audio(text, voice_id, model_id, output_format)
    if raw is None:
        log.info("Text: %s", text)
        return False
    path = _write_temp_mp3(raw)
    model.reset()
    interrupted = False
    with _speech_lock:
        proc = subprocess.Popen(["afplay", str(path)])
        try:
            while proc.poll() is None:
                if _shutdown_event.is_set():
                    break
                chunk, overflowed = stream.read(WAKEWORD_BLOCK_SAMPLES)
                if overflowed:
                    log.warning("Wake-word input overflow during playback.")
                scores = model.predict(chunk.reshape(-1))
                if scores.get(wakeword_key, 0.0) >= WAKEWORD_THRESHOLD:
                    interrupted = True
                    proc.terminate()
                    break
        finally:
            proc.wait()
    if interrupted:
        model.reset()
        _play_chime()
    return interrupted


def run_voice_turn(
    samples: np.ndarray, stream: sd.InputStream, model: "WakeWordModel", wakeword_key: str
) -> bool:
    """Processes one recorded utterance end-to-end: STT -> claude -> TTS.
    Returns True if the reply was interrupted by a repeat wake word."""
    _set_state("thinking")
    question = transcribe(samples)
    if question:
        log.info("Heard: %s", question)
        reply = ask_claude(question) or "Désolé, je n'ai pas pu obtenir de réponse."
        log.info("Reply: %s", reply)
    else:
        log.warning("Could not transcribe voice input.")
        reply = "Désolé, je n'ai pas compris."
    _set_state("speaking")
    interrupted = _speak_with_barge_in(reply, stream, model, wakeword_key)
    _set_state("idle")
    return interrupted


def run_wakeword_listener(device: int) -> None:
    if WakeWordModel is None:
        log.warning("openwakeword not installed; voice conversation disabled.")
        return
    model_path = (
        Path(openwakeword.__file__).resolve().parent
        / "resources"
        / "models"
        / WAKEWORD_MODEL_NAME
    )
    if not model_path.is_file():
        log.warning("Wake-word model not found at %s; voice conversation disabled.", model_path)
        return
    model = WakeWordModel(wakeword_models=[str(model_path)], inference_framework="onnx")
    wakeword_key = next(iter(model.models.keys()))

    log.info(
        "Wake-word listener ready ('Hey Jarvis', threshold=%.2f, rate=%d).",
        WAKEWORD_THRESHOLD,
        WAKEWORD_SAMPLE_RATE,
    )

    try:
        with sd.InputStream(
            device=device,
            samplerate=WAKEWORD_SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=WAKEWORD_BLOCK_SAMPLES,
        ) as stream:
            while not _shutdown_event.is_set():
                _set_state("idle")
                if not _wait_for_wakeword(stream, model, wakeword_key):
                    break
                log.info("Wake word detected — listening for your question.")
                _play_chime()

                was_playing = spotify_is_playing()
                if was_playing:
                    pause_spotify()
                try:
                    interrupted = True
                    while interrupted and not _shutdown_event.is_set():
                        _set_state("listening")
                        samples = _record_utterance(stream)
                        if _shutdown_event.is_set():
                            break
                        interrupted = run_voice_turn(samples, stream, model, wakeword_key)
                finally:
                    if was_playing:
                        resume_spotify()
    except sd.PortAudioError as e:
        log.error("Wake-word audio error: %s", e)


# --- status tracking (shared with the dashboard's /api/status) ---------------------

_jarvis_state = "idle"  # idle | listening | thinking | speaking


def _set_state(state: str) -> None:
    global _jarvis_state
    _jarvis_state = state


# --- market alerts -------------------------------------------------------------

# jarvis_alerts.json holds a JSON list of rules, e.g.:
#   [{"symbol": "VIX", "condition": "above", "value": 25, "cooldown_min": 60}]
# Valid symbols: S&P 500, Dow Jones, Nasdaq, Or, EUR/USD, VIX, US10Y (the exact
# keys fetch_market_data() produces). condition is "above" or "below".
ALERTS_CONFIG_PATH = Path(__file__).resolve().parent / "jarvis_alerts.json"
_VALID_ALERT_SYMBOLS = {"S&P 500", "Dow Jones", "Nasdaq", "Or", "EUR/USD", "VIX", "US10Y"}

_alert_state: dict[tuple, dict] = {}


def load_alert_rules() -> list[dict]:
    if not ALERTS_CONFIG_PATH.is_file():
        return []
    try:
        raw = json.loads(ALERTS_CONFIG_PATH.read_text())
    except (OSError, json.JSONDecodeError) as e:
        log.warning("Could not read %s: %s", ALERTS_CONFIG_PATH, e)
        return []
    if not isinstance(raw, list):
        log.warning("%s must contain a JSON list of rules.", ALERTS_CONFIG_PATH)
        return []
    rules = []
    for rule in raw:
        if not isinstance(rule, dict):
            log.warning("Skipping invalid alert rule: %s", rule)
            continue
        symbol = rule.get("symbol")
        condition = rule.get("condition")
        if symbol not in _VALID_ALERT_SYMBOLS or condition not in ("above", "below"):
            log.warning("Skipping invalid alert rule: %s", rule)
            continue
        try:
            value = float(rule.get("value"))
            cooldown_min = float(rule.get("cooldown_min", 60))
        except (TypeError, ValueError):
            log.warning("Skipping alert rule with non-numeric value/cooldown: %s", rule)
            continue
        rules.append({"symbol": symbol, "condition": condition, "value": value, "cooldown_min": cooldown_min})
    return rules


def check_alerts(market: dict[str, tuple[float, float]]) -> None:
    """Edge-triggered: fires when a condition newly becomes true, or stays
    true past its cooldown (re-arms instead of firing every refresh cycle)."""
    for rule in load_alert_rules():
        symbol = rule["symbol"]
        if symbol not in market:
            continue
        last, _pct = market[symbol]
        condition, value = rule["condition"], rule["value"]
        crossed = last > value if condition == "above" else last < value
        key = (symbol, condition, value)
        state = _alert_state.setdefault(key, {"active": False, "last_fired": 0.0})
        now = time.time()
        cooldown_s = rule["cooldown_min"] * 60.0
        if crossed and (not state["active"] or (now - state["last_fired"]) >= cooldown_s):
            direction = "au-dessus de" if condition == "above" else "en dessous de"
            speak(f"Alerte marché : {symbol} est passé {direction} {value:g}, actuellement à {last:g}.")
            state["last_fired"] = now
        state["active"] = crossed


# --- dashboard ---------------------------------------------------------------------

_dashboard_cache: dict = {"updated_at": None, "market": {}, "headlines": [], "intraday": {}}
_dashboard_lock = threading.Lock()

_DASHBOARD_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Jarvis Dashboard</title>
<style>
  :root { color-scheme: dark; }
  body { background:#05070a; color:#c9e6ff; font-family: "SF Mono", Menlo, monospace;
         margin:0; padding:24px; }
  h1 { font-size:15px; letter-spacing:.2em; text-transform:uppercase; color:#4fd1ff;
       margin:0 0 20px; display:flex; align-items:center; gap:10px; }
  .clock { margin-left:auto; color:#6b93b0; font-size:13px; }
  .status { display:flex; align-items:center; gap:6px; font-size:11px; letter-spacing:.05em;
            text-transform:none; color:#8fb2cc; }
  .dot { width:8px; height:8px; border-radius:50%; background:#3c5266; display:inline-block; }
  .dot.idle { background:#3c5266; }
  .dot.listening { background:#4fd1ff; box-shadow:0 0 6px #4fd1ff; animation:pulse 1s infinite; }
  .dot.thinking { background:#f5c542; box-shadow:0 0 6px #f5c542; animation:pulse 1s infinite; }
  .dot.speaking { background:#3ddc84; box-shadow:0 0 6px #3ddc84; animation:pulse 1s infinite; }
  @keyframes pulse { 0%,100% { opacity:1; } 50% { opacity:.35; } }
  .grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(200px,1fr)); gap:14px; }
  .card { background:#0c1119; border:1px solid #16202c; border-radius:8px; padding:14px 16px; }
  .card .name { font-size:11px; letter-spacing:.1em; text-transform:uppercase; color:#6b93b0; }
  .card .val { font-size:24px; margin-top:6px; }
  .card .spark { display:block; margin-top:8px; }
  .up { color:#3ddc84; } .down { color:#ff5c5c; } .flat { color:#c9e6ff; }
  .news { margin-top:26px; }
  .news h2 { font-size:11px; letter-spacing:.1em; text-transform:uppercase; color:#6b93b0; }
  .news li { margin:6px 0; font-size:13px; color:#c9e6ff; }
  .updated { margin-top:20px; font-size:11px; color:#3c5266; }
</style></head>
<body>
  <h1>Jarvis
    <span class="status"><span class="dot idle" id="dot"></span><span id="statusLabel">Veille</span></span>
    <span class="clock" id="clock"></span>
  </h1>
  <div class="grid" id="grid"></div>
  <div class="news"><h2>Headlines</h2><ul id="news"></ul></div>
  <div class="updated" id="updated"></div>
<script>
function tick() {
  document.getElementById('clock').textContent = new Date().toLocaleTimeString();
}
setInterval(tick, 1000); tick();

const STATE_LABELS = { idle: 'Veille', listening: 'Écoute', thinking: 'Réflexion', speaking: 'Réponse' };

async function refreshStatus() {
  try {
    const r = await fetch('/api/status');
    const d = await r.json();
    document.getElementById('dot').className = 'dot ' + d.state;
    document.getElementById('statusLabel').textContent = STATE_LABELS[d.state] || d.state;
  } catch (e) { /* keep last good render on transient fetch errors */ }
}
refreshStatus();
setInterval(refreshStatus, 1000);

function sparkline(values) {
  if (!values || values.length < 2) return '';
  const w = 160, h = 34, pad = 2;
  const min = Math.min(...values), max = Math.max(...values);
  const range = (max - min) || 1;
  const step = (w - pad * 2) / (values.length - 1);
  const pts = values.map((v, i) =>
    (pad + i * step).toFixed(1) + ',' + (h - pad - ((v - min) / range) * (h - pad * 2)).toFixed(1)
  ).join(' ');
  const color = values[values.length - 1] >= values[0] ? '#3ddc84' : '#ff5c5c';
  return `<svg width="${w}" height="${h}" class="spark"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.5"/></svg>`;
}

async function refresh() {
  try {
    const r = await fetch('/api/data');
    const d = await r.json();
    const grid = document.getElementById('grid');
    grid.innerHTML = '';
    for (const [name, [last, pct]] of Object.entries(d.market)) {
      const cls = pct > 0.05 ? 'up' : pct < -0.05 ? 'down' : 'flat';
      const card = document.createElement('div');
      card.className = 'card';
      card.innerHTML = `<div class="name">${name}</div>
        <div class="val ${cls}">${last.toLocaleString(undefined,{maximumFractionDigits:2})}
        <span style="font-size:14px">(${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)</span></div>
        ${sparkline((d.intraday || {})[name])}`;
      grid.appendChild(card);
    }
    const news = document.getElementById('news');
    news.innerHTML = '';
    for (const h of d.headlines) {
      const li = document.createElement('li');
      li.textContent = h;
      news.appendChild(li);
    }
    document.getElementById('updated').textContent =
      d.updated_at ? ('Updated ' + new Date(d.updated_at * 1000).toLocaleTimeString()) : '';
  } catch (e) { /* keep last good render on transient fetch errors */ }
}
refresh();
setInterval(refresh, 30000);
</script>
</body></html>"""


class _DashboardHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args) -> None:  # silence default request logging
        pass

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            body = _DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/data":
            with _dashboard_lock:
                body = json.dumps(_dashboard_cache).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            body = json.dumps({"state": _jarvis_state}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


def fetch_intraday_series() -> dict[str, list[float]]:
    """name -> last ~60 intraday (5-minute) closes for the current session."""
    all_symbols = dict(MARKET_SYMBOLS, VIX=VIX_SYMBOL, US10Y=US10Y_SYMBOL)
    out: dict[str, list[float]] = {}
    try:
        df = yf.download(
            list(all_symbols.values()), period="1d", interval="5m", progress=False,
            group_by="ticker", auto_adjust=True,
        )
    except Exception as e:
        log.warning("yfinance intraday download failed: %s", e)
        return out
    for name, sym in all_symbols.items():
        try:
            closes = df[sym]["Close"].dropna()
            if closes.empty:
                continue
            out[name] = [round(float(v), 4) for v in closes.tail(60)]
        except Exception as e:
            log.warning("Could not parse intraday data for %s: %s", name, e)
    return out


def _refresh_dashboard_cache() -> None:
    while True:
        try:
            market = fetch_market_data()
            headlines = fetch_top_headlines()
            intraday = fetch_intraday_series()
            check_alerts(market)
            with _dashboard_lock:
                _dashboard_cache["market"] = market
                _dashboard_cache["headlines"] = headlines
                _dashboard_cache["intraday"] = intraday
                _dashboard_cache["updated_at"] = time.time()
        except Exception as e:
            log.warning("Dashboard refresh failed: %s", e)
        time.sleep(DASHBOARD_REFRESH_S)


def run_dashboard_server() -> None:
    threading.Thread(target=_refresh_dashboard_cache, daemon=True).start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", DASHBOARD_PORT), _DashboardHandler)
    log.info("Dashboard listening on http://127.0.0.1:%d/", DASHBOARD_PORT)
    server.serve_forever()


# --- orchestration --------------------------------------------------------------

def run_double_clap_actions() -> None:
    """Run outside the mic loop so subprocess calls / sleeps do not stall capture."""
    screens = get_screens()
    builtin, external = pick_builtin_and_external(screens)

    force_audio_output_to_builtin()
    play_spotify_album(SPOTIFY_URI)
    open_terminal_with_claude(builtin)
    open_brave_tradingview(external)
    open_mail(external)

    if SPOTIFY_URI.strip():
        time.sleep(SPOTIFY_INTRO_S)
        pause_spotify()

    try:
        report = build_market_report()
    except Exception as e:
        log.warning("Could not build market report: %s", e)
        return
    if SPOTIFY_URI.strip():
        pause_spotify()  # final safety check right before speaking
    speak_market_report(report)


def main() -> int:
    blocksize = block_samples()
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
    if SPOTIFY_URI.strip():
        log.info("Double clap plays: %s", SPOTIFY_URI.strip())
    voice_id, model_id, output_format = elevenlabs_env_config()
    log.info(
        "Double clap runs the morning routine + market briefing (ElevenLabs voice=%s, model=%s, format=%s)",
        voice_id or "(unset)",
        model_id,
        output_format,
    )

    input_idx = _choose_input_device(blocksize)

    threading.Thread(target=run_dashboard_server, daemon=True).start()
    wakeword_thread = threading.Thread(target=run_wakeword_listener, args=(input_idx,), daemon=True)
    wakeword_thread.start()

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
            threading.Thread(target=run_double_clap_actions, daemon=True).start()
        else:
            first_clap_time = t

    try:
        with sd.InputStream(
            device=input_idx,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=blocksize,
        ) as stream:
            while True:
                data, overflowed = stream.read(blocksize)
                if overflowed:
                    log.warning("Input overflow; try a larger BLOCK_MS")

                level = rms_mono(data)
                now = time.monotonic()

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
                        if DEBUG:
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
    finally:
        # Let the wake-word thread close its InputStream cleanly before the
        # interpreter tears down — otherwise PortAudio segfaults on exit.
        _shutdown_event.set()
        wakeword_thread.join(timeout=2.0)

    return 0


if __name__ == "__main__":
    sys.exit(main())
