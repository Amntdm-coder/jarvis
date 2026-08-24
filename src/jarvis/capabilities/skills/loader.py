"""L2 — discovers, validates, and loads skills from `settings.skills_dir` at
startup. A skill that fails manifest/sandbox validation is logged and
skipped rather than aborting startup — one broken skill shouldn't take the
whole assistant down. Loaded skills expose their `SYSTEM_PROMPT`;
`engine.gateway` injects a skill's prompt into a turn when any of its
`trigger_keywords` match the question (see `find_matching_skills`).
"""

from __future__ import annotations

import importlib.util
import logging
from dataclasses import dataclass
from pathlib import Path

from jarvis.capabilities.skills.sandbox import validate_in_sandbox
from jarvis.capabilities.skills.schema import load_manifest
from jarvis.kernel.errors import SkillValidationError
from jarvis.kernel.schemas import SkillManifest
from jarvis.kernel.settings import settings

log = logging.getLogger("jarvis.capabilities.skills.loader")


@dataclass
class LoadedSkill:
    manifest: SkillManifest
    system_prompt: str
    skill_dir: Path


def _load_system_prompt(skill_dir: Path, manifest: SkillManifest) -> str:
    skill_py = skill_dir / "skill.py"
    spec = importlib.util.spec_from_file_location(f"jarvis_skill_{manifest.name}", skill_py)
    if spec is None or spec.loader is None:
        raise SkillValidationError(f"{manifest.name}: could not load skill.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        raise SkillValidationError(f"{manifest.name}: skill.py raised on import: {e}") from e

    prompt = getattr(module, "SYSTEM_PROMPT", None)
    if not prompt:
        raise SkillValidationError(f"{manifest.name}: skill.py has no SYSTEM_PROMPT")
    return str(prompt)


def load_skills(sandbox: bool = True) -> list[LoadedSkill]:
    """Discovers and validates every skill under `settings.skills_dir`.
    Set `sandbox=False` to skip Docker validation (e.g. when Docker isn't
    installed yet) — the skill still loads, just without the isolated
    self-test gate."""
    skills_dir = settings.skills_dir
    if not skills_dir.is_dir():
        log.info("Skills directory %s does not exist; no skills loaded.", skills_dir)
        return []

    loaded: list[LoadedSkill] = []
    for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        if skill_dir.name.upper() == "TEMPLATE":
            continue
        try:
            manifest = load_manifest(skill_dir)
            if sandbox:
                validate_in_sandbox(skill_dir, manifest)
            system_prompt = _load_system_prompt(skill_dir, manifest)
        except SkillValidationError as e:
            log.warning("Skipping skill in %s: %s", skill_dir, e)
            continue

        log.info(
            "Loaded skill %r v%s (triggers: %s)",
            manifest.name, manifest.version, manifest.trigger_keywords,
        )
        loaded.append(LoadedSkill(manifest=manifest, system_prompt=system_prompt, skill_dir=skill_dir))

    return loaded


def find_matching_skills(question: str, skills: list[LoadedSkill]) -> list[LoadedSkill]:
    """Case-insensitive substring match against each skill's
    `trigger_keywords` — mirrors jarvis-skills' own keyword-trigger approach
    rather than embeddings/intent classification."""
    q = question.lower()
    return [s for s in skills if any(kw.lower() in q for kw in s.manifest.trigger_keywords)]
