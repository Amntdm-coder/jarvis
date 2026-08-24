"""Entry point: python -m jarvis.

Phase 0: just proves the package boots and settings load. Real
orchestration (providers, engine, interfaces) is wired up in
jarvis.interfaces.bootstrap as later phases land.
"""

from __future__ import annotations

import logging
import sys

from jarvis.kernel.settings import settings

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("jarvis")

# JARVIS_DEBUG is meant for jarvis's own DEBUG lines (clap-shape diagnostics,
# etc.) — third-party libraries are extremely chatty at DEBUG and drown those
# out, so pin them back to WARNING regardless of the global level.
for _noisy in ("yfinance", "urllib3", "httpx", "httpcore", "peewee", "asyncio"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


def main() -> int:
    log.info("Jarvis package scaffold booted (api_backend=%s, voice_stt=%s, voice_tts=%s).",
              settings.api_backend, settings.voice_stt_backend, settings.voice_tts_backend)
    try:
        from jarvis.interfaces.bootstrap import run
    except ImportError:
        log.info("interfaces.bootstrap not wired yet (later phase) — exiting cleanly.")
        return 0
    return run()


if __name__ == "__main__":
    sys.exit(main())
