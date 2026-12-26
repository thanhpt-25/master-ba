"""`masterba sandbox stacks|check|build` (spec 44 section 6)."""

import argparse
import json
import os
import signal
import time
from pathlib import Path

import pytest

from impl.test_docker_sandbox import FakeEngine
from masterba.cli import main
from masterba.cli_sandbox import _stop_is_interrupt, dispatch_sandbox
from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.stack import STACKS_DIR


def test_stacks_lists_the_profiles_with_their_image(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sandbox", "stacks"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in rows] == ["fastapi-react", "nestjs-react"]
    assert rows[1]["image"].startswith("masterba-sandbox-nestjs-react:")


def test_check_and_build_report_an_unreachable_docker(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sandbox", "check"]) == 1
    assert "Docker is not reachable" in capsys.readouterr().err


def test_build_uses_the_engine(capsys: pytest.CaptureFixture[str]) -> None:
    engine = FakeEngine()
    args = argparse.Namespace(sandbox_command="build", profile="nestjs-react", rebuild=False)
    assert dispatch_sandbox(args, STACKS_DIR, engine) == 0
    tag = json.loads(capsys.readouterr().out)["image"]
    assert ("build", tag) in engine.calls
    check = argparse.Namespace(sandbox_command="check")
    assert dispatch_sandbox(check, STACKS_DIR, engine) == 0


def test_build_refuses_an_unknown_profile(tmp_path: Path) -> None:
    args = argparse.Namespace(sandbox_command="build", profile="cobol-cics", rebuild=False)
    with pytest.raises(Exception, match="no stack profile"):
        dispatch_sandbox(args, tmp_path, FakeEngine())


def test_an_unsupported_docker_host_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    from masterba.impl.docker_sandbox import DockerEngine

    with pytest.raises(SandboxUnavailableError, match="unsupported"):
        DockerEngine("ssh://somewhere")
    assert DockerEngine("tcp://127.0.0.1:9") is not None


def test_sigterm_ends_a_run_like_an_interrupt() -> None:
    """Spec 47 5.6: the pipeline keeps a green slice on KeyboardInterrupt."""
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(KeyboardInterrupt), _stop_is_interrupt():
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(1)
    assert signal.getsignal(signal.SIGTERM) is before
