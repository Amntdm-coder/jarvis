"""L1 — Spotify control via AppleScript, ported unchanged from jarvis.py's
`play_spotify_album()`/`pause_spotify()`/`spotify_is_playing()`/
`resume_spotify()`."""

from __future__ import annotations

import logging
import time

from jarvis.capabilities.tools._applescript import run_osascript

log = logging.getLogger("jarvis.capabilities.tools.spotify")


def play_spotify_album(uri: str) -> None:
    uri = uri.strip()
    if not uri:
        return
    # Escape backslashes/quotes before splicing into the AppleScript string
    # literal below — uri ultimately comes from settings (.env) but this
    # keeps the call safe regardless of how it's sourced.
    escaped_uri = uri.replace("\\", "\\\\").replace('"', '\\"')
    script = f'''
    tell application "Spotify"
        activate
        play track "{escaped_uri}"
    end tell
    '''
    r = run_osascript(script)
    if r.returncode != 0:
        log.warning("Could not start Spotify playback: %s", r.stderr.strip())


def spotify_is_playing() -> bool:
    r = run_osascript('tell application "Spotify" to player state as string')
    return r.returncode == 0 and r.stdout.strip() == "playing"


def pause_spotify() -> None:
    for _ in range(3):
        r = run_osascript('tell application "Spotify" to pause')
        if r.returncode != 0:
            log.warning("Could not pause Spotify: %s", r.stderr.strip())
            return
        time.sleep(0.3)
        if not spotify_is_playing():
            return
    log.warning("Spotify still reports playing after 3 pause attempts.")


def resume_spotify() -> None:
    r = run_osascript('tell application "Spotify" to play')
    if r.returncode != 0:
        log.warning("Could not resume Spotify: %s", r.stderr.strip())
