"""L0 — typed configuration. No I/O beyond reading env vars / .env.

Loads the same environment variables jarvis.py already relies on, plus the
new ones introduced by the jarvis-OS-inspired rewrite (multi-provider LLM,
local voice backends, LiveKit). Nothing here talks to a network or a mic —
that's providers/interfaces' job.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- LLM provider selection -------------------------------------------------
    api_backend: str = Field("claude", alias="API_BACKEND")  # claude|openai|mistral|ollama
    claude_bin: str = Field("claude", alias="JARVIS_CLAUDE_BIN")
    openai_api_key: SecretStr = Field(SecretStr(""), alias="OPENAI_API_KEY")
    openai_model: str = Field("gpt-4o-mini", alias="OPENAI_MODEL")
    mistral_api_key: SecretStr = Field(SecretStr(""), alias="MISTRAL_API_KEY")
    mistral_model: str = Field("mistral-large-latest", alias="MISTRAL_MODEL")
    ollama_host: str = Field("http://localhost:11434", alias="OLLAMA_HOST")
    ollama_model: str = Field("llama3.1", alias="OLLAMA_MODEL")

    # --- voice backend selection -------------------------------------------------
    voice_stt_backend: str = Field("whisper_local", alias="VOICE_STT_BACKEND")  # whisper_local|elevenlabs
    voice_tts_backend: str = Field("piper_local", alias="VOICE_TTS_BACKEND")  # piper_local|elevenlabs|say
    whisper_model_size: str = Field("small", alias="WHISPER_MODEL_SIZE")
    piper_voice: str = Field("fr_FR-siwis-medium", alias="PIPER_VOICE")
    jarvis_say_voice: str = Field("Thomas", alias="JARVIS_SAY_VOICE")

    # --- ElevenLabs (kept as an opt-in backend, not the default anymore) --------
    elevenlabs_api_key: SecretStr = Field(SecretStr(""), alias="ELEVENLABS_API_KEY")
    elevenlabs_voice_id: str = Field("", alias="ELEVENLABS_VOICE_ID")
    elevenlabs_model_id: str = Field("eleven_multilingual_v2", alias="ELEVENLABS_MODEL_ID")
    elevenlabs_output_format: str = Field("mp3_44100_128", alias="ELEVENLABS_OUTPUT_FORMAT")

    # --- LiveKit -----------------------------------------------------------------
    livekit_url: str = Field("ws://127.0.0.1:7880", alias="LIVEKIT_URL")
    livekit_api_key: str = Field("devkey", alias="LIVEKIT_API_KEY")
    livekit_api_secret: SecretStr = Field(SecretStr("secret"), alias="LIVEKIT_API_SECRET")

    # --- skills --------------------------------------------------------------------
    # Fail-closed by default: an unvalidated skill's SYSTEM_PROMPT is not
    # trusted into the live prompt until it passes its Docker sandbox
    # self-test. Set to false only for local dev before Docker is installed.
    skills_sandbox_enabled: bool = Field(True, alias="SKILLS_SANDBOX_ENABLED")

    # --- audio device / dashboard --------------------------------------------------
    input_device: str = Field("", alias="JARVIS_INPUT_DEVICE")
    audio_output_match: str = Field("", alias="JARVIS_AUDIO_OUTPUT_MATCH")
    dashboard_port: int = Field(8765, alias="JARVIS_DASHBOARD_PORT")
    debug: bool = Field(False, alias="JARVIS_DEBUG")

    # --- report cache --------------------------------------------------------------
    report_cache_dir: str = Field("", alias="JARVIS_REPORT_CACHE_DIR")
    report_cache_enabled: bool = Field(True, alias="JARVIS_REPORT_CACHE_ENABLED")

    # --- double-clap morning routine ------------------------------------------------
    spotify_uri: str = Field("", alias="SPOTIFY_URI")
    tradingview_url_gold: str = Field("", alias="TRADINGVIEW_URL_GOLD")
    tradingview_url_dxy: str = Field("", alias="TRADINGVIEW_URL_DXY")
    tradingview_url_nasdaq: str = Field("", alias="TRADINGVIEW_URL_NASDAQ")

    @property
    def cache_dir(self) -> Path:
        d = PROJECT_ROOT / ".cache"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def skills_dir(self) -> Path:
        return PROJECT_ROOT / "skills"

    @property
    def alerts_path(self) -> Path:
        return PROJECT_ROOT / "config" / "jarvis_alerts.json"


settings = Settings()
