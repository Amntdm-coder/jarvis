"""System Monitor — first real view, matching jarvis-skills' own example:
a cockpit of radial gauges (CPU/RAM/disk) plus the market/headlines/status
data the plain dashboard already showed. Frontend lives at
`ui/views/static/system-monitor.js`; voice control is dispatched via
`capabilities/tools/views.py::dispatch_view_command` (L1), not from here,
so this module only declares the view's metadata for the chrome shell.
"""

from __future__ import annotations

from jarvis.providers.ui.registry import ViewMeta

META = ViewMeta(
    id="system-monitor",
    name="System Monitor",
    glyph="SYS",
    description="Cockpit temps réel — jauges CPU/RAM/disque, marché, alertes.",
    commands=["show", "hide", "focus_metric", "overview", "refresh"],
)
