"""L1 — tiny shared `osascript` wrapper used by desktop/apps/spotify tools."""

from __future__ import annotations

import subprocess


def run_osascript(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=15)
