"""The migrations of a finished system (spec 50 section 3) around the sandbox."""

from types import SimpleNamespace
from typing import Any

import pytest

from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.paths import protected
from masterba.impl.sandbox import FakeSandbox, Limits, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.team import impl_migration
from masterba.team.impl_migration import write_migration
from masterba.team.impl_system import SystemStats

NEST = load_profile(STACKS_DIR, "nestjs-react")
FOLDER = "backend/migrations"


class _Team:
    run_id = "RUN-0001"
    masker = SimpleNamespace(redact=lambda text: text)

    def __init__(self, root: Any) -> None:
        self.run_dir = root / "run"
        self.lines: list[str] = []

    def emit(self, line: str) -> None:
        self.lines.append(line)

    def log(self, _name: str, text: str) -> None:
        self.lines.append(text)


def context(tmp_path: Any, sandbox: Any, *, ready: bool = True, profile: Any = NEST) -> Any:
    workspace = tmp_path / "workspace"
    (workspace / FOLDER).mkdir(parents=True)
    if ready:
        needs = workspace / NEST.migrations.needs  # type: ignore[union-attr]
        needs.parent.mkdir(parents=True)
        needs.write_text("", encoding="utf-8")
    return SimpleNamespace(
        workspace=workspace,
        profile=profile,
        sandbox=sandbox,
        limits=Limits(),
        team=_Team(tmp_path),
        results={},
        coverage={},
    )


def made(files: dict[str, str]) -> FakeSandbox:
    return FakeSandbox(
        {SandboxStep.MIGRATION: [SandboxResult(SandboxStep.MIGRATION, 0, files=files)]}
    )


def test_only_a_new_file_is_written(tmp_path: Any) -> None:
    old, new = f"{FOLDER}/1-schema.js", f"{FOLDER}/2-schema.js"
    ctx = context(tmp_path, made({old: "changed", new: "new"}))
    (ctx.workspace / old).write_text("kept", encoding="utf-8")
    stats = SystemStats()
    assert write_migration(ctx, stats) == [new]
    assert (ctx.workspace / old).read_text(encoding="utf-8") == "kept"
    assert (ctx.workspace / new).read_text(encoding="utf-8") == "new"
    assert stats.advisories == []


def test_a_change_that_drops_data_leads_the_advisories(tmp_path: Any) -> None:
    text = "// @data-loss employees.birth_date\n// @data-loss offices\n"
    ctx = context(tmp_path, made({f"{FOLDER}/2-schema.js": text}))
    stats = SystemStats(advisories=[f"line {n}" for n in range(20)])
    write_migration(ctx, stats)
    assert "employees.birth_date, offices" in stats.advisories[0]
    assert len(stats.advisories) == 20


def test_a_failed_step_is_reported_and_writes_nothing(tmp_path: Any) -> None:
    failed = SandboxResult(SandboxStep.MIGRATION, 1, stderr="still needed: ALTER TABLE")
    ctx = context(tmp_path, FakeSandbox({SandboxStep.MIGRATION: [failed]}))
    stats = SystemStats()
    assert write_migration(ctx, stats) == []
    assert "still needed: ALTER TABLE" in stats.advisories[0]


def test_a_lost_sandbox_does_not_fail_the_finished_run(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def lost(*_: Any) -> SandboxResult:
        raise SandboxUnavailableError("docker is gone")

    monkeypatch.setattr(impl_migration, "run_step", lost)
    stats = SystemStats()
    assert write_migration(context(tmp_path, FakeSandbox()), stats) == []
    assert "docker is gone" in stats.advisories[0]


def test_an_older_tree_and_a_stack_without_migrations_never_run_the_step(tmp_path: Any) -> None:
    sandbox = FakeSandbox()
    stats = SystemStats()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert write_migration(context(tmp_path / "a", sandbox, ready=False), stats) == []
    plain = NEST.model_copy(update={"migrations": None})
    assert write_migration(context(tmp_path / "b", sandbox, profile=plain), stats) == []
    assert sandbox.calls == [] and stats.advisories == []


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_the_agents_may_not_write_what_decides_about_the_tables(profile_id: str) -> None:
    profile = load_profile(STACKS_DIR, profile_id)
    rules = profile.migrations
    assert rules is not None
    scaffold = STACKS_DIR / profile_id / "scaffold"
    assert (scaffold / rules.needs).is_file() and (scaffold / rules.folder).is_dir()
    assert protected(profile, rules.needs)
    assert protected(profile, f"{rules.folder}/x{rules.files.removeprefix('*')}")
    assert rules.needs not in profile.workspace.refresh  # an older tree stays as it is
