"""L1 — screen geometry + audio output device switching, ported unchanged
from jarvis.py's `get_screens()`/`pick_builtin_and_external()`/
`force_audio_output_to_builtin()`."""

from __future__ import annotations

import logging
import subprocess

from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.capabilities.tools.desktop")

try:
    import Quartz
except ImportError:  # pragma: no cover - optional dependency
    Quartz = None


def get_screens() -> list[dict]:
    """Screens in global display coordinates (top-left origin, y-down) — same
    space AppleScript window `bounds` expects."""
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


def pick_builtin_and_external(screens: list[dict]) -> tuple[dict | None, dict | None]:
    builtin = next((s for s in screens if s["builtin"]), None)
    if builtin is None and screens:
        builtin = screens[0]
    external = next((s for s in screens if s is not builtin), None)
    return builtin, external


def force_audio_output_to_builtin() -> None:
    if not settings.audio_output_match.strip():
        return
    try:
        out = subprocess.run(
            ["SwitchAudioSource", "-a", "-t", "output"], capture_output=True, text=True, timeout=5
        )
        if out.returncode != 0:
            return
        needle = settings.audio_output_match.strip().lower()
        target = next((line.strip() for line in out.stdout.splitlines() if needle in line.lower()), None)
        if not target:
            log.warning("No audio output device matched %r; leaving output as-is.", settings.audio_output_match)
            return
        subprocess.run(["SwitchAudioSource", "-s", target], capture_output=True, text=True, timeout=5)
        log.info("Audio output forced to: %s", target)
    except FileNotFoundError:
        log.warning("SwitchAudioSource not found (brew install switchaudio-osx) — audio output not forced.")
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Could not set audio output device: %s", e)
