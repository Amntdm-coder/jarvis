"""L1 — lightweight memory kernel: a SQLite `facts` table plus two
operations (extract after a turn, recall before a turn). No embeddings/
vector DB — recency + keyword overlap is enough for a single-user assistant
with a small fact store; revisit only if that proves insufficient.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from contextlib import closing

from jarvis.kernel.schemas import Fact, VoiceTurn
from jarvis.kernel.settings import settings
from jarvis.providers.llm.base import LLMProvider

log = logging.getLogger("jarvis.providers.memory")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'voice',
    confidence REAL NOT NULL DEFAULT 1.0,
    created_at REAL NOT NULL
);
"""

_STOPWORDS = {
    "le", "la", "les", "de", "des", "du", "un", "une", "et", "est", "que",
    "qui", "pour", "dans", "sur", "avec", "je", "tu", "il", "elle", "on",
    "nous", "vous", "ils", "ce", "cette", "mon", "ma", "mes", "ton", "ta",
    "the", "a", "an", "of", "to", "is", "are", "and", "in", "on", "for",
}


def _db_path():
    return settings.cache_dir / "jarvis_memory.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.execute(_SCHEMA)
    return conn


def store_fact(fact: Fact) -> None:
    with closing(_connect()) as conn:
        conn.execute(
            "INSERT INTO facts (text, source, confidence, created_at) VALUES (?, ?, ?, ?)",
            (fact.text, fact.source, fact.confidence, fact.created_at),
        )
        conn.commit()


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zàâäéèêëïîôöùûüç0-9]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in _STOPWORDS}


def query_facts(query: str, limit: int = 5) -> list[Fact]:
    q_words = _keywords(query)
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT text, source, confidence, created_at FROM facts ORDER BY created_at DESC LIMIT 200"
        ).fetchall()

    now = time.time()
    scored: list[tuple[float, Fact]] = []
    for text, source, confidence, created_at in rows:
        overlap = len(q_words & _keywords(text))
        age_days = max((now - created_at) / 86400.0, 0.0)
        recency = 1.0 / (1.0 + age_days)
        score = overlap * 2.0 + recency
        scored.append((score, Fact(text=text, source=source, confidence=confidence, created_at=created_at)))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [fact for _, fact in scored[:limit]]


_EXTRACT_PROMPT = (
    "Voici un échange vocal avec l'utilisateur. Extrais uniquement les faits "
    "DURABLES et réutilisables (préférences, contraintes, infos personnelles "
    "récurrentes) — pas les questions ponctuelles ni les réponses factuelles "
    "génériques. Réponds avec un tableau JSON de chaînes, vide si rien à "
    "retenir. Aucun texte autour du JSON.\n\n"
    "Question: {question}\nRéponse: {reply}\n\nJSON:"
)


def extract_facts(turn: VoiceTurn, llm: LLMProvider) -> list[Fact]:
    if not turn.question or not turn.reply:
        return []
    raw = llm.complete(_EXTRACT_PROMPT.format(question=turn.question, reply=turn.reply))
    if not raw:
        return []
    try:
        start, end = raw.index("["), raw.rindex("]") + 1
        items = json.loads(raw[start:end])
    except (ValueError, json.JSONDecodeError):
        log.warning("Could not parse fact-extraction output: %r", raw[:200])
        return []

    facts = [Fact(text=str(item).strip(), source="voice") for item in items if str(item).strip()]
    for fact in facts:
        store_fact(fact)
    return facts
