(function () {
  const ID = 'system-monitor';
  const STATE_LABELS = { idle: 'Veille', listening: 'Écoute', thinking: 'Réflexion', speaking: 'Réponse' };

  let container = null;
  let timers = [];
  let focused = null;

  function ensureContainer() {
    if (container) return container;
    container = document.createElement('div');
    container.id = 'view-' + ID;
    container.style.cssText = 'position:fixed;inset:0;padding:24px;overflow:auto;';
    container.innerHTML = `
      <h1 style="font-size:15px;letter-spacing:.2em;text-transform:uppercase;color:var(--accent);
                 margin:0 0 20px;display:flex;align-items:center;gap:10px;">
        Jarvis
        <span style="display:flex;align-items:center;gap:6px;font-size:11px;letter-spacing:.05em;
                     text-transform:none;color:var(--fg-1);">
          <span id="sm-dot" style="width:8px;height:8px;border-radius:50%;background:var(--fg-2);
                display:inline-block;"></span>
          <span id="sm-status-label">Veille</span>
        </span>
        <span id="sm-clock" style="margin-left:auto;color:var(--fg-1);font-size:13px;"></span>
      </h1>
      <div id="sm-gauges" style="display:flex;gap:20px;margin-bottom:24px;"></div>
      <div id="sm-grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:14px;"></div>
      <div style="margin-top:26px;">
        <h2 style="font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:var(--fg-1);">Headlines</h2>
        <ul id="sm-news" style="margin:6px 0;padding-left:18px;font-size:13px;color:var(--fg-0);"></ul>
      </div>
      <div id="sm-updated" style="margin-top:20px;font-size:11px;color:var(--fg-2);"></div>
    `;
    document.getElementById('jarvis-root').appendChild(container);
    return container;
  }

  function gaugeColor(pct) {
    if (pct >= 80) return 'var(--down)';
    if (pct >= 55) return 'var(--gold)';
    return 'var(--accent)';
  }

  function radialGauge(id, label, pct) {
    const r = 34, c = 2 * Math.PI * r;
    const offset = c - (Math.min(pct, 100) / 100) * c;
    const scale = focused === id ? 1.35 : 1;
    return `
      <div data-metric="${id}" style="text-align:center;transition:transform .2s;transform:scale(${scale});">
        <svg width="90" height="90" viewBox="0 0 90 90">
          <circle cx="45" cy="45" r="${r}" fill="none" stroke="var(--line-1)" stroke-width="7"/>
          <circle cx="45" cy="45" r="${r}" fill="none" stroke="${gaugeColor(pct)}" stroke-width="7"
                  stroke-dasharray="${c}" stroke-dashoffset="${offset}" stroke-linecap="round"
                  transform="rotate(-90 45 45)"/>
          <text x="45" y="50" text-anchor="middle" fill="var(--fg-0)" font-size="16"
                font-family="SF Mono, Menlo, monospace">${Math.round(pct)}%</text>
        </svg>
        <div style="font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:var(--fg-1);margin-top:4px;">${label}</div>
      </div>`;
  }

  function sparkline(values) {
    if (!values || values.length < 2) return '';
    const w = 160, h = 34, pad = 2;
    const min = Math.min(...values), max = Math.max(...values);
    const range = (max - min) || 1;
    const step = (w - pad * 2) / (values.length - 1);
    const pts = values.map((v, i) =>
      (pad + i * step).toFixed(1) + ',' + (h - pad - ((v - min) / range) * (h - pad * 2)).toFixed(1)
    ).join(' ');
    const color = values[values.length - 1] >= values[0] ? 'var(--up)' : 'var(--down)';
    return `<svg width="${w}" height="${h}"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.5"/></svg>`;
  }

  async function refreshPerf() {
    try {
      const r = await fetch('/api/system/perf');
      const d = await r.json();
      const gauges = document.getElementById('sm-gauges');
      if (!gauges) return;
      gauges.innerHTML =
        radialGauge('cpu', 'CPU', d.cpu_pct) +
        radialGauge('ram', 'RAM', d.ram_pct) +
        radialGauge('disk', 'Disque', d.disk_pct);
    } catch (e) { /* keep last good render on transient fetch errors */ }
  }

  async function refreshStatus() {
    try {
      const r = await fetch('/api/status');
      const d = await r.json();
      const dot = document.getElementById('sm-dot');
      if (!dot) return;
      dot.style.background = { idle: 'var(--fg-2)', listening: 'var(--accent)',
        thinking: 'var(--gold)', speaking: 'var(--up)' }[d.state] || 'var(--fg-2)';
      document.getElementById('sm-status-label').textContent = STATE_LABELS[d.state] || d.state;
    } catch (e) { /* keep last good render */ }
  }

  async function refreshData() {
    try {
      const r = await fetch('/api/data');
      const d = await r.json();
      const grid = document.getElementById('sm-grid');
      if (!grid) return;
      grid.innerHTML = '';
      for (const [name, [last, pct]] of Object.entries(d.market || {})) {
        const cls = pct > 0.05 ? 'var(--up)' : pct < -0.05 ? 'var(--down)' : 'var(--fg-0)';
        const card = document.createElement('div');
        card.style.cssText = 'background:var(--bg-1);border:1px solid var(--line-1);border-radius:8px;padding:14px 16px;';
        card.innerHTML = `<div style="font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:var(--fg-1);">${name}</div>
          <div style="font-size:24px;margin-top:6px;color:${cls};">${last.toLocaleString(undefined, { maximumFractionDigits: 2 })}
          <span style="font-size:14px">(${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)</span></div>
          ${sparkline((d.intraday || {})[name])}`;
        grid.appendChild(card);
      }
      const news = document.getElementById('sm-news');
      news.innerHTML = '';
      for (const h of (d.headlines || [])) {
        const li = document.createElement('li');
        li.textContent = h;
        news.appendChild(li);
      }
      const updated = document.getElementById('sm-updated');
      updated.textContent = d.updated_at ? ('Updated ' + new Date(d.updated_at * 1000).toLocaleTimeString()) : '';
    } catch (e) { /* keep last good render */ }
  }

  function tickClock() {
    const el = document.getElementById('sm-clock');
    if (el) el.textContent = new Date().toLocaleTimeString();
  }

  function clearTimers() {
    for (const t of timers) clearInterval(t);
    timers = [];
  }

  Jarvis.views.register(ID, {
    show(params) {
      ensureContainer().style.display = 'block';
      if (timers.length) return; // already running — idempotent
      tickClock(); refreshPerf(); refreshStatus(); refreshData();
      timers.push(setInterval(tickClock, 1000));
      timers.push(setInterval(refreshPerf, 1500));
      timers.push(setInterval(refreshStatus, 1000));
      timers.push(setInterval(refreshData, 30000));
    },
    hide() {
      clearTimers();
      if (container) container.style.display = 'none';
    },
    command(cmd, params) {
      if (cmd === 'refresh') {
        refreshPerf(); refreshStatus(); refreshData();
      } else if (cmd === 'focus_metric') {
        focused = (params && params.metric) || null;
        refreshPerf();
      } else if (cmd === 'overview') {
        focused = null;
        refreshPerf();
      }
    },
  });
})();
