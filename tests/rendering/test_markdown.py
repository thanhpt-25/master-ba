"""Markdown documents with a Mermaid trace diagram (spec 31 part A)."""

import re
import subprocess
from pathlib import Path

import pytest

from factories import make_brd, make_brd_item, make_document
from masterba.cli import main
from masterba.models import DocumentSection
from masterba.models.enums import DocType, SectionKey
from masterba.rendering import markdown_document, render_markdown
from masterba.rendering.catalog import doc_spec
from masterba.rendering.context import RenderContext, TraceRow
from masterba.rendering.markdown import (
    MAX_DIAGRAM_EDGES,
    NO_LINKS,
    trace_diagram,
    trace_edges,
)
from masterba.rendering.md_shells import NO_ROWS
from masterba.trace_store import ProjectStore, latest_documents

BRD = "DOC-BRD-0001"


def _headings(text: str) -> list[str]:
    return re.findall(r"^## (.+)$", text, flags=re.M)


def _mermaid(text: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)```", text, flags=re.S)


def _head(root: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout


def test_every_document_type_has_one_heading_per_sheet_in_workbook_order(
    chain: ProjectStore,
) -> None:
    seen = set()
    for doc, _ in latest_documents(chain):
        text = render_markdown(chain, doc.id)
        names = [s.name for s in doc_spec(doc.type).sheets if not s.is_cover]
        assert _headings(text) == names, doc.id
        assert text.startswith(f"---\ndocument: {doc.id}\ntype: {doc.type.value}\n")
        seen.add(doc.type)
    assert {DocType.BRD, DocType.SRS, DocType.BASIC_DESIGN, DocType.DETAIL_DESIGN} <= seen
    assert {DocType.TEST_IT, DocType.TEST_ST, DocType.TEST_UT} <= seen


def test_the_trace_diagram_draws_exactly_the_link_ends_of_the_table(chain: ProjectStore) -> None:
    text = render_markdown(chain, "DOC-BASIC_DESIGN-0001")
    (diagram,) = _mermaid(text)
    assert diagram.startswith("flowchart LR\n")
    assert 'subgraph up["上流"]' in diagram and 'subgraph doc["基本設計書"]' in diagram
    nodes = dict(re.findall(r'^\s+(n\d+)\["([^"]*)"\]$', diagram, flags=re.M))
    edges = re.findall(r"^\s+(n\d+) --> (n\d+)$", diagram, flags=re.M)
    assert edges and all(a in nodes and b in nodes for a, b in edges)
    assert any(label.startswith("REQ-") for label in nodes.values())
    assert any(label.startswith(("FN-", "SCR-", "IF-", "TBL-")) for label in nodes.values())
    assert any(label.startswith("TC-IT-") for label in nodes.values())  # downstream tests


def test_test_specifications_have_no_trace_diagram_and_drop_hand_entry_columns(
    chain: ProjectStore,
) -> None:
    text = render_markdown(chain, "DOC-TEST_IT-0001")
    assert _mermaid(text) == []
    header = next(line for line in text.splitlines() if line.startswith("| テスト項番"))
    assert "期待結果" in header and "判定" not in header and "実施日" not in header


def test_rendering_twice_is_identical_and_writes_nothing(chain: ProjectStore) -> None:
    before = _head(chain.root)
    assert render_markdown(chain, BRD) == render_markdown(chain, BRD)
    assert _head(chain.root) == before


def _brd_text(description: str, body: str = "Why.\nAnd how.") -> str:
    doc = make_document(DocType.BRD)
    item = make_brd_item(doc.id, 1, description=description)
    content = make_brd(item).model_copy(
        update={
            "sections": [
                DocumentSection(key=SectionKey.BACKGROUND, body=body, sources=["intake/a.txt#L1"])
            ]
        }
    )
    return markdown_document(doc, content, RenderContext())


def test_cells_and_prose_are_escaped() -> None:
    text = _brd_text("a | b\nnext <script>alert(1)</script>", body="<b>x</b>\nline two")
    row = next(line for line in text.splitlines() if line.startswith("| REQ-0001"))
    assert "a \\| b<br>next &lt;script&gt;alert(1)&lt;/script&gt;" in row
    assert "<script>" not in text and "<b>" not in text
    assert "&lt;b&gt;x&lt;/b&gt;  \nline two" in text
    assert "**出典**\n\n- intake/a.txt#L1" in text


def test_an_empty_table_and_a_document_without_links_say_so() -> None:
    text = _brd_text("Plain text.")
    out_of_scope = text.split("## 対象外業務\n\n", 1)[1]
    assert out_of_scope.startswith(NO_ROWS)
    assert text.rstrip().endswith(NO_LINKS)


def test_mermaid_labels_are_quoted_safely_and_big_graphs_are_left_out() -> None:
    rows = [TraceRow("D#item.1", 'Say "hi" <now>', ("REQ-0001",), ("TC-IT-0001",), "SCR-0001")]
    context = RenderContext(names={"REQ-0001": "Login"}, codes={})
    lines = trace_diagram("基本設計書", rows, context)
    assert '    n1["REQ-0001<br/>Login"]' in lines
    assert '    n2["SCR-0001<br/>Say #quot;hi#quot; #lt;now#gt;"]' in lines
    assert lines[-3:] == ["  n1 --> n2", "  n2 --> n3", "```"]
    assert trace_edges(rows) == [("REQ-0001", "D#item.1"), ("D#item.1", "TC-IT-0001")]
    many = [
        TraceRow(f"D#item.{i}", "x", (f"REQ-{i:04d}",), (), f"FN-{i:04d}")
        for i in range(1, MAX_DIAGRAM_EDGES + 2)
    ]
    (line,) = trace_diagram("基本設計書", many, RenderContext())
    assert str(MAX_DIAGRAM_EDGES + 1) in line


@pytest.mark.parametrize("fmt", ["md", "xlsx"])
def test_cli_exports_a_document(
    chain: ProjectStore, tmp_path: Path, capsys: pytest.CaptureFixture[str], fmt: str
) -> None:
    root = chain.root.parent
    templates = Path(__file__).parents[2] / "templates"
    subprocess.run(["cp", "-r", str(templates), str(root / "templates")], check=True)
    out = tmp_path / f"brd.{fmt}"
    args = ["--root", str(root), "export", "document", "--project", "PRJ-001"]
    assert main([*args, "--doc", BRD, "--format", fmt, "--out", str(out)]) == 0
    assert f'"format": "{fmt}"' in capsys.readouterr().out
    if fmt == "md":
        assert out.read_text("utf-8") == render_markdown(chain, BRD)
    else:
        assert out.read_bytes()[:2] == b"PK"
    assert main([*args]) != 0  # --doc is required for a document
