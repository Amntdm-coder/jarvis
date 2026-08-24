"""L1 — market data via yfinance, ported unchanged from jarvis.py's
`fetch_market_data()`/`fetch_intraday_series()`. Used by both the dashboard
(interfaces/api.py) and the market briefing/alerts (Phase 6)."""

from __future__ import annotations

import logging

import yfinance as yf

log = logging.getLogger("jarvis.capabilities.tools.market_data")

# Futures, not cash indices (matches what's traded).
MARKET_SYMBOLS = {
    "S&P 500": "ES=F",
    "Dow Jones": "YM=F",
    "Nasdaq": "NQ=F",
    "Or": "GC=F",
    "EUR/USD": "EURUSD=X",
}
# Macro risk gauges, reported separately (no simple pct-change framing).
VIX_SYMBOL = "^VIX"
US10Y_SYMBOL = "^TNX"


def fetch_market_data() -> dict[str, tuple[float, float]]:
    """name -> (last, pct_change_vs_prev_close)."""
    symbols = list(MARKET_SYMBOLS.values()) + [VIX_SYMBOL, US10Y_SYMBOL]
    out: dict[str, tuple[float, float]] = {}
    try:
        df = yf.download(
            symbols, period="5d", interval="1d", progress=False, group_by="ticker", auto_adjust=True
        )
    except Exception as e:
        log.warning("yfinance download failed: %s", e)
        return out
    all_symbols = dict(MARKET_SYMBOLS, VIX=VIX_SYMBOL, US10Y=US10Y_SYMBOL)
    for name, sym in all_symbols.items():
        try:
            closes = df[sym]["Close"].dropna()
            if len(closes) < 2:
                continue
            last = float(closes.iloc[-1])
            prev = float(closes.iloc[-2])
            pct = (last - prev) / prev * 100.0
            out[name] = (last, pct)
        except Exception as e:
            log.warning("Could not parse market data for %s: %s", name, e)
    return out


def fetch_intraday_series() -> dict[str, list[float]]:
    """name -> last ~60 intraday (5-minute) closes for the current session."""
    all_symbols = dict(MARKET_SYMBOLS, VIX=VIX_SYMBOL, US10Y=US10Y_SYMBOL)
    out: dict[str, list[float]] = {}
    try:
        df = yf.download(
            list(all_symbols.values()), period="1d", interval="5m", progress=False,
            group_by="ticker", auto_adjust=True,
        )
    except Exception as e:
        log.warning("yfinance intraday download failed: %s", e)
        return out
    for name, sym in all_symbols.items():
        try:
            closes = df[sym]["Close"].dropna()
            if closes.empty:
                continue
            out[name] = [round(float(v), 4) for v in closes.tail(60)]
        except Exception as e:
            log.warning("Could not parse intraday data for %s: %s", name, e)
    return out
