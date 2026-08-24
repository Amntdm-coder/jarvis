"""L1 — morning-routine app launching/positioning, ported unchanged from
jarvis.py's `open_terminal_with_claude()`/`open_brave_tradingview()`/
`open_mail()`."""

from __future__ import annotations

import logging
import os
import subprocess
import time

from jarvis.capabilities.tools._applescript import run_osascript
from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.capabilities.tools.apps")

BRAVE_BIN = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"

# Futures (continuous contracts), not cash indices.
TRADINGVIEW_URLS = [
    settings.tradingview_url_nasdaq.strip() or "https://www.tradingview.com/chart/?symbol=CME_MINI%3ANQ1%21",
    settings.tradingview_url_gold.strip() or "https://www.tradingview.com/chart/?symbol=COMEX%3AGC1%21",
    settings.tradingview_url_dxy.strip() or "https://www.tradingview.com/chart/?symbol=ICEUS%3ADX1%21",
]


def open_terminal_with_claude(screen: dict | None) -> None:
    bounds = ""
    if screen is not None:
        x0, y0 = int(screen["x"]), int(screen["y"])
        x1, y1 = int(screen["x"] + screen["w"]), int(screen["y"] + screen["h"])
        bounds = f"\n        set bounds of front window to {{{x0}, {y0}, {x1}, {y1}}}"
    script = f'''
    tell application "Terminal"
        activate
        do script "claude"{bounds}
    end tell
    '''
    r = run_osascript(script)
    if r.returncode != 0:
        log.warning("Could not open/position Terminal: %s", r.stderr.strip())


def open_brave_tradingview(screen: dict | None) -> None:
    if not os.path.isfile(BRAVE_BIN):
        log.warning("Brave not found at %s", BRAVE_BIN)
        return
    dashboard_url = f"http://127.0.0.1:{settings.dashboard_port}/"
    args = [BRAVE_BIN, "--new-window", *TRADINGVIEW_URLS, dashboard_url]
    try:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    r = run_osascript(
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
    r = run_osascript(f'tell application "Mail" to set bounds of front window to {{{x}, {y}, {x1}, {y1}}}')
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
    r2 = run_osascript(script2)
    if r2.returncode != 0:
        log.warning(
            "Could not position Mail window (grant Accessibility access to the app "
            "running this script in System Settings > Privacy & Security > "
            "Accessibility): %s",
            r2.stderr.strip(),
        )
