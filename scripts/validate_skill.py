#!/usr/bin/env python3
"""Validates a single skill directory: manifest schema, then (unless
--no-sandbox) a Docker build + self-test run. Use this to check a new skill
before it ever gets loaded live by the voice agent.

Usage:
    python scripts/validate_skill.py skills/web-researcher
    python scripts/validate_skill.py skills/web-researcher --no-sandbox
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.capabilities.skills.sandbox import validate_in_sandbox
from jarvis.capabilities.skills.schema import load_manifest
from jarvis.kernel.errors import SkillValidationError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skill_dir", type=Path, help="Path to the skill directory (e.g. skills/web-researcher)")
    parser.add_argument("--no-sandbox", action="store_true", help="Skip the Docker build/self-test step")
    args = parser.parse_args()

    skill_dir = args.skill_dir.resolve()
    try:
        manifest = load_manifest(skill_dir)
        print(f"[OK] manifest.yaml valid: {manifest.name} v{manifest.version}")

        if args.no_sandbox:
            print("[SKIP] sandbox validation (--no-sandbox)")
        else:
            validate_in_sandbox(skill_dir, manifest)
            print(f"[OK] sandbox self-test passed for {manifest.name}")
    except SkillValidationError as e:
        print(f"[FAIL] {e}")
        return 1

    print(f"{manifest.name} is valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
