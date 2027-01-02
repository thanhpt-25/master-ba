"""The Implementation tab's API: stack, run as a job, code, reports, zip (spec 44 s. 8.1)."""

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_support import PASSWORD, ROLE_NAMES, wait_for
from implhelpers import (
    ENV,
    OK,
    code_for,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    system_green,
    ut,
)
from masterba.api import Settings, create_app
from masterba.impl.docker_sandbox import DockerEngine, SandboxUnavailableError
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.llm import LLM, FakeLLM
from masterba.trace_store import ProjectStore
from masterba.trace_store.git import git_text
from pipeline.test_impl_pipeline import Models, happy_models, happy_sandbox

P = "/api/projects/PRJ-001"
STEP = SandboxStep
UNIT = SandboxStep.TEST_UNIT
NEST = {"profile": "nestjs-react", "options": {"frontend": "react", "database": "postgresql"}}


def build(
    root: Path, frontend: Path, models: Models, sandboxes: list[FakeSandbox] | None
) -> FastAPI:
    def llm_factory(name: str) -> LLM:
        return models.fakes[name]

    settings = Settings(
        root=root,
        llm_factory=llm_factory,
        model="std",
        hash_iterations=1000,
        sandbox_factory=(lambda profile: sandboxes.pop(0)) if sandboxes is not None else None,
    )
    app = create_app(settings, frontend)
    for role, name in ROLE_NAMES.items():
        app.state.masterba.users.add(name, role, PASSWORD)
    return app


def sign_in(app: FastAPI, role: str) -> TestClient:
    client = TestClient(app, headers={"X-MasterBA": "1"})
    reply = client.post("/api/login", json={"name": ROLE_NAMES[role], "password": PASSWORD})
    assert reply.status_code == 200, reply.text
    return client


@pytest.fixture(autouse=True)
def tiers(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def app(seeded_root: Path, frontend: Path) -> Iterator[FastAPI]:
    yield build(seeded_root, frontend, happy_models(), [happy_sandbox()])


def share(app: FastAPI) -> None:
    admin = sign_in(app, "admin")
    for role in ("viewer", "approver"):
        member = {"name": ROLE_NAMES[role], "role": role}
        assert admin.post(f"{P}/members", json=member).status_code == 200


def run_to_done(app: FastAPI) -> dict[str, object]:
    approver = sign_in(app, "approver")
    started = approver.post(f"{P}/stages/impl/run", json={"stack": NEST})
    assert started.status_code == 202, started.text
    job = wait_for(app, approver, started.json()["id"])
    assert job["status"] == "done", job
    result: dict[str, object] = job["result"]
    return result


def test_the_stack_is_chosen_saved_and_committed(app: FastAPI, seeded_root: Path) -> None:
    share(app)
    viewer, approver = sign_in(app, "viewer"), sign_in(app, "approver")
    state = viewer.get(f"{P}/code/stack").json()
    assert {p["id"] for p in state["profiles"]} >= {"nestjs-react", "fastapi-react"}
    nest = next(p for p in state["profiles"] if p["id"] == "nestjs-react")
    assert nest["options"]["frontend"]["values"][0] == "react"
    assert state["choice"] is None and state["locked"] is False
    assert state["can_start"] is True and state["reason"] is None
    assert viewer.put(f"{P}/code/stack", json=NEST).status_code == 403
    assert approver.put(f"{P}/code/stack", json={"profile": "nope-stack"}).status_code == 400
    bad = {"profile": "nestjs-react", "options": {"frontend": "vue"}}
    assert approver.put(f"{P}/code/stack", json=bad).status_code == 400
    assert approver.put(f"{P}/code/stack", json={"profile": "nestjs-react"}).json() == NEST
    assert viewer.get(f"{P}/code/stack").json()["choice"] == NEST
    store = ProjectStore(seeded_root / "projects", "PRJ-001")
    subject = git_text(["log", "-1", "--format=%s"], store.root)
    assert subject is not None and subject.startswith("code(PRJ-001): choose stack nestjs-react")


def test_a_run_goes_through_a_job_and_the_tab_can_read_everything(
    app: FastAPI, seeded_root: Path
) -> None:
    share(app)
    viewer = sign_in(app, "viewer")
    assert viewer.get(f"{P}/code/runs").json() == []
    assert viewer.get(f"{P}/code/tree").json() == []
    assert viewer.get(f"{P}/code/report").status_code == 404
    assert viewer.get(f"{P}/code/zip").status_code == 404
    assert viewer.post(f"{P}/stages/impl/run", json={"stack": NEST}).status_code == 403

    result = run_to_done(app)
    assert result["stage"] == "CODE" and result["status"] == "done"
    assert result["done"] == ["SL-01", "SL-02", "SL-03"]

    [run] = viewer.get(f"{P}/code/runs").json()
    assert run["run_id"] == result["run_id"] and run["status"] == "done"
    assert [s["state"] for s in run["slices"]] == ["done"] * 3
    assert run["slices"][0]["red_attempts"] >= 1 and run["system_done"] is True
    assert run["resumable"] is False

    tree = viewer.get(f"{P}/code/tree").json()
    service = next(f for f in tree if f["path"].endswith("access/application/slice1.service.ts"))
    assert service["unit"]["id"].startswith("CODE-") and service["unit"]["layer"] == "application"
    assert service["unit"]["design_refs"] == ["DOC-DETAIL_DESIGN-0001#item.1"]
    text = viewer.get(f"{P}/code/file", params={"path": service["path"]}).json()
    assert "export class Slice1" in text["text"] and text["truncated"] is False
    assert text["unit"]["id"] == service["unit"]["id"]
    for refused in ("../project.json", "/etc/passwd", "backend/../../x", "node_modules/a.js", ""):
        assert viewer.get(f"{P}/code/file", params={"path": refused}).status_code == 404
    assert viewer.get(f"{P}/code/file", params={"path": "backend/missing.ts"}).status_code == 404

    diff = viewer.get(f"{P}/code/slice-diff", params={"run": run["run_id"], "slice": "SL-01"})
    assert diff.status_code == 200 and "slice1.service.ts" in diff.json()["patch"]
    gone = {"run": run["run_id"], "slice": "SL-09"}
    assert viewer.get(f"{P}/code/slice-diff", params=gone).status_code == 404
    assert (
        viewer.get(f"{P}/code/slice-diff", params={"run": "x", "slice": "SL-01"}).status_code == 404
    )

    model = viewer.get(f"{P}/code/domain-model").json()
    assert "classDiagram" in model["markdown"] and model["model"]["contexts"]
    report = viewer.get(f"{P}/code/report").json()
    assert report["run_id"] == run["run_id"] and report["totals"]["UT"]["passed"] == 5
    assert viewer.get(f"{P}/code/report", params={"run": "RUN-9999"}).status_code == 404
    assert viewer.get(f"{P}/code/report", params={"run": "../x"}).status_code == 404
    sheet = viewer.get(f"{P}/code/report.xlsx")
    assert sheet.status_code == 200 and sheet.content[:2] == b"PK"
    assert "attachment" in sheet.headers["content-disposition"]

    first = viewer.get(f"{P}/code/zip")
    assert first.status_code == 200 and first.headers["content-type"] == "application/zip"
    assert first.content == viewer.get(f"{P}/code/zip").content
    names = zipfile.ZipFile(io.BytesIO(first.content)).namelist()
    assert f"workspace/{service['path']}" in names and "domain-model.md" in names
    assert f"reports/{run['run_id']}.json" in names

    locked = viewer.get(f"{P}/code/stack").json()
    assert locked["locked"] is True and locked["can_start"] is False
    assert "already has code" in locked["reason"]
    approver = sign_in(app, "approver")
    assert approver.put(f"{P}/code/stack", json=NEST).status_code == 409
    again = approver.post(f"{P}/stages/impl/run", json={"stack": NEST})
    assert again.status_code == 400 and "already has code" in again.json()["detail"]
    assert (seeded_root / "projects/PRJ-001/code/stack.json").is_file()


def test_a_run_is_refused_without_a_stack_a_resumable_run_or_docker(
    seeded_root: Path, frontend: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = build(seeded_root, frontend, happy_models(), None)
    share(app)
    approver, viewer = sign_in(app, "approver"), sign_in(app, "viewer")
    assert approver.post(f"{P}/stages/impl/run", json={}).status_code == 400
    assert (
        approver.post(f"{P}/stages/impl/run", json={"stack": {"profile": "zz"}}).status_code == 400
    )
    resume = {"stack": NEST, "resume": "RUN-0009"}
    assert approver.post(f"{P}/stages/impl/run", json=resume).status_code == 409

    def down(self: DockerEngine) -> None:
        raise SandboxUnavailableError("cannot reach Docker at /var/run/docker.sock")

    monkeypatch.setattr(DockerEngine, "ping", down)
    state = viewer.get(f"{P}/code/stack").json()
    assert state["can_start"] is False and "cannot reach Docker" in state["reason"]
    refused = approver.post(f"{P}/stages/impl/run", json={"stack": NEST})
    assert refused.status_code == 503 and "cannot reach Docker" in refused.json()["detail"]


@pytest.mark.usefixtures("count_upgrades")
def test_an_escalated_run_is_listed_with_its_slices_and_can_be_resumed(
    seeded_root: Path, frontend: Path
) -> None:
    from masterba.impl.decision import GapDecision

    looser = GapDecision(
        gap=True,
        description="Staff cannot reset a password.",
        decision="Every role may reset any password.",
        rationale="It makes the test pass.",
        items=["DOC-DETAIL_DESIGN-0001#item.3"],
        effect="looser",
    )
    models = Models(
        strong=[demo_architecture(), OK, code_for(2), code_for(2), looser],
        std=[code_for(1), code_for(2), code_for(2)],
        light=[slice_tests(1), slice_tests(2)],
    )
    first = FakeSandbox()
    first.add(run(UNIT, failed=ut(1)), *green(1))
    first.add(run(UNIT, passed=ut(1), failed=ut(2)))
    for _ in range(4):
        first.add(run(STEP.TYPECHECK), run(STEP.LINT), run(UNIT, passed=ut(1), failed=ut(2)))
    second = FakeSandbox()
    second.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    second.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    app = build(seeded_root, frontend, models, [first, second])
    share(app)
    approver, viewer = sign_in(app, "approver"), sign_in(app, "viewer")
    started = approver.post(f"{P}/stages/impl/run", json={"stack": NEST})
    job = wait_for(app, approver, started.json()["id"])
    assert job["status"] == "escalated" and job["result"]["status"] == "escalated"
    assert "loosen" in job["result"]["known_gap"]  # the decision agent was asked first
    assert job["result"]["stop_reason"] == "safety_limit" and job["result"]["advice"]
    [run_row] = viewer.get(f"{P}/code/runs").json()
    assert run_row["status"] == "escalated" and run_row["resumable"] is True
    assert [s["state"] for s in run_row["slices"]] == ["done", "escalated", "pending"]
    assert run_row["stop_reason"] == "no_progress" and run_row["advice"]
    assert run_row["decisions"] == [] and run_row["replanned"] == []
    assert viewer.get(f"{P}/code/decisions").json() == []
    assert run_row["escalations"] == ["SL-02: still not green after 4 attempts of the coder"]
    diff = viewer.get(f"{P}/code/slice-diff", params={"run": run_row["run_id"], "slice": "SL-01"})
    assert diff.status_code == 200
    assert viewer.get(f"{P}/code/stack").json()["locked"] is False  # no code indexed yet

    models.fakes["light"] = FakeLLM([slice_tests(2), slice_tests(3, "order-history"), e2e_tests()])
    models.fakes["std"] = FakeLLM([code_for(2), code_for(3, "order-history")])
    models.fakes["strong"] = FakeLLM([OK, OK, OK])
    resume = {"resume": run_row["run_id"]}
    resumed = approver.post(f"{P}/stages/impl/run", json=resume)
    assert resumed.status_code == 202
    assert wait_for(app, approver, resumed.json()["id"])["status"] == "done"
    [again] = viewer.get(f"{P}/code/runs").json()
    assert again["status"] == "done" and again["resumable"] is False
    assert [s["state"] for s in again["slices"]] == ["done"] * 3


def test_a_propagated_dr_is_listed_and_applied_through_the_api(
    seeded_root: Path, frontend: Path
) -> None:
    from implhelpers import d
    from masterba.impl.agents import CodeChanges, FileWrite
    from masterba.trace_store import ProjectStore
    from pipeline.test_impl_change import change_password_reset, propagated_dr

    models = happy_models()
    second = FakeSandbox()
    second.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    app = build(seeded_root, frontend, models, [happy_sandbox(), second])
    share(app)
    run_to_done(app)
    viewer, approver = sign_in(app, "viewer"), sign_in(app, "approver")
    assert viewer.get(f"{P}/code/changes").json() == []
    store = ProjectStore(seeded_root / "projects", "PRJ-001")
    change_password_reset(store)
    propagated_dr(store)
    [listed] = viewer.get(f"{P}/code/changes").json()
    assert listed["dr_id"] == "DR-0001" and listed["affected"] == ["SL-02"]

    nothing = approver.post(f"{P}/stages/impl/run", json={"from_dr": "DR-0009"})
    assert nothing.status_code == 404
    models.fakes["strong"] = FakeLLM([OK, OK])
    models.fakes["light"] = FakeLLM([slice_tests(2), e2e_tests()])
    code = CodeChanges(
        files=[
            FileWrite(
                path="backend/src/access/application/slice2.service.ts",
                content=f"// @trace {d(3)}\nexport class Slice2 {{ ttl = 300; }}\n",
            )
        ]
    )
    models.fakes["std"] = FakeLLM([code])
    started = approver.post(f"{P}/stages/impl/run", json={"from_dr": "DR-0001"})
    assert started.status_code == 202, started.text
    job = wait_for(app, approver, started.json()["id"])
    assert job["status"] == "done" and job["result"]["status"] == "done"
    assert viewer.get(f"{P}/code/changes").json() == []
    triggers = {r["run_id"]: r["trigger"] for r in viewer.get(f"{P}/code/runs").json()}
    assert sorted(triggers.values()) == ["DR-0001", "initial"]
    again = approver.post(f"{P}/stages/impl/run", json={"from_dr": "DR-0001"})
    assert again.status_code == 400 and "nothing to re-run" in again.json()["detail"]


def test_the_decisions_made_by_masterba_are_listed(seeded_root: Path, frontend: Path) -> None:
    """Spec 45 section 2.2: only DRs the decision agent approved, newest first."""
    import datetime as dt

    from implhelpers import d
    from masterba.models import DecisionRecord
    from masterba.models.enums import DrStatus, DrTrigger
    from masterba.trace_store import add_decision_record

    store = ProjectStore(seeded_root / "projects", "PRJ-001")
    for number, approver in [
        (1, "masterba:decision-agent"),
        (2, "Neo"),
        (3, "masterba:decision-agent"),
    ]:
        add_decision_record(
            store,
            DecisionRecord(
                id=f"DR-{number:04d}",
                date=dt.date(2026, 12, 19),
                trigger=DrTrigger.DESIGN_GAP,
                description=f"gap {number}",
                decision=f"decision {number}",
                rationale=f"why {number}",
                impacted_items=[d(3)],
                affected_documents=["DOC-DETAIL_DESIGN-0001"],
                status=DrStatus.APPROVED,
                approver=approver,
                source=f"RUN-0001: SL-02: still not green ({number})",
            ),
        )
    app = build(seeded_root, frontend, happy_models(), [happy_sandbox()])
    share(app)
    listed = sign_in(app, "viewer").get(f"{P}/code/decisions").json()
    assert [r["dr_id"] for r in listed] == ["DR-0003", "DR-0001"]
    assert listed[0]["rationale"] == "why 3" and listed[0]["status"] == "approved"
