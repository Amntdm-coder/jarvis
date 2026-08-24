"""L1 — market alert rules, ported from jarvis.py's `load_alert_rules()`/
`check_alerts()`. Spoken output goes through `providers.audio.playback`
instead of a direct `speak()` call.

`run_alerts_loop()` is new (not in jarvis.py, which called `check_alerts()`
straight from its dashboard-refresh loop) — Phase 5's `interfaces/api.py`
explicitly deferred alert-checking to Phase 6, so this owns its own
independent refresh/check cycle.
"""

from __future__ import annotations

import json
import logging
import time

from jarvis.capabilities.tools.market_data import fetch_market_data
from jarvis.kernel.settings import settings
from jarvis.providers.audio.playback import speak_blocking

log = logging.getLogger("jarvis.capabilities.tools.alerts")

_VALID_ALERT_SYMBOLS = {"S&P 500", "Dow Jones", "Nasdaq", "Or", "EUR/USD", "VIX", "US10Y"}
_VALID_ALERT_CONDITIONS = ("above", "below", "pct_above", "pct_below")

ALERTS_CHECK_INTERVAL_S = 60.0

_alert_state: dict[tuple, dict] = {}


def load_alert_rules() -> list[dict]:
    path = settings.alerts_path
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        log.warning("Could not read %s: %s", path, e)
        return []
    if not isinstance(raw, list):
        log.warning("%s must contain a JSON list of rules.", path)
        return []
    rules = []
    for rule in raw:
        if not isinstance(rule, dict):
            log.warning("Skipping invalid alert rule: %s", rule)
            continue
        symbol = rule.get("symbol")
        condition = rule.get("condition")
        if symbol not in _VALID_ALERT_SYMBOLS or condition not in _VALID_ALERT_CONDITIONS:
            log.warning("Skipping invalid alert rule: %s", rule)
            continue
        try:
            value = float(rule.get("value"))
            cooldown_min = float(rule.get("cooldown_min", 60))
        except (TypeError, ValueError):
            log.warning("Skipping alert rule with non-numeric value/cooldown: %s", rule)
            continue
        rules.append({"symbol": symbol, "condition": condition, "value": value, "cooldown_min": cooldown_min})
    return rules


def check_alerts(market: dict[str, tuple[float, float]]) -> None:
    """Edge-triggered: fires when a condition newly becomes true, or stays
    true past its cooldown (re-arms instead of firing every refresh cycle)."""
    for rule in load_alert_rules():
        symbol = rule["symbol"]
        if symbol not in market:
            continue
        last, pct = market[symbol]
        condition, value = rule["condition"], rule["value"]
        is_pct = condition.startswith("pct_")
        measured = pct if is_pct else last
        above = condition in ("above", "pct_above")
        crossed = measured > value if above else measured < value
        key = (symbol, condition, value)
        state = _alert_state.setdefault(key, {"active": False, "last_fired": 0.0})
        now = time.time()
        cooldown_s = rule["cooldown_min"] * 60.0
        if crossed and (not state["active"] or (now - state["last_fired"]) >= cooldown_s):
            direction = "au-dessus de" if above else "en dessous de"
            if is_pct:
                speak_blocking(
                    f"Alerte marché : {symbol} est passé {direction} {value:g}% "
                    f"sur la journée, actuellement à {pct:+.2f}%."
                )
            else:
                speak_blocking(f"Alerte marché : {symbol} est passé {direction} {value:g}, actuellement à {last:g}.")
            state["last_fired"] = now
        state["active"] = crossed


def run_alerts_loop() -> None:
    """Blocking loop: refetch market data and check alert rules on an
    interval until `kernel.events.shutdown_event` is set. Intended to run in
    its own daemon thread from bootstrap.py."""
    from jarvis.kernel.events import shutdown_event

    log.info("Alerts loop starting (interval=%.0fs).", ALERTS_CHECK_INTERVAL_S)
    while not shutdown_event.is_set():
        try:
            market = fetch_market_data()
            check_alerts(market)
        except Exception as e:
            log.warning("Alerts check failed: %s", e)
        shutdown_event.wait(ALERTS_CHECK_INTERVAL_S)
