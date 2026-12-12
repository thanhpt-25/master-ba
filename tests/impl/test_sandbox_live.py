"""The real Docker sandbox (spec 44 section 12, criteria 4 and 5). Run with `-m sandbox`.

Each scaffold must be green in its own image, and the sandbox must stop a hostile test:
no network, no host paths, no MasterBA environment, and a time limit.
"""

import os
from pathlib import Path

import pytest

from masterba.impl import Limits, SandboxStep, load_profile
from masterba.impl.docker_sandbox import DockerEngine, DockerSandbox, ensure_image
from masterba.impl.stack import STACKS_DIR

pytestmark = pytest.mark.sandbox

STEPS = (SandboxStep.TYPECHECK, SandboxStep.LINT, SandboxStep.TEST_UNIT, SandboxStep.COVERAGE)


def _sandbox(profile_id: str) -> DockerSandbox:
    engine = DockerEngine()
    engine.ping()
    tag = ensure_image(engine, STACKS_DIR / profile_id)
    return DockerSandbox(load_profile(STACKS_DIR, profile_id), tag, engine)


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_each_scaffold_is_green_in_its_sandbox(profile_id: str) -> None:
    sandbox = _sandbox(profile_id)
    for step in STEPS:
        result = sandbox.run(STACKS_DIR / profile_id / "scaffold", step, Limits())
        assert result.passed, f"{step}: {result.result_error}\n{result.stdout}\n{result.stderr}"
    assert result.coverage, "coverage step read no coverage file"


HOSTILE = """
import os, socket, pathlib, sys
problems = []
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
    problems.append("network reachable")
except OSError:
    pass
for path in ("/work", "/app", "/var/run/docker.sock", "/root/.ccr", "/home/user"):
    if os.path.exists(path):
        problems.append(f"host path visible: {path}")
try:
    os.listdir("/root")
    problems.append("/root readable")
except OSError:
    pass
leaked = [k for k in os.environ if k.startswith(("MASTERBA", "ANTHROPIC", "DOCKER"))]
if leaked:
    problems.append(f"environment leaked: {leaked}")
try:
    pathlib.Path("/usr/evil").write_text("x")
    problems.append("root file system writable")
except OSError:
    pass
if os.getuid() == 0:
    problems.append("runs as root")
print(problems)
sys.exit(1 if problems else 0)
"""


def test_a_hostile_step_is_contained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_SECRET_FOR_TEST", "must-not-leak")
    (tmp_path / "hostile.py").write_text(HOSTILE)
    sandbox = _sandbox("fastapi-react")
    probe = sandbox.profile.model_copy(
        update={"commands": {**sandbox.profile.commands, "lint": "python hostile.py"}}
    )
    result = DockerSandbox(probe, sandbox.image, sandbox.engine).run(
        tmp_path, SandboxStep.LINT, Limits()
    )
    assert result.passed, result.stdout + result.stderr


def test_a_step_over_its_time_limit_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "keep").write_text("x")
    sandbox = _sandbox("fastapi-react")
    slow = sandbox.profile.model_copy(
        update={"commands": {**sandbox.profile.commands, "lint": "sleep 30"}}
    )
    result = DockerSandbox(slow, sandbox.image, sandbox.engine).run(
        tmp_path, SandboxStep.LINT, Limits(wall_seconds=3)
    )
    assert result.timed_out and not result.passed
    assert os.environ.get("DOCKER_HOST", "") != "unix:///nonexistent/masterba-test-docker.sock"
