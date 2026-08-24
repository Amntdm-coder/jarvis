"""L1 — Claude backend, ported from today's jarvis.py `ask_claude()`.

Uses the `claude` CLI directly (same approach as the current production
script) rather than the Anthropic API, so it keeps using whatever
subscription/session is already configured on this machine. Session id is
persisted separately from the legacy script's `.cache/jarvis_session_id`
(`jarvis_v2_session_id`) so the two systems can't race on the same file
while the old one is still live during the migration.
"""

from __future__ import annotations

import logging
import subprocess
import uuid
from pathlib import Path

from jarvis.kernel.settings import PROJECT_ROOT, settings

log = logging.getLogger("jarvis.providers.llm.claude")


def _session_id_path() -> Path:
    return settings.cache_dir / "jarvis_v2_session_id"


def _persist_session_id(session_id: str) -> None:
    try:
        _session_id_path().write_text(session_id)
    except OSError as e:
        log.warning("Could not persist Claude session id: %s", e)


def _load_or_create_session_id() -> tuple[str, bool]:
    try:
        existing = _session_id_path().read_text().strip()
        if existing:
            return existing, True
    except OSError:
        pass
    new_id = str(uuid.uuid4())
    _persist_session_id(new_id)
    return new_id, False


class ClaudeProvider:
    def __init__(self) -> None:
        self._session_id, self._session_started = _load_or_create_session_id()

    def complete(self, prompt: str) -> str:
        args = [settings.claude_bin, "-p", prompt, "--allowed-tools", "WebSearch,WebFetch"]
        if self._session_started:
            args += ["--resume", self._session_id]
        else:
            args += ["--session-id", self._session_id]
        try:
            r = subprocess.run(args, capture_output=True, text=True, cwd=PROJECT_ROOT, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("claude -p failed: %s", e)
            return ""
        if r.returncode != 0:
            if self._session_started:
                log.warning(
                    "claude --resume failed (stale session?), starting a fresh session: %s",
                    r.stderr.strip(),
                )
                self._session_id = str(uuid.uuid4())
                self._session_started = False
                _persist_session_id(self._session_id)
                return self.complete(prompt)
            log.warning("claude -p exited %d: %s", r.returncode, r.stderr.strip())
            return ""
        self._session_started = True
        return r.stdout.strip()
