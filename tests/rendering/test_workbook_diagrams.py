"""Diagrams drawn as pictures in workbooks (spec 34)."""

import base64
import os
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from factories import make_basic, make_basic_item, make_document, tiny_png
from masterba.models import DetailDesignContent, DetailDesignItem, DocumentDiagram
from masterba.models.enums import DetailDesignKind, DiagramKind, DocType
from masterba.rendering import diagram_images as diagram_images_module
from masterba.rendering.context import EMPTY_CONTEXT, DiagramImage, RenderContext
from masterba.rendering.diagram_images import (
    BROWSER_ENV,
    ChromiumRenderer,
    diagram_images,
    diagram_key,
    find_browser,
    page_html,
    png_size,
)
from masterba.rendering.engine import (
    DIAGRAM_SHEET,
    DIAGRAM_SHEET_NOTE,
    DIAGRAM_SHEET_PICTURES_NOTE,
    PICTURE_MAX_WIDTH,
    SEE_BELOW,
    render_document,
)
from masterba.rendering.template import load_template, resolve_template
from masterba.rendering.xlsxio import workbook_bytes

TEMPLATES = Path(__file__).parents[2] / "templates"


class FakeRenderer:
    def __init__(self, png: bytes | None = None) -> None:
        self.png = png if png is not None else tiny_png()
        self.calls: list[str] = []

    def render(self, source: str) -> bytes | None:
        self.calls.append(source)
        return self.png


BASIC = make_document(DocType.BASIC_DESIGN)
SCREEN = f"{BASIC.id}#item.1"
SEQUENCE = DocumentDiagram(
    kind=DiagramKind.SEQUENCE,
    title="ログイン",
    source="sequenceDiagram\n  利用者->>画面: ログイン",
    refs=[SCREEN],
)
FLOW = DocumentDiagram(
    kind=DiagramKind.SCREEN_FLOW,
    title="画面遷移",
    source="stateDiagram-v2\n  [*] --> Login",
    refs=[SCREEN],
)
WIREFRAME = DocumentDiagram(
    kind=DiagramKind.WIREFRAME, title="ログイン画面", source="[ Email ]", refs=[SCREEN]
)


def basic_content(*diagrams: DocumentDiagram) -> Any:
    return make_basic(make_basic_item(BASIC.id, 1)).model_copy(update={"diagrams": list(diagrams)})


def pictures(*diagrams: DocumentDiagram, png: bytes | None = None) -> RenderContext:
    data = png or tiny_png()
    width, height = png_size(data) or (0, 0)
    images = {diagram_key(d.kind, d.source): DiagramImage(data, width, height) for d in diagrams}
    return RenderContext(images=images, codes={SCREEN: "SCR-0001"})


def render_basic(context: RenderContext, *diagrams: DocumentDiagram) -> Workbook:
    template = resolve_template(TEMPLATES, "default", DocType.BASIC_DESIGN)
    return render_document(BASIC, basic_content(*diagrams), template, context)


def placed(wb: Workbook, sheet: str) -> list[Any]:
    ws: Any = wb[sheet]
    return list(ws._images)


def breaks(wb: Workbook, sheet: str) -> int:
    ws: Any = wb[sheet]
    return len(ws.row_breaks.brk)


def texts(wb: Workbook, sheet: str) -> list[str]:
    return [str(c.value) for row in wb[sheet].iter_rows() for c in row if c.value is not None]


def test_each_picture_goes_on_the_sheet_of_its_kind() -> None:
    wb = render_basic(pictures(SEQUENCE, FLOW), SEQUENCE, FLOW, WIREFRAME)
    flow = placed(wb, "画面遷移図")
    assert len(flow) == 1 and len(placed(wb, "システム構成図・業務フロー")) == 1
    assert not placed(wb, "画面一覧") and not placed(wb, DIAGRAM_SHEET)
    assert "図2　画面遷移図：画面遷移" in texts(wb, "画面遷移図")
    assert "図1　シーケンス図：ログイン" in texts(wb, "システム構成図・業務フロー")
    assert "対象：SCR-0001" in texts(wb, "画面遷移図")
    # The shell note is replaced, and the first picture after a note does not break the page.
    assert SEE_BELOW in texts(wb, "画面遷移図") and "（画面遷移図は別途添付）" not in texts(
        wb, "画面遷移図"
    )
    assert breaks(wb, "画面遷移図") == 0
    assert wb[DIAGRAM_SHEET]["A2"].value == DIAGRAM_SHEET_PICTURES_NOTE
    # Shown at the CSS size: half the PNG pixels.
    assert (flow[0].width, flow[0].height) == (200, 100)


def test_detail_pictures_follow_their_table_each_on_a_new_page() -> None:
    doc = make_document(DocType.DETAIL_DESIGN)
    step = DetailDesignItem(
        item_id=f"{doc.id}#item.1",
        kind=DetailDesignKind.PROCESSING_STEP,
        name="打刻",
        spec="1\n2\n3",
    )
    table = DetailDesignItem(
        item_id=f"{doc.id}#item.2", kind=DetailDesignKind.DB_TABLE, name="勤怠", spec="t"
    )
    diagrams = [
        DocumentDiagram(kind=kind, title=title, source=source, refs=[ref])
        for kind, title, source, ref in (
            (DiagramKind.SEQUENCE, "A", "sequenceDiagram\n a->>b: x", step.item_id),
            (DiagramKind.FLOW, "B", "flowchart LR\n a-->b", step.item_id),
            (DiagramKind.ER, "C", "erDiagram\n A ||--o{ B : has", table.item_id),
        )
    ]
    content = DetailDesignContent(items=[step, table], diagrams=diagrams)
    template = resolve_template(TEMPLATES, "default", DocType.DETAIL_DESIGN)
    wb = render_document(doc, content, template, pictures(*diagrams))
    assert len(placed(wb, "処理一覧")) == 2 and len(placed(wb, "テーブル定義")) == 1
    assert breaks(wb, "処理一覧") == 2 and breaks(wb, "テーブル定義") == 1
    first, second = (img.anchor for img in placed(wb, "処理一覧"))
    ws: Any = wb["処理一覧"]
    assert ws.row_dimensions[8].height >= 3 * 15  # wrapped rows get a height before anchoring
    assert int(first[1:]) > 8  # below the table
    assert int(second[1:]) > int(first[1:]) + 100 // 20  # below the first picture


def test_a_large_picture_is_scaled_to_one_page() -> None:
    wb = render_basic(pictures(FLOW, png=tiny_png(4000, 1000)), FLOW)
    picture = placed(wb, "画面遷移図")[0]
    assert (picture.width, picture.height) == (PICTURE_MAX_WIDTH, 240)


def test_a_template_without_the_sheet_puts_pictures_on_the_diagram_list() -> None:
    template = load_template(TEMPLATES / "companies" / "sample-sier" / "BASIC_DESIGN.template.json")
    wb = render_document(BASIC, basic_content(FLOW), template, pictures(FLOW))
    assert len(placed(wb, DIAGRAM_SHEET)) == 1
    assert breaks(wb, DIAGRAM_SHEET) == 1


def test_without_pictures_the_workbook_is_as_before() -> None:
    context = RenderContext(codes={SCREEN: "SCR-0001"})
    plain = render_basic(context, SEQUENCE, FLOW)
    assert workbook_bytes(plain) == workbook_bytes(render_basic(context, SEQUENCE, FLOW))
    assert not any(placed(plain, name) for name in plain.sheetnames)
    assert "（画面遷移図は別途添付）" in texts(plain, "画面遷移図")
    assert plain[DIAGRAM_SHEET]["A2"].value == DIAGRAM_SHEET_NOTE


def test_the_same_pictures_give_the_same_bytes() -> None:
    first = workbook_bytes(render_basic(pictures(SEQUENCE, FLOW), SEQUENCE, FLOW))
    second = workbook_bytes(render_basic(pictures(SEQUENCE, FLOW), SEQUENCE, FLOW))
    assert first == second
    assert first != workbook_bytes(render_basic(EMPTY_CONTEXT, SEQUENCE, FLOW))


def test_the_cache_draws_each_picture_once(tmp_path: Path) -> None:
    renderer = FakeRenderer()
    images, written = diagram_images([SEQUENCE, FLOW, WIREFRAME], tmp_path, renderer, True)
    assert len(images) == 2 and len(written) == 2 and len(renderer.calls) == 2
    again, written_again = diagram_images([SEQUENCE, FLOW], tmp_path, FakeRenderer(b""), True)
    assert again == images and written_again == []
    other = tmp_path / "other"
    _, nothing = diagram_images([SEQUENCE], other, FakeRenderer(), False)
    assert nothing == [] and not other.exists()


def test_a_picture_that_is_not_a_png_is_left_out(tmp_path: Path) -> None:
    images, written = diagram_images([SEQUENCE], tmp_path, FakeRenderer(b"nope"), True)
    assert images == {} and written == [] and not any(tmp_path.iterdir())
    assert png_size(b"nope") is None


def test_the_page_never_closes_its_script() -> None:
    html = page_html("graph TD\n A[</script><script>x</script>]")
    assert "</script><script>x" not in html
    assert "\\u003c/script>" in html


def test_finding_the_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert find_browser() is None  # the suite runs with MASTERBA_CHROMIUM=off
    monkeypatch.setenv(BROWSER_ENV, str(tmp_path / "missing"))
    assert find_browser() is None
    browser = tmp_path / "chrome"
    browser.write_text("")
    monkeypatch.setenv(BROWSER_ENV, str(browser))
    assert find_browser() == browser
    monkeypatch.delenv(BROWSER_ENV)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "pw"))
    monkeypatch.setenv("HOME", str(tmp_path))
    shell = tmp_path / "pw" / "chromium_headless_shell-1" / "linux" / "chrome-headless-shell"
    shell.parent.mkdir(parents=True)
    shell.write_text("")
    assert find_browser() == shell


FAKE_BROWSER = """\
import sys
if "SANDBOX" == "abort" and "--no-sandbox" not in sys.argv:
    sys.exit(134)
if "--dump-dom" in sys.argv:
    print('<html><body BODY><svg></svg></body></html>')
"""


def fake_browser(tmp_path: Path, body: str, sandbox: str = "ok") -> Path:
    script = tmp_path / "browser.py"
    script.write_text(FAKE_BROWSER.replace("BODY", body).replace("SANDBOX", sandbox))
    launcher = tmp_path / "browser"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return launcher


@pytest.mark.skipif(os.name == "nt", reason="shell launcher")
def test_the_renderer_reads_the_picture_from_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diagram_images_module, "_needs_no_sandbox", lambda: False)
    png = base64.b64encode(tiny_png()).decode()
    data = ChromiumRenderer(fake_browser(tmp_path, f'data-masterba-png="{png}"')).render("x")
    assert data is not None and png_size(data) == (400, 200)
    aborts = fake_browser(tmp_path, f'data-masterba-png="{png}"', sandbox="abort")
    assert ChromiumRenderer(aborts).render("x") is not None  # retried without the sandbox
    error = 'data-masterba-error="too large"'
    assert ChromiumRenderer(fake_browser(tmp_path, error)).render("x") is None
    not_png = base64.b64encode(b"nope").decode()
    assert (
        ChromiumRenderer(fake_browser(tmp_path, f'data-masterba-png="{not_png}"')).render("x")
        is None
    )
    assert ChromiumRenderer(Path("/bin/false")).render("x") is None
    assert ChromiumRenderer(tmp_path / "missing").render("x") is None


def test_a_browser_that_times_out_is_run_once_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    calls: list[int] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("browser", 1)
        return subprocess.CompletedProcess(["browser"], 0, stdout="<body></body>", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(diagram_images_module, "_needs_no_sandbox", lambda: False)
    assert ChromiumRenderer(Path("/bin/true")).render("x") is None  # no picture, but it ran twice
    assert len(calls) == 2
    calls.clear()

    def always_times_out(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(1)
        raise subprocess.TimeoutExpired("browser", 1)

    monkeypatch.setattr(subprocess, "run", always_times_out)
    assert ChromiumRenderer(Path("/bin/true")).render("x") is None
    assert len(calls) == 2


@pytest.mark.slow
def test_a_real_browser_draws_japanese_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BROWSER_ENV)
    browser = find_browser()
    if browser is None:
        pytest.skip("no Chromium or Chrome on this machine")
    data = ChromiumRenderer(browser).render(SEQUENCE.source)
    assert data is not None
    width, height = png_size(data) or (0, 0)
    assert width % 2 == 0 and height % 2 == 0 and width > 100
    assert ChromiumRenderer(browser).render("flowchart LR\n A -->") is None
