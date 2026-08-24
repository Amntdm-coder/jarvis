"""L2 — orchestrates one text/voice turn: recall relevant facts, build the
prompt, call the active LLM provider, persist any durable facts from the
exchange. This is the single choke point every interface (voice agent,
future text/HTTP entrypoints) should call instead of talking to the LLM
provider directly — so memory and skill context stay consistent everywhere.
"""

from __future__ import annotations

import logging

from jarvis.capabilities.skills.loader import LoadedSkill, find_matching_skills, load_skills
from jarvis.capabilities.tools.views import dispatch_view_command, match_view_command
from jarvis.kernel.schemas import VoiceTurn
from jarvis.kernel.settings import settings
from jarvis.providers.llm.factory import get_llm_provider
from jarvis.providers.memory.sqlite_kernel import extract_facts, query_facts

log = logging.getLogger("jarvis.engine.gateway")

_NO_ANSWER = "Désolé, je n'ai pas pu obtenir de réponse."

_skills_cache: list[LoadedSkill] | None = None


def _get_skills() -> list[LoadedSkill]:
    """Skills are discovered/validated once (lazily, on first turn) and
    cached — re-running Docker sandbox validation on every turn would add
    container-startup latency to a live conversation."""
    global _skills_cache
    if _skills_cache is None:
        try:
            _skills_cache = load_skills(sandbox=settings.skills_sandbox_enabled)
        except Exception as e:
            log.warning("Skill loading failed (non-fatal): %s", e)
            _skills_cache = []
    return _skills_cache


def _build_prompt(question: str) -> str:
    parts = []

    facts = query_facts(question, limit=5)
    if facts:
        context = "\n".join(f"- {f.text}" for f in facts)
        parts.append(f"Contexte connu sur l'utilisateur (mémoire persistante) :\n{context}")

    matched = find_matching_skills(question, _get_skills())
    for skill in matched:
        log.info("Skill triggered: %r", skill.manifest.name)
        parts.append(skill.system_prompt)

    if not parts:
        return question

    parts.append(f"Question : {question}")
    return "\n\n".join(parts)


def run_turn(question: str) -> VoiceTurn:
    turn = VoiceTurn(question=question)
    if not question:
        turn.reply = "Désolé, je n'ai pas compris."
        return turn

    view_command = match_view_command(question)
    if view_command is not None:
        view_id, action, params = view_command
        dispatch_view_command(view_id, action, params)
        turn.reply = "C'est fait."
        return turn

    llm = get_llm_provider()
    prompt = _build_prompt(question)
    turn.reply = llm.complete(prompt) or _NO_ANSWER

    try:
        facts = extract_facts(turn, llm)
        if facts:
            log.info("Memory: stored %d new fact(s).", len(facts))
    except Exception as e:
        log.warning("Fact extraction failed (non-fatal): %s", e)

    return turn
