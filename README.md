# Jarvis

Local, independent voice assistant: wake-word ("Hey Jarvis") conversation
over a real-time LiveKit voice pipeline, a double-clap-triggered morning
routine (Spotify, Terminal, Brave/TradingView, Mail, spoken market
briefing), market alerts, a live dashboard, a SQLite memory kernel, and a
Docker-sandboxed skills system.

Entry point: `python -m jarvis` (package lives in `src/jarvis/`).

## Setup

```bash
python -m venv .venv
.venv/bin/pip install -e ".[llm,voice,livekit,skills,api]"
```

You'll also need, on macOS:

- **LiveKit server** running locally: `brew install livekit`, then run
  `livekit-server --dev` (or install it as its own LaunchAgent — see
  `com.anthony.jarvis-livekit.plist`).
- **Docker Desktop** (`brew install --cask docker`, then launch it once to
  accept its license) — only required to validate skills in a sandbox at
  install time. Without it, skills are skipped (fail-closed), everything
  else works normally.
- **SwitchAudioSource** (`brew install switchaudio-osx`) — optional, used
  by the double-clap routine to force audio output to the built-in
  speakers.

## Layout

```
src/jarvis/
├── kernel/        # settings, schemas, event bus — no I/O
├── providers/      # LLM (claude/openai/mistral/ollama), memory (SQLite),
│                    audio (STT/TTS backends, device selection, playback)
├── capabilities/    # tools (market data, headlines, alerts, spotify,
│                     desktop/apps) + the skills loader/sandbox
├── engine/          # gateway (one voice/text turn), briefing, double-clap
└── interfaces/       # FastAPI dashboard, LiveKit voice agent, bootstrap
```

`skills/` holds user-authored skill instances (each a `manifest.yaml` +
`skill.py` + `Dockerfile`); see `skills/TEMPLATE/` to start a new one, and
validate with `python scripts/validate_skill.py skills/<name>`.

## Environment variables

Loaded from a `.env` file in the project root (via `pydantic-settings`).

| Variable | Purpose |
| -------- | ------- |
| `API_BACKEND` | LLM provider: `claude` (default), `openai`, `mistral`, `ollama`. |
| `VOICE_STT_BACKEND` | `whisper_local` (default) or `elevenlabs`. |
| `VOICE_TTS_BACKEND` | `piper_local` (default), `elevenlabs`, or `say`. |
| `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` / `ELEVENLABS_MODEL_ID` | Only needed if an ElevenLabs backend is selected. |
| `JARVIS_SAY_VOICE` | Voice name for the `say` TTS fallback (default `Thomas`). |
| `JARVIS_INPUT_DEVICE` | Mic override: integer index or name substring. Auto-selects the loudest working input if unset/silent. |
| `SPOTIFY_URI` | Spotify track/album URI played by the double-clap routine. |
| `JARVIS_DASHBOARD_PORT` | Dashboard port (default `8765`). |
| `TRADINGVIEW_URL_NASDAQ` / `_GOLD` / `_DXY` | Chart URLs opened by the double-clap routine (sensible futures-chart defaults if unset). |
| `JARVIS_AUDIO_OUTPUT_MATCH` | Substring matched against `SwitchAudioSource -a -t output` to force audio to the built-in speakers before the morning routine. |
| `SKILLS_SANDBOX_ENABLED` | Set `false` to skip Docker sandbox validation for local skill development (defaults `true`, fail-closed). |
| `JARVIS_DEBUG` | Verbose logging + clap-detector debug lines. |

Market alert rules live in `config/jarvis_alerts.json` — a JSON list of
`{"symbol", "condition", "value", "cooldown_min"}` rules. `condition` is
`above`/`below` (last price) or `pct_above`/`pct_below` (%-change vs
previous close). Valid symbols: `S&P 500`, `Dow Jones`, `Nasdaq`, `Or`,
`EUR/USD`, `VIX`, `US10Y`. Malformed rules are skipped with a warning.

## Run

```bash
.venv/bin/python -m jarvis
```

Or via the LaunchAgent (`~/Library/LaunchAgents/com.anthony.jarvis.plist`,
`ProgramArguments: [.venv/bin/python, -m, jarvis]`):

```bash
launchctl unload ~/Library/LaunchAgents/com.anthony.jarvis.plist
launchctl load ~/Library/LaunchAgents/com.anthony.jarvis.plist
```

Dashboard: http://127.0.0.1:8765/. Say "Hey Jarvis" to start a voice
turn, or double-clap for the morning routine.

## Tuning the double-clap detector

Constants live at the top of `src/jarvis/engine/double_clap.py`:

| Constant | Effect |
| -------- | ------ |
| `SPIKE_RATIO` | Increase if you get false triggers; decrease if claps are missed. |
| `COOLDOWN_S` | Minimum time between two logged claps. |
| `BLOCK_MS` | Larger = slightly less CPU, a bit less precise timing. |
| `MIN_RMS` | Floor on how loud a block must be (helps in very quiet rooms). |
| `CLAP_SHAPE_MAX_DECAY_S` / `CLAP_SHAPE_MIN_PEAK_RATIO` | Shape filter rejecting loud speech/plosives that aren't real claps — retuned after false triggers were observed at peak_ratio=1.17, decay=0.081s. `CLAP_SHAPE_MAX_DECAY_S` was widened 0.07s -> 0.12s on 2026-08-19 after live capture showed real claps' decay resolving at ~80-90ms due to BLOCK_MS=40 RMS smearing. Change with care and retest. |

## Troubleshooting

- **Wrong or quiet mic:** on startup, the default input is probed; if
  silent, the loudest working input is auto-selected. Force a device via
  `JARVIS_INPUT_DEVICE` (index or name substring from
  `python -c "import sounddevice as sd; print(sd.query_devices())"`).
- **No reaction to claps:** lower `SPIKE_RATIO` slightly, or clap closer to
  the mic.
- **False clap triggers on speech:** raise `CLAP_SHAPE_MIN_PEAK_RATIO` /
  lower `CLAP_SHAPE_MAX_DECAY_S`.
- **Skills not loading:** check logs for `docker SDK not installed` or
  `Is Docker Desktop running?` — install/launch Docker Desktop, or set
  `SKILLS_SANDBOX_ENABLED=false` for local dev.
- **No voice reply:** confirm `livekit-server` is running
  (`ws://127.0.0.1:7880` by default) and check `VOICE_TTS_BACKEND`.

`jarvis.py.legacy` is the retired single-file predecessor, kept for
reference; it's no longer run by anything.
