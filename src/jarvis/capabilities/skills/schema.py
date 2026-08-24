"""L1 — validates a skill's manifest.yaml into a `SkillManifest`, mirroring
jarvis-skills' manifest shape (schema_version/name/version/author/
description/tags/platforms/capabilities), plus `trigger_keywords` (our own
addition: how `engine.gateway` decides a skill is relevant to a turn).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from jarvis.kernel.errors import SkillValidationError
from jarvis.kernel.schemas import SkillManifest

_REQUIRED = ("schema_version", "name", "version", "author", "description")
_SUPPORTED_SCHEMA_VERSIONS = {"1", "1.0"}


def load_manifest(skill_dir: Path) -> SkillManifest:
    manifest_path = skill_dir / "manifest.yaml"
    if not manifest_path.is_file():
        raise SkillValidationError(f"{skill_dir}: missing manifest.yaml")

    try:
        raw = yaml.safe_load(manifest_path.read_text()) or {}
    except yaml.YAMLError as e:
        raise SkillValidationError(f"{skill_dir}: invalid YAML in manifest.yaml: {e}") from e

    if not isinstance(raw, dict):
        raise SkillValidationError(f"{skill_dir}: manifest.yaml must be a mapping")

    missing = [field for field in _REQUIRED if not raw.get(field)]
    if missing:
        raise SkillValidationError(f"{skill_dir}: manifest.yaml missing required field(s): {missing}")

    schema_version = str(raw["schema_version"])
    if schema_version not in _SUPPORTED_SCHEMA_VERSIONS:
        raise SkillValidationError(
            f"{skill_dir}: unsupported schema_version {schema_version!r} "
            f"(supported: {sorted(_SUPPORTED_SCHEMA_VERSIONS)})"
        )

    if not (skill_dir / "skill.py").is_file():
        raise SkillValidationError(f"{skill_dir}: missing skill.py")

    return SkillManifest(
        schema_version=schema_version,
        name=str(raw["name"]),
        version=str(raw["version"]),
        author=str(raw["author"]),
        description=str(raw["description"]),
        tags=list(raw.get("tags") or []),
        platforms=list(raw.get("platforms") or []),
        capabilities=list(raw.get("capabilities") or []),
        trigger_keywords=list(raw.get("trigger_keywords") or []),
    )
