"""L3 — pluggable full-screen "views" UI, mirroring jarvis-skills' views/
pattern: a shared chrome shell (`chrome.py`) hosts one or more views
(`views/`), each registered client-side via `Jarvis.views.register(id, {
show, hide, command, meta})` and controllable from the backend (voice
commands, alerts, ...) by pushing `show_view`/`hide_view`/`view_command`
events over the `/ws/ui` WebSocket — see `registry.py`.
"""

from __future__ import annotations
