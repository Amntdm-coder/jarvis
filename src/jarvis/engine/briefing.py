"""L2 — market briefing text assembly + spoken delivery, ported unchanged
from jarvis.py's `build_market_report()`/`_trend_word()`/`_fmt_thousands()`/
`run_startup_briefing()`."""

from __future__ import annotations

import logging

from jarvis.capabilities.tools.headlines import fetch_top_headlines
from jarvis.capabilities.tools.market_data import fetch_market_data
from jarvis.providers.audio.playback import speak_market_report

log = logging.getLogger("jarvis.engine.briefing")

# Exactly one French line and one English line, as requested.
FRENCH_MOTIVATION_LINE = (
    "Rappel : jamais plus de un pour cent de risque par trade, pas d'entrée sans "
    "setup clair, et c'est la discipline qui fait la différence sur la durée."
)
ENGLISH_MOTIVATION_LINE = "Discipline over talent."


def _trend_word(pct: float) -> str:
    if pct >= 0.5:
        return "en nette hausse"
    if pct > 0.05:
        return "en hausse"
    if pct <= -0.5:
        return "en nette baisse"
    if pct < -0.05:
        return "en baisse"
    return "stable"


def _fmt_thousands(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def build_market_report() -> str:
    data = fetch_market_data()
    parts: list[str] = ["Bonjour. Voici ton point macro avant l'ouverture."]

    for name in ("S&P 500", "Dow Jones", "Nasdaq"):
        if name in data:
            last, pct = data[name]
            parts.append(
                f"Le {name} est {_trend_word(pct)}, à {_fmt_thousands(last)} points, {pct:+.2f} pour cent."
            )
    if "Or" in data:
        last, pct = data["Or"]
        parts.append(
            f"L'or est {_trend_word(pct)}, à {_fmt_thousands(last)} dollars l'once, {pct:+.2f} pour cent."
        )
    if "EUR/USD" in data:
        last, pct = data["EUR/USD"]
        parts.append(f"L'EUR dollar est {_trend_word(pct)}, à {last:.4f}, {pct:+.2f} pour cent.")
    if "US10Y" in data:
        last, pct = data["US10Y"]
        parts.append(f"Le taux à dix ans américain est {_trend_word(pct)}, à {last:.2f} pour cent.")
    if "VIX" in data:
        last, pct = data["VIX"]
        mood = "la nervosité remonte sur les marchés" if last >= 20 else "le marché reste calme"
        parts.append(f"Le VIX est à {last:.1f}, {mood}.")

    if not data:
        parts.append("Je n'ai pas pu récupérer les données de marché ce matin.")

    headlines = fetch_top_headlines()
    if headlines:
        parts.append("Les actus qui peuvent bouger le marché aujourd'hui :")
        ordinals = ["Premièrement,", "Deuxièmement,", "Troisièmement,"]
        for ordinal, title in zip(ordinals, headlines):
            parts.append(f"{ordinal} {title}.")

    parts.append(FRENCH_MOTIVATION_LINE)
    parts.append(ENGLISH_MOTIVATION_LINE)
    return " ".join(parts)


def run_startup_briefing() -> None:
    """Speaks the market report once, automatically, shortly after Jarvis
    launches — independent of the double-clap trigger."""
    try:
        report = build_market_report()
    except Exception as e:
        log.warning("Could not build startup market report: %s", e)
        return
    speak_market_report(report)
