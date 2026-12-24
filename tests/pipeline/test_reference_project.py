"""The reference project passes every document gate with no model (spec 47 section 7.2)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from masterba.cli import main
from masterba.impl.design_scope import design_scope
from masterba.models.enums import Level
from masterba.pipeline.impl import api_texts, design_lines, load_inputs, scope_texts
from masterba.reference import create_reference_project
from masterba.trace_store import ProjectStore

TEMPLATES = Path(__file__).parents[2] / "templates"


def _init_repo(path: Path) -> None:
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.name", "Test"],
        ["config", "user.email", "test@example.com"],
        ["config", "commit.gpgsign", "false"],
        ["commit", "-q", "--allow-empty", "-m", "init"],
    ):
        subprocess.run(["git", *args], cwd=path, check=True)


@pytest.fixture(scope="module")
def reference(tmp_path_factory: pytest.TempPathFactory) -> ProjectStore:
    root = tmp_path_factory.mktemp("reference")
    _init_repo(root)
    shutil.copytree(TEMPLATES, root / "templates")
    return create_reference_project(root, "PRJ-009")


def test_the_reference_project_is_ready_to_be_built(reference: ProjectStore) -> None:
    inputs = load_inputs(reference)
    levels = [c.level for c in inputs.cases]
    assert levels.count(Level.ST) == 10
    assert levels.count(Level.UT) and levels.count(Level.IT)
    lines = design_lines(inputs)
    scope = design_scope(scope_texts(reference, inputs, lines), api_texts(inputs, lines))
    assert scope.settled  # no path is left open
    verified = {ref for c in inputs.cases for ref in c.verifies}
    assert set(lines) <= verified  # each item of both designs has a case


def test_the_command_creates_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _init_repo(tmp_path)
    shutil.copytree(TEMPLATES, tmp_path / "templates")
    assert main(["--root", str(tmp_path), "reference-project", "--project", "PRJ-009"]) == 0
    assert '"PRJ-009"' in capsys.readouterr().out
