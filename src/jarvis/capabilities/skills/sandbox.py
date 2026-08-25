"""L1 — Docker-sandboxed skill validation, mirroring jarvis-skills: a skill
ships a Dockerfile that runs a self-test; we build it once and run that
self-test in an isolated container **at install time only**. This is not
per-invocation sandboxing — once validated, the skill's `SYSTEM_PROMPT` and
any in-process helpers it exposes run directly inside Jarvis (see
`loader.py`), because spinning up a container on every voice turn would add
unacceptable latency to a live conversation.
"""

from __future__ import annotations

import logging

from jarvis.kernel.errors import SkillValidationError
from jarvis.kernel.schemas import SkillManifest

log = logging.getLogger("jarvis.capabilities.skills.sandbox")

_SELF_TEST_TIMEOUT_S = 120


def validate_in_sandbox(skill_dir, manifest: SkillManifest) -> None:
    """Builds `skill_dir/Dockerfile` and runs its self-test. No-op (with a
    warning) if the skill ships no Dockerfile. Raises SkillValidationError
    on any build/self-test failure."""
    dockerfile = skill_dir / "Dockerfile"
    if not dockerfile.is_file():
        log.warning(
            "%s: no Dockerfile — skipping sandbox validation (skill will still load).",
            manifest.name,
        )
        return

    try:
        import docker
        from docker.errors import BuildError, DockerException
    except ImportError as e:
        raise SkillValidationError(
            "docker SDK not installed — run `pip install -e '.[skills]'`"
        ) from e

    try:
        client = docker.from_env()
    except DockerException as e:
        raise SkillValidationError(
            f"Could not reach Docker ({e}). Is Docker Desktop running?"
        ) from e

    image_tag = f"jarvis-skill-{manifest.name.lower()}:{manifest.version}"
    log.info("Building sandbox image %s for skill %r...", image_tag, manifest.name)
    try:
        image, build_logs = client.images.build(
            path=str(skill_dir), tag=image_tag, rm=True, forcerm=True
        )
    except BuildError as e:
        raise SkillValidationError(f"{manifest.name}: sandbox image build failed: {e}") from e

    container = None
    try:
        log.info("Running self-test for skill %r in sandbox...", manifest.name)
        # detach + explicit container.wait(timeout=...): run()'s own `timeout`
        # kwarg is not a real execution timeout (it's silently ignored — run()
        # calls container.wait() internally with no kwargs at all), so a
        # hung self-test would otherwise block validation forever.
        container = client.containers.run(
            image_tag,
            detach=True,
            network_disabled=True,
            mem_limit="256m",
        )
        try:
            result = container.wait(timeout=_SELF_TEST_TIMEOUT_S)
        except Exception as e:
            raise SkillValidationError(
                f"{manifest.name}: sandbox self-test timed out after "
                f"{_SELF_TEST_TIMEOUT_S}s"
            ) from e

        output = container.logs(stdout=True, stderr=True)
        exit_status = result.get("StatusCode", -1)
        if exit_status != 0:
            raise SkillValidationError(
                f"{manifest.name}: sandbox self-test failed (exit {exit_status}): "
                f"{output.decode(errors='replace').strip()[:500]}"
            )
        log.info(
            "%s: sandbox self-test passed. Output: %s",
            manifest.name,
            output.decode(errors="replace").strip()[:500],
        )
    except SkillValidationError:
        raise
    except Exception as e:
        raise SkillValidationError(f"{manifest.name}: sandbox self-test failed: {e}") from e
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except Exception:
                pass
        try:
            client.images.remove(image_tag, force=True)
        except Exception:
            pass
