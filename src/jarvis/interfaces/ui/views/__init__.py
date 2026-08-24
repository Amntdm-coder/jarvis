"""Python-side view definitions: each module here declares a `ViewMeta`
(id, name, glyph, description, commands) used by `interfaces.ui.chrome` to
render script tags for the chrome shell. Voice-triggered control dispatches
straight to `providers.ui.registry.broadcast_event` via
`capabilities/tools/views.py::dispatch_view_command` — see that module for
the actual show/hide/command bridge.
"""

from __future__ import annotations

from jarvis.interfaces.ui.views import system_monitor

ALL = {system_monitor.META.id: system_monitor}
