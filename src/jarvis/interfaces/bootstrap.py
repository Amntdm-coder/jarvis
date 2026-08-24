"""L3 — composition root, ported from jarvis.py's `main()` thread layout:
resolves the shared input device once, starts the dashboard/voice-agent/
alerts-loop/startup-briefing threads, then blocks the calling thread on the
double-clap listener (mirroring `main()`'s own blocking `sd.InputStream`
read loop). `__main__.py` calls `bootstrap.run() -> int`.
"""

from __future__ import annotations

import logging
import threading
import time
import webbrowser

from jarvis.capabilities.tools.alerts import run_alerts_loop
from jarvis.engine.briefing import run_startup_briefing
from jarvis.engine.double_clap import run_double_clap_listener
from jarvis.interfaces import api, voice_agent
from jarvis.kernel.events import shutdown_event
from jarvis.kernel.settings import settings
from jarvis.providers.audio.device import choose_input_device

log = logging.getLogger("jarvis.interfaces.bootstrap")


def _open_dashboard_when_ready(url: str) -> None:
    """The dashboard thread needs a moment to bind its port; poll briefly
    rather than guessing a fixed sleep, so the browser doesn't race a
    connection-refused on a slow boot."""
    import urllib.request

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline and not shutdown_event.is_set():
        try:
            urllib.request.urlopen(url, timeout=0.5)
            webbrowser.open(url)
            return
        except Exception:
            time.sleep(0.3)
    log.warning("Dashboard never came up within 15s; not auto-opening browser.")


def run() -> int:
    blocksize = int(48000 * 40 / 1000)  # matches engine.double_clap's SAMPLE_RATE/BLOCK_MS
    device = choose_input_device(blocksize)

    threading.Thread(target=api.run, daemon=True, name="jarvis-dashboard").start()
    dashboard_url = f"http://127.0.0.1:{settings.dashboard_port}/"
    threading.Thread(
        target=_open_dashboard_when_ready, args=(dashboard_url,), daemon=True, name="jarvis-dashboard-opener"
    ).start()
    voice_thread = threading.Thread(
        target=voice_agent.run, args=(device,), daemon=True, name="jarvis-voice-agent"
    )
    voice_thread.start()
    threading.Thread(target=run_startup_briefing, daemon=True, name="jarvis-startup-briefing").start()
    threading.Thread(target=run_alerts_loop, daemon=True, name="jarvis-alerts").start()

    try:
        return run_double_clap_listener(device)
    finally:
        shutdown_event.set()
        voice_thread.join(timeout=2.0)
