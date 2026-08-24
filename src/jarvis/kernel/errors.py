"""L0 — error types shared across layers."""

from __future__ import annotations


class JarvisError(Exception):
    """Base for all Jarvis-specific errors."""


class ProviderUnavailable(JarvisError):
    """A provider (LLM, STT, TTS, memory) could not be reached or is misconfigured."""


class SkillValidationError(JarvisError):
    """A skill manifest or sandbox check failed."""
