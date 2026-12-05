"""Diagrams drawn by the design agents, stored and printed (spec 31 part B)."""

import re
import subprocess
import zipfile
from io import BytesIO
from pathlib import Path
from typing import TypeVar

import pytest
from openpyxl import load_workbook

from factories import (
    design_ref,
    detail_ref,
    draft_for,
    intake_path,
    login_design_draft,
    login_detail_draft,
    login_srs_draft,
    login_test_draft,
    login_unit_draft,
    qa_pass,
    tiny_png,
)
from masterba.agents import BasicDesignDraft, DetailDesignDraft
from masterba.agents.diagrams import DraftDiagram
from masterba.llm import FakeLLM
from masterba.models import BasicDesignContent, DetailDesignContent
from masterba.models.enums import DiagramKind, TeamRunStatus
from masterba.pipeline import run_basic_design, run_brd, run_detail_design, run_srs
from masterba.rendering import project, render_bytes, render_markdown, render_to_project
from masterba.rendering.diagram_images import CACHE_DIR
from masterba.rendering.engine import DIAGRAM_SHEET
from masterba.trace_store import ProjectStore, get_document

TEMPLATES = Path(__file__).parents[2] / "templates"
BASIC, DETAIL = "DOC-BASIC_DESIGN-0001", "DOC-DETAIL_DESIGN-0001"
SEQUENCE = DraftDiagram(
    kind=DiagramKind.SEQUENCE,
    title="Sign in",
    source="sequenceDiagram\n  actor User\n  User->>Login screen: email, password\n"
    "  Login screen->>Authentication: check\n  Authentication-->>Login screen: session",
    refs=[design_ref(1), design_ref(2)],
)
SCREEN_FLOW = DraftDiagram(
    kind=DiagramKind.SCREEN_FLOW,
    title="Screens",
    source="stateDiagram-v2\n  [*] --> Login\n  Login --> [*]",
    refs=[design_ref(1)],
)
WIREFRAME = DraftDiagram(
    kind=DiagramKind.WIREFRAME,
    title="Login screen",
    source="[ Email ]\n[ Password ]\n( Sign in )",
    refs=[design_ref(1)],
)
API_SEQUENCE = DraftDiagram(
    kind=DiagramKind.SEQUENCE,
    title="Order history",
    source="sequenceDiagram\n  Client->>OrderHistoryApi: GET orders",
    refs=[detail_ref(5)],
)


Draft = TypeVar("Draft", BasicDesignDraft, DetailDesignDraft)


def _with(draft: Draft, *diagrams: DraftDiagram) -> Draft:
    return draft.model_copy(update={"diagrams": list(diagrams)})


def build(store: ProjectStore) -> tuple[FakeLLM, FakeLLM]:
    login = "login_system.txt"
    run_brd(store, TEMPLATES, FakeLLM([draft_for(login), qa_pass()]), intake_path(login))
    run_srs(store, TEMPLATES, FakeLLM([login_srs_draft(), qa_pass()]))
    # A bad diagram is dropped, not sent back (spec 36): the design is accepted in one round.
    bad = SEQUENCE.model_copy(update={"title": "Broken", "source": "graph TD"})
    designer = FakeLLM([_with(login_design_draft(), bad, SEQUENCE, SCREEN_FLOW, WIREFRAME)])
    basic = run_basic_design(
        store,
        TEMPLATES,
        designer,
        tester_llm=FakeLLM([login_test_draft()]),
        qa_llm=FakeLLM([qa_pass(), qa_pass()]),
    )
    assert basic.status is TeamRunStatus.DONE
    detailer = FakeLLM([_with(login_detail_draft(), API_SEQUENCE)])
    detail = run_detail_design(
        store,
        TEMPLATES,
        detailer,
        tester_llm=FakeLLM([login_unit_draft()]),
        qa_llm=FakeLLM([qa_pass(), qa_pass()]),
    )
    assert detail.status is TeamRunStatus.DONE
    return designer, detailer


def test_a_bad_diagram_is_dropped_and_the_good_ones_are_stored(store: ProjectStore) -> None:
    designer, _ = build(store)
    assert len(designer.calls) == 1
    _, basic = get_document(store, BASIC)
    assert isinstance(basic, BasicDesignContent)
    assert [d.kind for d in basic.diagrams] == [
        DiagramKind.SEQUENCE,
        DiagramKind.SCREEN_FLOW,
        DiagramKind.WIREFRAME,
    ]
    assert basic.diagrams[0].source == SEQUENCE.source
    _, detail = get_document(store, DETAIL)
    assert isinstance(detail, DetailDesignContent)
    assert [d.title for d in detail.diagrams] == ["Order history"]


def _section(text: str, heading: str) -> str:
    return text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]


def test_markdown_prints_each_diagram_under_its_sheet(store: ProjectStore) -> None:
    build(store)
    text = render_markdown(store, BASIC)
    screens = _section(text, "画面一覧")
    assert "### 画面イメージ: Login screen\n\n対象: SCR-0001\n\n```text\n[ Email ]" in screens
    flow = _section(text, "画面遷移図")
    assert "別途添付" not in flow and "```mermaid\nstateDiagram-v2\n" in flow
    system = _section(text, "システム構成図・業務フロー")
    assert (
        "### シーケンス図: Sign in\n\n対象: SCR-0001, FN-0002\n\n```mermaid\nsequenceDiagram"
        in system
    )
    detail = render_markdown(store, DETAIL)
    assert "```mermaid\nsequenceDiagram\n  Client->>OrderHistoryApi" in _section(detail, "処理一覧")
    assert len(re.findall(r"^```mermaid$", text, flags=re.M)) == 3  # 2 drawn + trace diagram


def test_the_workbook_lists_the_diagram_sources(store: ProjectStore) -> None:
    build(store)
    path = store.root.parent / "out.xlsx"
    path.write_bytes(render_bytes(store, BASIC, TEMPLATES))
    wb = load_workbook(path)
    assert wb.sheetnames[-1] == DIAGRAM_SHEET
    rows = list(wb[DIAGRAM_SHEET].iter_rows(min_row=5, values_only=True))
    assert [r[:4] for r in rows] == [
        (1, "シーケンス図", "Sign in", "SCR-0001\nFN-0002"),
        (2, "画面遷移図", "Screens", "SCR-0001"),
        (3, "画面イメージ", "Login screen", "SCR-0001"),
    ]
    assert rows[0][4] == SEQUENCE.source
    plain = store.root.parent / "ut.xlsx"
    plain.write_bytes(render_bytes(store, "DOC-TEST_UT-0001", TEMPLATES))
    assert DIAGRAM_SHEET not in load_workbook(plain).sheetnames


class _Drawer:
    """A renderer that draws every source as the same small PNG (spec 34)."""

    def __init__(self) -> None:
        self.calls = 0

    def render(self, source: str) -> bytes | None:
        self.calls += 1
        return tiny_png()


def test_rendering_commits_the_pictures_and_reuses_them(
    store: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    build(store)
    cache = store.path / CACHE_DIR
    assert not cache.exists()  # no browser while the stages ran
    drawer = _Drawer()
    monkeypatch.setattr(project, "default_renderer", lambda: drawer)
    first = render_bytes(store, BASIC, TEMPLATES)
    assert drawer.calls == 2 and not cache.exists()  # a download writes nothing
    assert sum(n.startswith("xl/media/") for n in zipfile.ZipFile(BytesIO(first)).namelist()) == 2
    render_to_project(store, BASIC, TEMPLATES)
    pngs = sorted(p.name for p in cache.iterdir())
    assert len(pngs) == 2
    tracked = subprocess.run(
        ["git", "ls-files", str(cache)], cwd=store.root.parent, capture_output=True, text=True
    ).stdout.split()
    assert sorted(Path(t).name for t in tracked) == pngs
    drawer.calls = 0
    assert render_bytes(store, BASIC, TEMPLATES) == first
    assert drawer.calls == 0  # every picture came from the cache
