"""L3 — FastAPI dashboard. Serves the `interfaces.ui` views shell (chrome +
system-monitor view, replacing the old inline HTML dashboard) plus the
`/ws/ui` control-channel WebSocket views listen on for voice-triggered
show/hide/command events. A background thread refreshes the market/
headlines/intraday cache every `DASHBOARD_REFRESH_S` seconds so requests
never block on network I/O. Alert checking is wired in separately by
`engine`/Phase 6, not here — this module's only job is serving the UI.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path

import psutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from jarvis.capabilities.tools.headlines import fetch_top_headlines
from jarvis.capabilities.tools.market_data import fetch_intraday_series, fetch_market_data
from jarvis.interfaces.ui import chrome
from jarvis.interfaces.ui.views import ALL as ALL_VIEWS
from jarvis.providers.ui import registry
from jarvis.kernel.events import get_state

log = logging.getLogger("jarvis.interfaces.api")

_BOOT_TIME = time.time()
_VIEWS_STATIC_DIR = Path(__file__).parent / "ui" / "views" / "static"

for _view_module in ALL_VIEWS.values():
    registry.register_view(_view_module.META)

DASHBOARD_REFRESH_S = 60.0

_cache_lock = threading.Lock()
_cache: dict = {"updated_at": None, "market": {}, "headlines": [], "intraday": {}}

app = FastAPI(title="Jarvis Dashboard")


@app.on_event("startup")
async def _capture_event_loop() -> None:
    registry.set_event_loop(asyncio.get_running_loop())


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return chrome.render_shell()


@app.get("/views/{view_id}/view.js")
async def view_script(view_id: str) -> PlainTextResponse:
    path = (_VIEWS_STATIC_DIR / f"{view_id}.js").resolve()
    if _VIEWS_STATIC_DIR not in path.parents or not path.is_file():
        return PlainTextResponse("// unknown view", status_code=404)
    return PlainTextResponse(path.read_text(), media_type="application/javascript")


@app.websocket("/ws/ui")
async def ws_ui(ws: WebSocket) -> None:
    await registry.connect(ws)
    try:
        while True:
            await ws.receive_text()  # views are push-only for now; drain to detect disconnects
    except WebSocketDisconnect:
        pass
    finally:
        registry.disconnect(ws)


@app.get("/api/data")
async def api_data() -> JSONResponse:
    with _cache_lock:
        return JSONResponse(dict(_cache))


@app.get("/api/status")
async def api_status() -> JSONResponse:
    return JSONResponse({"state": get_state()})


@app.get("/api/system/perf")
async def api_system_perf() -> JSONResponse:
    return JSONResponse(
        {
            "cpu_pct": psutil.cpu_percent(interval=None),
            "ram_pct": psutil.virtual_memory().percent,
            "disk_pct": psutil.disk_usage("/").percent,
            "uptime_s": time.time() - _BOOT_TIME,
        }
    )


def _refresh_cache_loop() -> None:
    while True:
        try:
            market = fetch_market_data()
            headlines = fetch_top_headlines()
            intraday = fetch_intraday_series()
            with _cache_lock:
                _cache["market"] = market
                _cache["headlines"] = headlines
                _cache["intraday"] = intraday
                _cache["updated_at"] = time.time()
        except Exception as e:
            log.warning("Dashboard refresh failed: %s", e)
        time.sleep(DASHBOARD_REFRESH_S)


def start_refresh_thread() -> None:
    threading.Thread(target=_refresh_cache_loop, daemon=True, name="jarvis-dashboard-refresh").start()


def run(host: str = "127.0.0.1", port: int | None = None) -> None:
    """Blocking entry point — call from a dedicated thread in bootstrap."""
    import uvicorn

    from jarvis.kernel.settings import settings

    start_refresh_thread()
    log.info("Dashboard listening on http://%s:%d/", host, port or settings.dashboard_port)
    uvicorn.run(app, host=host, port=port or settings.dashboard_port, log_level="warning")
