"""The real Docker sandbox (spec 44 section 12, criteria 4 and 5). Run with `-m sandbox`.

Each scaffold must be green in its own image, and the sandbox must stop a hostile test:
no network, no host paths, no MasterBA environment, and a time limit.
"""

import os
import shlex
from pathlib import Path

import pytest

from implhelpers import ENV, IT_IDS, SLICE_TESTS, ST_IDS, Reader, Scout, demo_architecture
from masterba.impl import Limits, SandboxStep, load_profile
from masterba.impl.agents import CodeChanges, CodeReview, FileChanges, FileWrite
from masterba.impl.docker_sandbox import DockerEngine, DockerSandbox, ensure_image
from masterba.impl.sandbox import SandboxResult
from masterba.impl.stack import STACKS_DIR
from masterba.impl.tiers import ModelPicker
from masterba.impl.workspace import copy_scaffold
from masterba.llm import FakeLLM
from masterba.models import StackChoice
from masterba.models.enums import TeamRunStatus, TestResult
from masterba.models.sandbox_clock import SandboxClock
from masterba.pipeline import run_impl
from masterba.trace_store import ProjectStore, get_code_index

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


def _nest_answers(n: int, context: str, ids: list[str]) -> tuple[FileChanges, CodeChanges]:
    folder = context.replace("_", "-")
    unit = [tc for tc in ids if "UT" in tc]
    it = [tc for tc in ids if "IT" in tc]
    cases = "\n".join(
        f"  it('{tc} works', () => expect(new Slice{n}().ok()).toBe(true));" for tc in unit
    )
    test = (
        f"import {{ Slice{n} }} from '../../../src/{folder}/application/slice{n}.service';\n\n"
        f"describe('slice {n}', () => {{\n{cases}\n}});\n"
    )
    it_cases = "\n".join(f"  it('{tc} is planned', () => expect(1).toBe(1));" for tc in it)
    it_test = f"describe('slice {n} it', () => {{\n{it_cases}\n}});\n"
    code = (
        f"// @trace DOC-DETAIL_DESIGN-0001#item.{n}\n"
        f"export class Slice{n} {{\n  ok(): boolean {{\n    return true;\n  }}\n}}\n"
    )
    return (
        FileChanges(
            files=[
                FileWrite(path=f"backend/test/unit/{folder}/slice{n}.spec.ts", content=test),
                FileWrite(path=f"backend/test/it/slice{n}.it-spec.ts", content=it_test),
            ]
        ),
        CodeChanges(
            files=[
                FileWrite(
                    path=f"backend/src/{folder}/application/slice{n}.service.ts", content=code
                )
            ]
        ),
    )


def _fastapi_answers(n: int, context: str, ids: list[str]) -> tuple[FileChanges, CodeChanges]:
    unit = [tc for tc in ids if "UT" in tc]
    it = [tc for tc in ids if "IT" in tc]
    cases = "".join(
        f"\n\ndef test_{tc.replace('-', '_')}_works() -> None:\n    assert Slice{n}().ok()\n"
        for tc in unit
    )
    test = f"from app.{context}.application.slice{n} import Slice{n}\n{cases}"
    it_test = (
        "".join(
            f"def test_{tc.replace('-', '_')}_is_planned() -> None:\n    assert True\n\n\n"
            for tc in it
        ).rstrip()
        + "\n"
    )
    code = (
        f"# @trace DOC-DETAIL_DESIGN-0001#item.{n}\n\n\n"
        f"class Slice{n}:\n    def ok(self) -> bool:\n        return True\n"
    )
    return (
        FileChanges(
            files=[
                FileWrite(path=f"backend/tests/unit/{context}/test_slice{n}.py", content=test),
                FileWrite(path=f"backend/tests/it/test_slice{n}.py", content=it_test),
            ]
        ),
        CodeChanges(
            files=[FileWrite(path=f"backend/app/{context}/application/slice{n}.py", content=code)]
        ),
    )


def _e2e_answer() -> FileChanges:
    """Real Playwright tests: every ST case signs in through the screens."""
    cases = "\n".join(
        f"""test('{tc} signs in', async ({{ page }}) => {{
  await page.goto('/');
  await page.getByLabel('ログインID').fill(process.env.ADMIN_LOGIN_ID ?? 'admin');
  await page.getByLabel('パスワード').fill(process.env.ADMIN_PASSWORD ?? '');
  await page.getByRole('button', {{ name: 'ログイン' }}).click();
  await expect(page.getByRole('heading', {{ name: 'メニュー' }})).toBeVisible();
}});
"""
        for tc in ST_IDS
    )
    content = f"import {{ expect, test }} from '../support/base';\n\n{cases}"
    return FileChanges(files=[FileWrite(path="e2e/tests/system.e2e.ts", content=content)])


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_the_team_loop_goes_red_then_green_in_the_real_sandbox(
    chain: ProjectStore, profile_id: str
) -> None:
    """Scripted answers with real code: the real runners must report red, then green."""
    answers = _nest_answers if profile_id == "nestjs-react" else _fastapi_answers
    contexts = {1: "access", 2: "access", 3: "order_history"}
    tests, code = [], []
    for n, context in contexts.items():
        written, implemented = answers(n, context, SLICE_TESTS[n])
        tests.append(written)
        code.append(implemented)
    fakes = {
        "strong": FakeLLM(
            [
                demo_architecture(),
                CodeReview(issues=[]),
                CodeReview(issues=[]),
                CodeReview(issues=[]),
                CodeReview(issues=[]),
            ]
        ),
        "std": FakeLLM(code),
        "light": FakeLLM([*tests, _e2e_answer()]),
        "reader": Reader(),
        "scout": Scout(),
    }
    picker = ModelPicker(fakes.__getitem__, ENV)
    result = run_impl(chain, picker, _sandbox(profile_id), stack=StackChoice(profile=profile_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert all(s["red_attempts"] == 1 and s["green_attempts"] == 1 for s in result.stats.values())
    assert result.system["results"] == {tc: "passed" for tc in [*IT_IDS, *ST_IDS]}
    assert result.system["fix_attempts"] == 0
    units = {u.path for u in get_code_index(chain).units}
    assert any(p.endswith(("slice3.service.ts", "slice3.py")) for p in units)
    # Spec 50 section 3: the finished system carries the migration that creates its tables.
    rules = load_profile(STACKS_DIR, profile_id).migrations
    assert rules is not None
    migrations = list((chain.path / "code/workspace" / rules.folder).glob(rules.files))
    assert len(migrations) == 1 and "users" in migrations[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
@pytest.mark.parametrize("step", [SandboxStep.TEST_IT, SandboxStep.TEST_ST])
def test_each_scaffold_passes_it_and_st_with_a_real_database(
    profile_id: str, step: SandboxStep
) -> None:
    """IT against a throwaway PostgreSQL; ST with the system started and Playwright's Chromium."""
    sandbox = _sandbox(profile_id)
    result = sandbox.run(STACKS_DIR / profile_id / "scaffold", step, Limits())
    output = f"{result.stdout[-4000:]}\n{result.stderr[-4000:]}"
    assert result.passed, f"{step}: {result.result_error}\n{output}"
    assert result.cases, "no test case was read"


@pytest.mark.parametrize("step", [SandboxStep.TEST_IT, SandboxStep.TEST_ST])
def test_the_scaffold_passes_with_its_clock_moved(step: SandboxStep) -> None:
    """Spec 45 section 6: libfaketime moves the clock of the app, the runner and the browser."""
    sandbox = _sandbox("nestjs-react")
    clock = SandboxClock("2026-12-18T10:00:00+09:00", "Asia/Tokyo")
    result = sandbox.run(STACKS_DIR / "nestjs-react" / "scaffold", step, Limits(clock=clock))
    output = f"{result.stdout[-4000:]}\n{result.stderr[-4000:]}"
    assert result.passed, f"{step}: {result.result_error}\n{output}"
    assert result.cases and result.clock == "2026-12-18T01:00:00+00:00"


def test_a_worker_started_after_a_failed_case_keeps_the_clock_of_the_system(
    tmp_path: Path,
) -> None:
    """RUN-0005: after a failed case the tests were minutes behind the system they booked in."""
    workspace = tmp_path / "workspace"
    copy_scaffold(STACKS_DIR / "nestjs-react", workspace)
    (workspace / "e2e/tests/clock.e2e.ts").write_text(
        "// @trace scaffold\nimport { expect, test } from '../support/base';\n"
        "test('TC-ST-0901 fails late', async () => {\n"
        "  await new Promise((done) => setTimeout(done, 8000));\n"
        "  expect(1).toBe(2);\n});\n"
        "test('TC-ST-0902 has the clock of the system', async () => {\n"
        "  const url = process.env.VITE_API_URL + '/auth/login';\n"
        "  const answer = await fetch(url, { method: 'POST' });\n"
        "  const system = Date.parse(answer.headers.get('date') ?? '');\n"
        "  expect(Math.abs(system - Date.now())).toBeLessThan(5000);\n});\n",
        encoding="utf-8",
    )
    clock = SandboxClock("2026-12-18T10:00:00+09:00", "Asia/Tokyo")
    result = _sandbox("nestjs-react").run(workspace, SandboxStep.TEST_ST, Limits(clock=clock))
    results = result.results_by_tc()
    output = f"{result.stdout[-4000:]}\n{result.stderr[-4000:]}"
    assert results.get("TC-ST-0901") is TestResult.FAILED, output
    assert results.get("TC-ST-0902") is TestResult.PASSED, output


SELECTED = {
    "nestjs-react": (
        "backend/test/it/selected.it-spec.ts",
        "// @trace scaffold\n"
        "it('TC-IT-0901 one', () => expect(1).toBe(1));\n"
        "it('TC-IT-0902 two', () => expect(1).toBe(1));\n",
    ),
    "fastapi-react": (
        "backend/tests/it/test_selected.py",
        "# @trace scaffold\n"
        "def test_TC_IT_0901_one() -> None:\n    assert True\n\n\n"
        "def test_TC_IT_0902_two() -> None:\n    assert True\n",
    ),
}


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_a_step_runs_only_the_selected_cases(profile_id: str, tmp_path: Path) -> None:
    """Spec 47 section 6.2: the runner's own filter picks the cases by their id."""
    workspace = tmp_path / "workspace"
    copy_scaffold(STACKS_DIR / profile_id, workspace)
    path, text = SELECTED[profile_id]
    (workspace / path).write_text(text, encoding="utf-8")
    (workspace / "e2e/tests/selected.e2e.ts").write_text(
        "// @trace scaffold\nimport { expect, test } from '../support/base';\n"
        "test('TC-ST-0901 one', async () => { expect(1).toBe(1); });\n"
        "test('TC-ST-0902 two', async () => { expect(1).toBe(1); });\n",
        encoding="utf-8",
    )
    sandbox = _sandbox(profile_id)
    for step, case in ((SandboxStep.TEST_IT, "TC-IT-0902"), (SandboxStep.TEST_ST, "TC-ST-0902")):
        result = sandbox.run(workspace, step, Limits(), cases=[case])
        output = f"{result.stdout[-4000:]}\n{result.stderr[-4000:]}"
        assert result.passed, f"{step}: {result.result_error}\n{output}"
        ran = {tc for tc, r in result.results_by_tc().items() if r is TestResult.PASSED}
        assert ran == {case}, output


# An entity of a finished system, version by version (spec 50 section 3): a table, then a longer
# name with one more column, then a column less.
_NEST_ENTITY = """// @trace scaffold
import {{ Column, Entity, PrimaryColumn }} from 'typeorm';

@Entity({{ name: 'departments' }})
export class DepartmentRecord {{
  @PrimaryColumn({{ type: 'char', length: 6 }})
  code!: string;

  @Column({{ type: 'varchar', length: {size}, unique: true }})
  name!: string;
{more}}}
"""
_FASTAPI_ENTITY = """

class DepartmentRecord(Base):
    __tablename__ = "departments"
    code: Mapped[str] = mapped_column(String(6), primary_key=True)
    name: Mapped[str] = mapped_column(String({size}), unique=True)
{more}"""
_NOTE = {
    "nestjs-react": "\n  @Column({ type: 'text', nullable: true })\n  note!: string | null;\n",
    "fastapi-react": "    note: Mapped[str | None] = mapped_column(String(10))\n",
}
_NEST_MODULE = "backend/src/identity/interface/identity.module.ts"
_FASTAPI_ORM = "backend/app/identity/infrastructure/orm.py"


def _with_department(profile_id: str, workspace: Path, size: int, note: bool) -> None:
    scaffold = STACKS_DIR / profile_id / "scaffold"
    more = _NOTE[profile_id] if note else ""
    if profile_id == "nestjs-react":
        entity = "backend/src/identity/infrastructure/department.orm-entity.ts"
        text = _NEST_ENTITY.format(size=size, more=more)
        (workspace / entity).write_text(text, encoding="utf-8")
        module = (scaffold / _NEST_MODULE).read_text(encoding="utf-8")
        module = module.replace("forFeature([", "forFeature([DepartmentRecord, ").replace(
            "// @trace scaffold:identity\n",
            "// @trace scaffold:identity\n"
            "import { DepartmentRecord } from '../infrastructure/department.orm-entity';\n",
        )
        assert module.count("DepartmentRecord") == 2
        (workspace / _NEST_MODULE).write_text(module, encoding="utf-8")
    else:
        orm = (scaffold / _FASTAPI_ORM).read_text(encoding="utf-8")
        text = orm + _FASTAPI_ENTITY.format(size=size, more=more)
        (workspace / _FASTAPI_ORM).write_text(text, encoding="utf-8")


# Starts the application on a database that an earlier version of it filled.
_UPGRADE = {
    "nestjs-react": (
        "cd backend && rm -rf /tmp/later && mkdir /tmp/later && "
        "for f in $(ls migrations/*.js | tail -n +{keep}); do mv $f /tmp/later/; done && "
        'npm run --silent build && node -e "$START" && node -e "$FILL" && '
        "mv /tmp/later/* migrations/ && {then}"
    ),
    "fastapi-react": (
        "cd backend && mkdir /tmp/later && "
        "for f in $(ls migrations/versions/*.py | tail -n +{keep}); do mv $f /tmp/later/; done && "
        'python -c "$START" && python -c "$FILL" && '
        "mv /tmp/later/* migrations/versions/ && {then}"
    ),
}
_ROW = "INSERT INTO departments (code, name, note) VALUES ('D00001', 'sales', 'x')"
_SHOW = "SELECT name FROM departments"
_CODE = {
    "nestjs-react": {
        "START": "process.env.DB_SYNC='false';const {NestFactory}=require('@nestjs/core');"
        "const {AppModule}=require('./dist/app.module');"
        "NestFactory.create(AppModule,{logger:['error'],abortOnError:false})"
        ".then(async a=>{await a.init();await a.close();process.exit(0)})"
        ".catch(e=>{console.error(e.message);process.exit(1)})",
        "SQL": "const {Client}=require('pg');const c=new Client(process.env.DATABASE_URL);"
        "c.connect().then(()=>c.query(process.env.QUERY)).then(r=>{"
        "console.log(JSON.stringify(r.rows));process.exit(0)})"
        ".catch(e=>{console.error(e.message);process.exit(1)})",
    },
    "fastapi-react": {
        "START": "import os;os.environ['DB_SYNC']='false'\n"
        "from fastapi.testclient import TestClient\nfrom app.main import create_app\n"
        "with TestClient(create_app()): pass",
        "SQL": "import os,psycopg\n"
        "u=os.environ['DATABASE_URL'].replace('+psycopg','')\n"
        "with psycopg.connect(u) as c:\n r=c.execute(os.environ['QUERY'])\n"
        " print(r.fetchall() if r.description else [])",
    },
}


def _upgrade(profile_id: str, workspace: Path, keep: int, allow: bool = False) -> SandboxResult:
    """Fill the database with the first `keep` migrations, then start the present version."""
    sandbox = _sandbox(profile_id)
    run = "node -e" if profile_id == "nestjs-react" else "python -c"
    code = _CODE[profile_id]
    option = "PGOPTIONS='-c app.allow_data_loss=true' " if allow else ""
    then = f'{option}{run} "$START" && QUERY="{_SHOW}" {run} "$SQL"'
    script = (
        _UPGRADE[profile_id]
        .replace("{keep}", str(keep + 1))
        .replace("{then}", then)
        .replace(f'{run} "$FILL"', f'QUERY="{_ROW}" {run} "$SQL"')
    )
    names = "\n".join(f"{k}={shlex.quote(v)}; export {k}" for k, v in code.items())
    rules = sandbox.profile.migrations
    assert rules is not None
    command = rules.model_copy(update={"command": f"{names}\n{script}"})
    sandbox.profile = sandbox.profile.model_copy(update={"migrations": command})
    return sandbox.run(workspace, SandboxStep.MIGRATION, Limits())


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_a_finished_system_gets_migrations_that_keep_its_data(
    profile_id: str, tmp_path: Path
) -> None:
    """Spec 50 section 4, criteria 2 and 3, on a real PostgreSQL."""
    workspace = tmp_path / "workspace"
    copy_scaffold(STACKS_DIR / profile_id, workspace)
    sandbox = _sandbox(profile_id)

    def generate(size: int, note: bool) -> str:
        """The text of the one new migration for this version of the entity ("" for none)."""
        _with_department(profile_id, workspace, size, note)
        result = sandbox.run(workspace, SandboxStep.MIGRATION, Limits())
        assert result.passed, f"{result.stdout[-3000:]}\n{result.stderr[-3000:]}"
        new = {p: t for p, t in result.files.items() if not (workspace / p).exists()}
        for path, text in new.items():
            (workspace / path).write_text(text, encoding="utf-8")
        assert len(new) <= 1
        return "".join(new.values())

    first = generate(30, True)
    assert "users" in first and "departments" in first and "@data-loss" not in first
    assert generate(30, True) == ""

    longer = generate(50, True)
    assert "TYPE" in longer or "alter_column" in longer
    assert "users" not in longer and "@data-loss" not in longer
    kept = _upgrade(profile_id, workspace, keep=1)
    assert kept.passed and "sales" in kept.stdout, f"{kept.stdout}\n{kept.stderr}"

    assert "@data-loss departments.note" in generate(50, False)
    stopped = _upgrade(profile_id, workspace, keep=2)
    assert not stopped.passed
    assert "departments.note" in stopped.stdout + stopped.stderr
    allowed = _upgrade(profile_id, workspace, keep=2, allow=True)
    assert allowed.passed and "sales" in allowed.stdout, f"{allowed.stdout}\n{allowed.stderr}"
