"""Spec 32 sections 3 and 4: Markdown templates of a set, coverage and issued versions."""

import shutil
import subprocess
from pathlib import Path

import pytest

from masterba import library
from masterba.calibration.profile import CalibrationError
from masterba.cli import main
from masterba.models.enums import DocStatus, DocType
from masterba.rendering import render_markdown
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.project import markdown_path
from masterba.trace_store import ProjectStore, get_document, set_document_status

REPO = Path(__file__).parents[2]
BASIC = "DOC-BASIC_DESIGN-0001"


@pytest.fixture
def templates(chain: ProjectStore) -> Path:
    target = chain.root.parent / "templates"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(REPO / "templates", target)
    return target


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _without(doc_type: DocType, *needles: str) -> bytes:
    """The built-in template of a type with every line holding one of the needles left out."""
    text = (REPO / "templates" / "default" / f"{doc_type.value}.md").read_text("utf-8")
    kept = [line for line in text.split("\n") if not any(n in line for n in needles)]
    return "\n".join(kept).encode("utf-8")


def test_upload_and_removal_are_committed_and_the_builtin_set_is_refused(
    chain: ProjectStore, templates: Path
) -> None:
    root = chain.root.parent
    data = b"# {{$document.title}}\r\n"
    path = library.set_markdown_template(root, "acme", DocType.BRD, data)
    assert path.read_text("utf-8") == "# {{$document.title}}\n"
    assert _git(root, "log", "-1", "--format=%s") == "template(acme): markdown BRD"
    assert library.markdown_template_text(root, "acme", DocType.BRD) == (
        "# {{$document.title}}\n",
        "set",
    )
    assert library.markdown_template_text(root, "acme", DocType.SRS)[1] == "builtin"
    assert "BRD" in library.markdown_types(root, "acme")

    assert library.remove_markdown_template(root, "acme", DocType.BRD) is True
    assert _git(root, "log", "-1", "--format=%s") == "template(acme): remove markdown BRD"
    assert library.remove_markdown_template(root, "acme", DocType.BRD) is False
    with pytest.raises(CalibrationError, match="built-in"):
        library.set_markdown_template(root, "default", DocType.BRD, data)
    with pytest.raises(CalibrationError, match="built-in"):
        library.remove_markdown_template(root, "default", DocType.BRD)


def test_a_refused_upload_changes_nothing(chain: ProjectStore, templates: Path) -> None:
    root = chain.root.parent
    head = _git(root, "rev-parse", "HEAD")
    with pytest.raises(InvalidTemplateError, match="BRD.md line 2: unknown value"):
        library.set_markdown_template(root, "acme", DocType.BRD, b"ok\n{{$nope}}\n")
    with pytest.raises(CalibrationError, match="UTF-8"):
        library.set_markdown_template(root, "acme", DocType.BRD, b"\xff\xfe")
    with pytest.raises(CalibrationError, match="larger"):
        library.set_markdown_template(root, "acme", DocType.BRD, b"x" * 200_001)
    assert not (templates / "companies" / "acme" / "BRD.md").exists()
    assert _git(root, "rev-parse", "HEAD") == head


def test_coverage_lists_exactly_the_kinds_a_template_leaves_out(
    chain: ProjectStore, templates: Path
) -> None:
    root = chain.root.parent
    data = _without(DocType.BASIC_DESIGN, "{{diagrams screen_flow", "{{trace_diagram}}")
    library.set_markdown_template(root, "acme", DocType.BASIC_DESIGN, data)
    brd = _without(DocType.BRD, "{{section constraints}}").replace(b" {{source_ref}} |", b"")
    library.set_markdown_template(root, "acme", DocType.BRD, brd)

    report = library.coverage(templates, "acme", [DocType.BASIC_DESIGN, DocType.BRD, DocType.SRS])
    by_type = {t.doc_type: t for t in report.markdown}
    assert by_type[DocType.BASIC_DESIGN].state == "custom"
    assert by_type[DocType.BASIC_DESIGN].dropped == ["diagram:screen_flow", "trace_diagram"]
    assert by_type[DocType.BRD].dropped == ["field:source_ref", "section:constraints"]
    assert by_type[DocType.SRS].state == "fallback" and by_type[DocType.SRS].dropped == []
    assert report.to_json()["markdown"][0]["dropped"] == ["diagram:screen_flow", "trace_diagram"]
    assert library.coverage(templates, "default", [DocType.BASIC_DESIGN]).gaps == 0


def test_a_clone_copies_the_markdown_templates(chain: ProjectStore, templates: Path) -> None:
    root = chain.root.parent
    library.set_markdown_template(root, "sample-sier", DocType.BRD, b"# {{$document.id}}\n")
    library.clone(root, "sample-sier", "my-sier")
    assert library.markdown_template_text(root, "my-sier", DocType.BRD) == (
        "# {{$document.id}}\n",
        "set",
    )


def test_an_issued_version_keeps_its_markdown_after_a_switch(
    chain: ProjectStore, templates: Path
) -> None:
    root = chain.root.parent
    library.set_markdown_template(root, "sample-sier", DocType.BRD, b"# {{$document.id}} new\n")
    approved, _ = get_document(chain, "DOC-BRD-0001")
    set_document_status(chain, approved.id, approved.version, DocStatus.APPROVED, "test: approve")
    issued_path = markdown_path(chain, approved)
    issued = issued_path.read_text("utf-8")  # written with the workbook when it was rendered
    assert issued.startswith(f"---\ndocument: {approved.id}\n")
    draft, _ = get_document(chain, BASIC)

    library.switch_template(chain, templates, "sample-sier", accept_gaps=True)
    assert issued_path.read_text("utf-8") == issued
    assert markdown_path(chain, draft).read_text("utf-8") == render_markdown(
        chain, BASIC, templates_root=templates, company_id="sample-sier"
    )
    library.reissue(chain, templates, approved.id)
    assert issued_path.read_text("utf-8") == f"# {approved.id} new\n"


def test_the_cli_shows_sets_and_removes_a_template(
    chain: ProjectStore, templates: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = chain.root.parent
    base = ["--root", str(root), "template", "markdown"]
    target = ["--company", "acme", "--type", "BRD"]
    assert main([*base, "show", *target]) == 0
    assert capsys.readouterr().out.startswith("<!-- acme BRD: builtin -->\n---\n")

    good = tmp_path / "brd.md"
    good.write_text("# {{$document.title}}\n", encoding="utf-8")
    assert main([*base, "set", *target, "--file", str(good)]) == 0
    assert '"path"' in capsys.readouterr().out
    assert main([*base, "show", *target]) == 0
    assert capsys.readouterr().out == "<!-- acme BRD: set -->\n# {{$document.title}}\n"

    bad = tmp_path / "bad.md"
    bad.write_text("{{$nope}}\n", encoding="utf-8")
    assert main([*base, "set", *target, "--file", str(bad)]) == 1
    assert "line 1: unknown value $nope" in capsys.readouterr().err
    assert main([*base, "set", *target]) == 1
    assert main([*base, "remove", *target]) == 0
    assert '"removed": true' in capsys.readouterr().out
