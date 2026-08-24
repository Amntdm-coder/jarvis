"""L0 — shared data contracts. Pure data, no behavior."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class VoiceTurn:
    question: str
    reply: str = ""
    interrupted: bool = False
    started_at: float = field(default_factory=time.monotonic)


@dataclass
class Fact:
    text: str
    source: str = "voice"
    confidence: float = 1.0
    created_at: float = field(default_factory=time.time)


@dataclass
class AlertRule:
    symbol: str
    condition: str  # "above" | "below" | "pct_below" | "pct_above"
    value: float
    cooldown_min: int = 60


@dataclass
class MarketSnapshot:
    symbol: str
    last: float
    pct_change: float


@dataclass
class SkillManifest:
    schema_version: str
    name: str
    version: str
    author: str
    description: str
    tags: list[str] = field(default_factory=list)
    platforms: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    trigger_keywords: list[str] = field(default_factory=list)
