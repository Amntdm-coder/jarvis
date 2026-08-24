"""Voice-command bridge for `interfaces/ui` views — same case-insensitive
substring-trigger approach as `capabilities/skills/loader.py::
find_matching_skills` (and jarvis-skills' own keyword triggers), not a new
LLM tool-calling loop. `engine.gateway.run_turn()` checks this before
building an LLM prompt so pure UI control never needs a model round-trip.

Dispatches straight to `providers.ui.registry.broadcast_event()` (L1) —
deliberately not through `interfaces/ui/views/system_monitor.py`'s own
`execute()`, since that lives in L3 and this module (L1) must not import
downward into interfaces per the layering `[[jarvis-rewrite]]` established.
"""

from __future__ import annotations

import unicodedata

from jarvis.providers.ui.registry import broadcast_event

# (trigger_keywords, view_id, action, params)
# Both "system monitor" (as typed) and "systeme monitor" (how French Whisper
# actually transcribes the English loanword "System" — "système") are listed
# explicitly: folding accents alone isn't enough since "système" gains an
# extra trailing "e" that breaks the substring match against "system ".
VIEW_VOICE_COMMANDS: list[tuple[list[str], str, str, dict]] = [
    (["montre le system monitor", "montre le systeme monitor", "affiche le cockpit",
      "montre les metriques", "affiche le system monitor", "affiche le systeme monitor",
      "montre le cockpit"], "system-monitor", "show", {}),
    (["cache le system monitor", "cache le systeme monitor", "masque le cockpit",
      "cache le cockpit", "masque le system monitor", "masque le systeme monitor"],
     "system-monitor", "hide", {}),
    (["actualise le cockpit", "rafraichis le system monitor", "rafraichis le systeme monitor",
      "actualise le system monitor", "actualise le systeme monitor"], "system-monitor", "refresh", {}),
]


def _fold(text: str) -> str:
    """Strip accents and lowercase, so "système" and "system" match the
    same way — French Whisper transcriptions accent words ("système",
    "métriques") that our ASCII keyword list never anticipated, and that
    silently failing to match meant a slow LLM round-trip instead of the
    instant view-command reply, which raced the voice session's idle
    timeout and crashed TTS playout ("InvalidState - failed to capture
    frame")."""
    normalized = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in normalized if not unicodedata.combining(c))


def match_view_command(question: str) -> tuple[str, str, dict] | None:
    q = _fold(question)
    for keywords, view_id, action, params in VIEW_VOICE_COMMANDS:
        if any(_fold(kw) in q for kw in keywords):
            return view_id, action, params
    return None


def dispatch_view_command(view_id: str, action: str, params: dict) -> None:
    if action == "show":
        broadcast_event({"event": "show_view", "view": view_id, "params": params})
    elif action == "hide":
        broadcast_event({"event": "hide_view", "view": view_id})
    else:
        broadcast_event({"event": "view_command", "view": view_id, "command": action, "params": params})
