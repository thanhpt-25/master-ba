"""DockerSandbox against a fake Engine: the container config, the copy-in, the results."""

import datetime as dt
import io
import json
import tarfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from masterba.impl import Limits, SandboxStep, load_profile
from masterba.impl.docker_sandbox import (
    DockerSandbox,
    app_secret_names,
    app_values,
    build_context,
    coverage_lines,
    demux,
    ensure_image,
    image_tag,
    stack_digest,
    unset_settings,
    workspace_archive,
)
from masterba.impl.stack import STACKS_DIR
from masterba.models.enums import TestResult
from masterba.models.sandbox_clock import FAKETIME_LIBRARY, SandboxClock

JUNIT = (
    '<testsuites><testsuite name="s">'
    '<testcase classname="c" name="TC-UT-0001 ok"/>'
    '<testcase classname="c" name="TC-UT-0002 bad"><failure message="no"/></testcase>'
    "</testsuite></testsuites>"
)
JUNIT_OK = '<testsuite name="s"><testcase classname="c" name="TC-IT-0001 ok"/></testsuite>'


def _tar(files: Mapping[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class FakeEngine:
    def __init__(self, code: int | None = 0, files: Mapping[str, str] | None = None) -> None:
        self.code = code
        self.files = dict(files or {})
        self.calls: list[tuple[str, Any]] = []
        self.images: set[str] = set()
        self.config: Mapping[str, Any] = {}
        self.configs: dict[str, Mapping[str, Any]] = {}
        self.archive = b""

    def ping(self) -> None:
        self.calls.append(("ping", None))

    def image_exists(self, tag: str) -> bool:
        return tag in self.images

    def build_image(self, context: bytes, tag: str) -> None:
        self.calls.append(("build", tag))
        self.images.add(tag)
        self.archive = context

    def create_volume(self, name: str) -> None:
        self.calls.append(("volume", name))

    def remove_volume(self, name: str) -> None:
        self.calls.append(("rm-volume", name))

    def create_container(self, name: str, config: Mapping[str, Any]) -> str:
        self.configs[name] = config
        if name.endswith("-db"):
            return "db-cid"
        self.config = config
        return "cid"

    def put_archive(self, container: str, path: str, archive: bytes) -> None:
        self.archive = archive

    def start(self, container: str) -> None:
        self.calls.append(("start", container))

    def wait(self, container: str, seconds: float) -> int | None:
        return self.code

    def kill(self, container: str) -> None:
        self.calls.append(("kill", container))

    def logs(self, container: str) -> tuple[str, str]:
        return "out", "err"

    def get_archive(self, container: str, path: str) -> bytes | None:
        root = path.removeprefix("/workspace/")
        top = root.rsplit("/", 1)[-1]
        if root in self.files:
            return _tar({top: self.files[root]})
        found = {
            f"{top}/{name[len(root) + 1 :]}": text
            for name, text in self.files.items()
            if name.startswith(root + "/")
        }
        return _tar(found) if found else None

    def remove_container(self, container: str) -> None:
        self.calls.append(("rm", container))

    def pull_image(self, reference: str) -> None:
        self.calls.append(("pull", reference))
        self.images.add(reference)

    def create_network(self, name: str) -> None:
        self.calls.append(("network", name))

    def remove_network(self, name: str) -> None:
        self.calls.append(("rm-network", name))


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "backend" / "src").mkdir(parents=True)
    (tmp_path / "backend" / "src" / "a.ts").write_text("export const a = 1;\n")
    (tmp_path / "backend" / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "backend" / "node_modules" / "x" / "index.js").write_text("evil")
    (tmp_path / "backend" / "reports").mkdir()
    (tmp_path / "backend" / "reports" / "old.xml").write_text("<old/>")
    (tmp_path / "link").symlink_to("/etc/passwd")
    return tmp_path


def _profile() -> Any:
    return load_profile(STACKS_DIR, "nestjs-react")


def test_the_container_is_locked_down_and_gets_only_the_workspace(workspace: Path) -> None:
    files = {
        "backend/reports/junit/backend-unit.xml": JUNIT,
        "frontend/reports/junit/frontend-unit.xml": "<testsuites/>",
    }
    engine = FakeEngine(code=1, files=files)
    result = DockerSandbox(_profile(), "img:1", engine).run(
        workspace, SandboxStep.TEST_UNIT, Limits(cpus=1.5, memory_mb=512, pids=64)
    )
    host = engine.config["HostConfig"]
    assert engine.config["NetworkDisabled"] is True and host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True and host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges"]
    assert (host["NanoCpus"], host["Memory"], host["PidsLimit"]) == (1_500_000_000, 512 << 20, 64)
    assert engine.config["User"] == "1000:1000" and engine.config["Env"] == ["CI=true"]
    assert engine.config["Cmd"] == [_profile().commands["test_unit"]]
    with tarfile.open(fileobj=io.BytesIO(engine.archive)) as tar:
        names = sorted(m.name for m in tar.getmembers())
        owners = {(m.uid, m.gid) for m in tar.getmembers()}
    assert names == ["backend", "backend/src", "backend/src/a.ts"]
    assert owners == {(1000, 1000)}
    assert result.results_by_tc() == {
        "TC-UT-0001": TestResult.PASSED,
        "TC-UT-0002": TestResult.FAILED,
    }
    assert not result.passed and result.result_error is None
    assert (result.stdout, result.stderr) == ("out", "err")
    kinds = [c[0] for c in engine.calls]
    assert kinds[-2:] == ["rm", "rm-volume"]


def test_a_timeout_kills_the_container_and_is_an_error(workspace: Path) -> None:
    engine = FakeEngine(code=None)
    result = DockerSandbox(_profile(), "img:1", engine).run(
        workspace, SandboxStep.TYPECHECK, Limits(wall_seconds=1)
    )
    assert result.timed_out and result.result_error == "timed out" and not result.passed
    assert ("kill", "cid") in engine.calls


def test_missing_or_broken_result_files_are_errors(workspace: Path) -> None:
    engine = FakeEngine(files={"backend/reports/junit/backend-unit.xml": JUNIT})
    missing = DockerSandbox(_profile(), "img", engine).run(
        workspace, SandboxStep.TEST_UNIT, Limits()
    )
    assert missing.result_error == "no result file for frontend/reports/junit/frontend-unit.xml"
    broken = FakeEngine(
        files={
            "backend/reports/junit/backend-unit.xml": "<html/>",
            "frontend/reports/junit/frontend-unit.xml": JUNIT,
        }
    )
    result = DockerSandbox(_profile(), "img", broken).run(
        workspace, SandboxStep.TEST_UNIT, Limits()
    )
    assert result.result_error is not None and "not a JUnit report" in result.result_error


def test_coverage_is_read_per_file(workspace: Path) -> None:
    istanbul = {
        "total": {"lines": {"pct": 50}},
        "/workspace/backend/src/order/domain/order.ts": {"lines": {"pct": 90}},
    }
    engine = FakeEngine(
        files={
            "backend/reports/coverage/coverage-summary.json": json.dumps(istanbul),
            "frontend/reports/coverage/coverage-summary.json": json.dumps({"total": {}}),
        }
    )
    result = DockerSandbox(_profile(), "img", engine).run(workspace, SandboxStep.COVERAGE, Limits())
    assert result.passed
    assert result.coverage == {"backend/src/order/domain/order.ts": 90.0}


def test_coverage_py_reports_are_relative_to_their_folder() -> None:
    report = {"meta": {}, "files": {"app/x/domain/a.py": {"summary": {"percent_covered": 87.5}}}}
    path = "backend/reports/coverage/coverage.json"
    assert coverage_lines(json.dumps(report), path) == {"backend/app/x/domain/a.py": 87.5}


def test_files_that_only_declare_have_no_coverage() -> None:
    """Spec 44 section 7: a repository interface beside its token is not 0 % covered code."""

    def file(functions: int, branches: int) -> dict[str, object]:
        return {
            "lines": {"total": 1, "pct": 0},
            "functions": {"total": functions},
            "branches": {"total": branches},
        }

    istanbul = {
        "/workspace/backend/src/x/domain/x-repository.ts": file(0, 0),
        "/workspace/backend/src/x/domain/x.ts": file(1, 0),
        "/workspace/backend/src/x/domain/y.ts": file(0, 2),
    }
    path = "backend/reports/coverage/coverage-summary.json"
    assert coverage_lines(json.dumps(istanbul), path) == {
        "backend/src/x/domain/x.ts": 0.0,
        "backend/src/x/domain/y.ts": 0.0,
    }

    def module(**statements: int) -> dict[str, object]:
        functions = {n: {"summary": {"num_statements": c}} for n, c in statements.items()}
        functions[""] = {"summary": {"num_statements": 4}}
        return {"summary": {"percent_covered": 0.0}, "functions": functions}

    report = {"meta": {}, "files": {"app/repo.py": module(find=0), "app/rule.py": module(f=3)}}
    assert coverage_lines(json.dumps(report), "backend/reports/coverage/coverage.json") == {
        "backend/app/rule.py": 0.0
    }


def test_it_and_st_run_on_an_internal_network_with_a_throwaway_database(
    workspace: Path,
) -> None:
    engine = FakeEngine(files={"backend/reports/junit/backend-it.xml": JUNIT_OK})
    profile = load_profile(STACKS_DIR, "nestjs-react")
    result = DockerSandbox(profile, "img", engine).run(workspace, SandboxStep.TEST_IT, Limits())
    assert result.passed, result.result_error
    names = [c for c, _ in engine.calls]
    assert names[:4] == ["volume", "pull", "network", "start"]
    assert names[-4:] == ["rm", "rm", "rm-network", "rm-volume"]
    step = engine.config
    network = step["HostConfig"]["NetworkMode"]
    assert network.startswith("masterba-sbx-") and step["NetworkDisabled"] is False
    env = dict(e.split("=", 1) for e in step["Env"])
    assert env["DATABASE_URL"].startswith("postgres://app:") and env["DATABASE_URL"].endswith(
        "@db:5432/app"
    )
    assert len(env["JWT_SECRET"]) == 64 and env["ADMIN_LOGIN_ID"] == "admin"
    assert env["DB_SYNC"] == "true"  # spec 44 10.33
    assert not any(k.startswith(("MASTERBA", "ANTHROPIC", "DOCKER")) for k in env)
    assert step["Cmd"][0].startswith("masterba-wait 60 db:5432 || exit 1\n")
    db = engine.configs[f"{network}-db"]
    assert db["Image"] == "postgres:17-alpine"
    assert db["NetworkingConfig"]["EndpointsConfig"][network]["Aliases"] == ["db"]
    password = env["DATABASE_URL"].split(":")[2].split("@")[0]
    assert f"POSTGRES_PASSWORD={password}" in db["Env"]
    st = DockerSandbox(profile, "img", engine).system_command(SandboxStep.TEST_ST)
    assert "npm run --silent build" in st
    assert "masterba-wait 180 127.0.0.1:3000 127.0.0.1:5173" in st
    assert st.splitlines()[-5:] == [
        "( cd e2e && npm run --silent test:st ) > /tmp/step.out 2>&1",
        "s=$?",
        '[ "$s" -eq 0 ] || tail -n 60 /tmp/*.log 2>/dev/null',
        "cat /tmp/step.out",
        'exit "$s"',
    ]
    plain = FakeEngine()
    DockerSandbox(profile, "img", plain).run(workspace, SandboxStep.LINT, Limits())
    assert "network" not in [c for c, _ in plain.calls]
    assert plain.config["HostConfig"]["NetworkMode"] == "none"


def test_steps_without_result_files_pass_on_exit_code(workspace: Path) -> None:
    assert (
        DockerSandbox(_profile(), "img", FakeEngine())
        .run(workspace, SandboxStep.LINT, Limits())
        .passed
    )


def test_a_large_workspace_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("masterba.impl.docker_sandbox.MAX_WORKSPACE_BYTES", 3)
    (tmp_path / "a.txt").write_text("four")
    with pytest.raises(ValueError, match="larger"):
        workspace_archive(tmp_path)


def test_images_are_built_once_per_stack_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack = tmp_path / "demo-stack"
    (stack / "ca").mkdir(parents=True)
    (stack / "Dockerfile").write_text("FROM scratch\n")
    (stack / "ca" / "old.pem").write_text("never sent")
    ca = tmp_path / "proxy.pem"
    ca.write_text("CA")
    monkeypatch.setenv("MASTERBA_SANDBOX_CA_FILE", str(ca))
    engine = FakeEngine()
    tag = ensure_image(engine, stack)
    assert tag == image_tag(stack) == f"masterba-sandbox-demo-stack:{stack_digest(stack)}"
    with tarfile.open(fileobj=io.BytesIO(engine.archive)) as tar:
        assert sorted(tar.getnames()) == ["Dockerfile", "ca/extra.pem"]
    ensure_image(engine, stack)
    assert [c for c in engine.calls if c[0] == "build"] == [("build", tag)]
    (stack / "Dockerfile").write_text("FROM scratch\nRUN true\n")
    assert image_tag(stack) != tag
    assert build_context(stack) != b""


def test_demux_splits_stdout_and_stderr() -> None:
    frames = b"\x01\x00\x00\x00\x00\x00\x00\x03out" + b"\x02\x00\x00\x00\x00\x00\x00\x03err"
    assert demux(frames) == ("out", "err")
    assert demux(b"plain tty text") == ("plain tty text", "")


def test_wait_asks_in_short_turns_until_the_container_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from masterba.impl import docker_sandbox
    from masterba.impl.docker_sandbox import DockerEngine

    monkeypatch.setattr(docker_sandbox, "WAIT_TURN_SECONDS", 0.01)
    asked: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.extensions["timeout"]["read"])
        if len(asked) < 4:
            raise httpx.ReadTimeout("turn over", request=request)
        return httpx.Response(200, json={"StatusCode": 3})

    engine = DockerEngine(host="tcp://docker:2375")
    engine._client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://docker")
    assert engine.wait("c1", 30.0) == 3
    assert len(asked) == 4 and max(asked) <= 0.01


def test_wait_gives_up_after_the_wall_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from masterba.impl import docker_sandbox
    from masterba.impl.docker_sandbox import DockerEngine

    monkeypatch.setattr(docker_sandbox, "WAIT_TURN_SECONDS", 0.01)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("still running", request=request)

    engine = DockerEngine(host="tcp://docker:2375")
    engine._client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://docker")
    assert engine.wait("c1", 0.05) is None


def test_the_system_steps_run_inside_the_working_hours_of_the_project(workspace: Path) -> None:
    """Spec 45 section 6: a Saturday night run moves the system's clock to Friday 10:00 JST."""
    engine = FakeEngine(files={"backend/reports/junit/backend-it.xml": JUNIT_OK})
    profile = load_profile(STACKS_DIR, "nestjs-react")
    saturday_night = dt.datetime(2026, 12, 19, 13, 0, tzinfo=dt.UTC)  # 22:00 JST
    sandbox = DockerSandbox(profile, "img", engine, now=lambda: saturday_night)
    limits = Limits(clock=SandboxClock("auto", "Asia/Tokyo"))
    result = sandbox.run(workspace, SandboxStep.TEST_IT, limits)
    env = dict(e.split("=", 1) for e in engine.config["Env"])
    assert env["FAKETIME"] == "-129600"  # Friday 10:00 JST, 36 hours before
    assert env["LD_PRELOAD"] == FAKETIME_LIBRARY and env["FAKETIME_DONT_FAKE_MONOTONIC"] == "1"
    assert result.clock == "2026-12-18T01:00:00+00:00"
    # A unit step never moves the clock, and the real clock is the default.
    DockerSandbox(profile, "img", engine, now=lambda: saturday_night).run(
        workspace, SandboxStep.LINT, limits
    )
    assert not any(e.startswith("FAKETIME") for e in engine.config["Env"])
    plain = DockerSandbox(profile, "img", engine, now=lambda: saturday_night).run(
        workspace, SandboxStep.TEST_IT, Limits()
    )
    assert plain.clock is None and "LD_PRELOAD" not in str(engine.config["Env"])


def test_each_stack_image_installs_libfaketime_at_one_path() -> None:
    for stack in ("nestjs-react", "fastapi-react"):
        dockerfile = (STACKS_DIR / stack / "Dockerfile").read_text(encoding="utf-8")
        assert "libfaketime" in dockerfile and FAKETIME_LIBRARY in dockerfile


def test_every_key_the_app_reads_gets_a_random_test_value(workspace: Path) -> None:
    """Spec 45 section 6: *_KEY, *_SECRET and *_TOKEN names found in the code are set."""
    (workspace / "backend" / "src").mkdir(parents=True, exist_ok=True)
    (workspace / "backend" / "src" / "lookup.ts").write_text(
        "const key = process.env.EMPLOYEE_LOOKUP_API_KEY; const t = process.env['MAIL_TOKEN'];\n"
        "const own = process.env.JWT_SECRET; const n = process.env.PORT;\n",
        encoding="utf-8",
    )
    assert app_secret_names(workspace) == ["EMPLOYEE_LOOKUP_API_KEY", "JWT_SECRET", "MAIL_TOKEN"]
    engine = FakeEngine(files={"backend/reports/junit/backend-it.xml": JUNIT_OK})
    profile = load_profile(STACKS_DIR, "nestjs-react")
    DockerSandbox(profile, "img", engine).run(workspace, SandboxStep.TEST_IT, Limits())
    env = dict(e.split("=", 1) for e in engine.config["Env"])
    assert len(env["EMPLOYEE_LOOKUP_API_KEY"]) == 64 and len(env["MAIL_TOKEN"]) == 64
    assert env["JWT_SECRET"] != env["MAIL_TOKEN"] and "PORT" not in env


def test_the_docker_step_has_a_database_and_brings_only_migration_files_back(
    tmp_path: Path,
) -> None:
    """Spec 50 section 3.2."""
    folder = "backend/migrations"
    engine = FakeEngine(
        files={
            f"{folder}/1-schema.js": "one",
            f"{folder}/README.md": "no",
            f"{folder}/deep/2-schema.js": "no",
        }
    )
    sandbox = DockerSandbox(load_profile(STACKS_DIR, "nestjs-react"), "image", engine)
    result = sandbox.run(tmp_path, SandboxStep.MIGRATION, Limits())
    assert result.passed and result.files == {f"{folder}/1-schema.js": "one"}
    command = engine.config["Cmd"][0]
    assert "db:5432" in command and "migration:generate" in command
    engine.code = 1
    assert sandbox.run(tmp_path, SandboxStep.MIGRATION, Limits()).files == {}


SEEDER = """
const loginId = process.env.INITIAL_ADMIN_LOGIN_ID;
const password = process.env.INITIAL_ADMIN_PASSWORD;
const name = process.env.INITIAL_ADMIN_NAME;
const mail = process.env.INITIAL_ADMIN_EMAIL ?? '';
const mode = process.env.APP_MODE;
const now = process.env.SYSTEM_FIXED_NOW;
const size = process.env.PAGE_SIZE ?? '50';
"""


def test_an_account_setting_and_an_example_value_reach_the_step(workspace: Path) -> None:
    """Spec 47 6.15: RUN-0005 of the car booking project had no INITIAL_ADMIN_NAME."""
    profile = load_profile(STACKS_DIR, "nestjs-react")
    source = workspace / "backend/src/identity/interface/initial-admin-seeder.ts"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(SEEDER, encoding="utf-8")
    example = workspace / ".env.example"
    example.write_text(
        "INITIAL_ADMIN_LOGIN_ID=fleet\nINITIAL_ADMIN_NAME=\nPAGE_SIZE=20 # rows\n"
        "# APP_MODE=real\nPATH=/evil\nADMIN_LOGIN_ID=other\n",
        encoding="utf-8",
    )
    values = app_values(workspace, profile)
    assert values["INITIAL_ADMIN_NAME"].startswith("試験 利用者")
    assert values["INITIAL_ADMIN_LOGIN_ID"] != "fleet"  # a generated value wins
    assert values["PAGE_SIZE"] == "20"
    absent = {"INITIAL_ADMIN_EMAIL", "APP_MODE", "SYSTEM_FIXED_NOW", "PATH"}
    assert not absent & set(values)
    log = "ERROR missing: INITIAL_ADMIN_NAME, INITIAL_ADMIN_EMAIL, APP_MODE, PAGE_SIZE"
    assert unset_settings(workspace, profile, log) == ["APP_MODE"]

    engine = FakeEngine(files={"backend/reports/junit/backend-it.xml": JUNIT_OK})
    DockerSandbox(profile, "img", engine).run(workspace, SandboxStep.TEST_IT, Limits())
    env = dict(e.split("=", 1) for e in engine.config["Env"])
    assert env["INITIAL_ADMIN_NAME"] == values["INITIAL_ADMIN_NAME"]
    assert env["ADMIN_LOGIN_ID"] == "admin" and env["PAGE_SIZE"] == "20"

    example.write_text("APP_MODE=real\n", encoding="utf-8")
    assert unset_settings(workspace, profile, log) == []
