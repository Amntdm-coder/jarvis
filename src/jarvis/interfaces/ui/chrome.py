"""Builds the shell page: design tokens, the `Jarvis.views` runtime (ported
from jarvis-skills' TEMPLATE `view.js` contract — `register`/`show`/`hide`/
`command`), and the `/ws/ui` client that dispatches server-pushed
`show_view`/`hide_view`/`view_command` events to the right registered view.
Each view's own `view.js` (served by `interfaces/api.py` from
`ui/views/static/`) is loaded as a plain script tag and calls
`Jarvis.views.register()` on load.
"""

from __future__ import annotations

from jarvis.providers.ui.registry import list_views

DEFAULT_VIEW = "system-monitor"

_CSS = """
:root {
  --bg-0:#05070a; --bg-1:#0c1119; --fg-0:#c9e6ff; --fg-1:#6b93b0; --fg-2:#3c5266;
  --line-1:#16202c; --accent:#4fd1ff; --gold:#f5c542; --up:#3ddc84; --down:#ff5c5c;
}
* { box-sizing:border-box; }
html, body { margin:0; padding:0; background:var(--bg-0); color:var(--fg-0);
  font-family:"SF Mono", Menlo, monospace; height:100%; overflow:hidden; }
#jarvis-root { position:fixed; inset:0; }
"""

_RUNTIME_JS = """
window.Jarvis = window.Jarvis || {};
Jarvis.views = (function () {
  const registry = {};
  const visible = new Set();
  function register(id, impl) { registry[id] = impl; }
  function show(id, params) {
    const v = registry[id];
    if (!v) { console.warn('[jarvis-ui] show: unknown view', id); return; }
    v.show(params || {});
    visible.add(id);
  }
  function hide(id) {
    const v = registry[id];
    if (!v) return;
    v.hide();
    visible.delete(id);
  }
  function command(id, cmd, params) {
    const v = registry[id];
    if (!v || typeof v.command !== 'function') return;
    v.command(cmd, params || {});
  }
  return { register, show, hide, command, isVisible: (id) => visible.has(id) };
})();

(function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
  const ws = new WebSocket(proto + location.host + '/ws/ui');
  ws.onmessage = (evt) => {
    let msg;
    try { msg = JSON.parse(evt.data); } catch (e) { return; }
    if (msg.event === 'show_view') Jarvis.views.show(msg.view, msg.params);
    else if (msg.event === 'hide_view') Jarvis.views.hide(msg.view);
    else if (msg.event === 'view_command') Jarvis.views.command(msg.view, msg.command, msg.params);
  };
  ws.onclose = () => setTimeout(connectWS, 2000);
  ws.onerror = () => ws.close();
})();
"""


def render_shell() -> str:
    view_scripts = "\n".join(
        f'  <script src="/views/{v.id}/view.js"></script>' for v in list_views()
    )
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Jarvis</title>
<style>{_CSS}</style>
</head>
<body>
  <div id="jarvis-root"></div>
  <script>{_RUNTIME_JS}</script>
{view_scripts}
  <script>
    window.addEventListener('load', function () {{
      if (Jarvis.views && Jarvis.views.show) {{
        Jarvis.views.show({DEFAULT_VIEW!r}, {{}});
      }}
    }});
  </script>
</body></html>"""
