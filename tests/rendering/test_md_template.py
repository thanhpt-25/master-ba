"""Markdown templates: the built-in set, validation and company templates (spec 32)."""

import re
import shutil
from pathlib import Path

import pytest

from factories import make_brd, make_brd_item, make_document
from masterba.models.enums import DocType
from masterba.rendering import markdown_document, render_markdown
from masterba.rendering.context import RenderContext
from masterba.rendering.errors import InvalidTemplateError, TemplateNotFoundError
from masterba.rendering.md_shells import NO_ROWS, default_markdown_template, write_defaults
from masterba.rendering.md_template import (
    MAX_TEMPLATE_BYTES,
    parse_markdown_template,
    resolve_markdown_template,
)
from masterba.trace_store import ProjectStore

REPO_TEMPLATES = Path(__file__).parents[2] / "templates"
BRD = "DOC-BRD-0001"


@pytest.mark.parametrize("doc_type", list(DocType))
def test_the_committed_builtin_templates_match_the_catalog(doc_type: DocType) -> None:
    committed = (REPO_TEMPLATES / "default" / f"{doc_type.value}.md").read_text("utf-8")
    assert committed == default_markdown_template(doc_type), (
        "run `uv run python -m masterba.rendering.md_shells`"
    )
    parse_markdown_template(committed, doc_type)


def test_write_defaults_writes_one_file_per_type(tmp_path: Path) -> None:
    (tmp_path / "default").mkdir()
    written = write_defaults(tmp_path)
    assert sorted(p.name for p in written) == sorted(f"{t.value}.md" for t in DocType)


BAD = [
    ("{{$document.nope}}", "line 1: unknown value $document.nope"),
    ("{{$document.status|nope}}", "line 1: unknown value map 'nope'"),
    ("{{weird thing here}}", "line 1: unknown placeholder"),
    ("{{chart x}}", "line 1: unknown directive chart"),
    ("{{section nope}}", "line 1: unknown section nope"),
    ("{{section}}", "line 1: section needs an argument"),
    ("{{trace_diagram x}}", "line 1: trace_diagram takes no argument"),
    ("{{diagrams er}}", "line 1: unknown diagram kind er"),
    ("x\n<!-- rows items -->\n| {{title}} |", "line 2: the rows block is not closed"),
    ("<!-- /rows -->", "line 1: <!-- /rows --> without an open rows block"),
    ("<!-- rows items -->\n<!-- rows items -->\n<!-- /rows -->", "line 2: a rows block cannot"),
    ("<!-- rows items -->\n\n<!-- /rows -->", "line 1: the rows block has no row line"),
    ("<!-- rows items -->\n| plain |\n<!-- /rows -->", "line 2: the row line has no {{field}}"),
    ("<!-- rows items -->\n| {{nope}} |\n<!-- /rows -->", "line 2: unknown field nope"),
    ("<!-- rows items -->\n| {{$document.id}} |\n<!-- /rows -->", "line 2: $document.id is a"),
    ('<!-- rows items where="nope" -->\n| {{title}} |\n<!-- /rows -->', "where 'nope'"),
    ('<!-- rows $trace where="a=b" -->\n| {{code}} |\n<!-- /rows -->', "where applies only"),
    ('<!-- rows $trace odd="1" -->\n| {{code}} |\n<!-- /rows -->', "unknown rows attribute odd"),
    ("<!-- rows $exclusions -->\n| {{item}} |\n<!-- /rows -->", "unknown rows source"),
    ("<!-- rows items -->\n| {{title|nope}} |\n<!-- /rows -->", "unknown value map 'nope'"),
]


@pytest.mark.parametrize(("text", "problem"), BAD)
def test_each_rule_refuses_with_the_line(text: str, problem: str) -> None:
    with pytest.raises(InvalidTemplateError) as caught:
        parse_markdown_template(text, DocType.BRD, "BRD.md")
    assert problem in str(caught.value)
    assert str(caught.value).startswith("BRD.md line ")


def test_every_problem_is_listed_and_size_is_capped() -> None:
    with pytest.raises(InvalidTemplateError) as caught:
        parse_markdown_template("{{$a}}\nok\n{{$b}}", DocType.BRD)
    assert re.findall(r"line (\d+)", str(caught.value)) == ["1", "3"]
    with pytest.raises(InvalidTemplateError, match="larger than"):
        parse_markdown_template("x" * (MAX_TEMPLATE_BYTES + 1), DocType.BRD)


def test_the_test_specifications_list_their_exclusions_and_count_cases() -> None:
    text = "件数 {{$cases.count}}\n<!-- rows $exclusions -->\n| {{item_ref}} |\n<!-- /rows -->"
    template = parse_markdown_template(text, DocType.TEST_IT)
    assert template.data_kinds() == ("header:$cases.count", "list:$exclusions")


CUSTOM = """# {{$document.title}} ({{$document.status|doc_status}})

<!-- rows items where="scope=in" empty="なし" -->
**対象要件**

- {{requirement_id}}: {{title}} / {{scope|scope}}
<!-- /rows -->

<!-- rows items where="scope=out" empty="対象外はありません" -->
- {{requirement_id}}
<!-- /rows -->

{{section background}}

{{sources constraints}}

end
"""


def _brd(**update: object) -> str:
    doc = make_document(DocType.BRD)
    item = make_brd_item(doc.id, 1, description="x")
    content = make_brd(item).model_copy(update=update)
    template = parse_markdown_template(CUSTOM, DocType.BRD)
    return markdown_document(doc, content, RenderContext(), template)


def test_a_custom_template_filters_rows_prints_heads_once_and_says_when_empty() -> None:
    text = _brd()
    assert text.count("**対象要件**") == 1
    assert re.search(r"^- REQ-0001: .+ / ", text, flags=re.M)
    assert "対象外はありません" in text
    assert "なし" not in text
    # a missing section says so; sources without entries print nothing and no blank line doubles
    assert "対象外はありません\n\n（入力資料に記載がないため" in text
    assert "していません。）\n\nend\n" in text


def test_a_company_template_is_used_for_its_type_only(chain: ProjectStore) -> None:
    root = chain.root.parent / "templates"
    folder = root / "companies" / "acme"
    folder.mkdir(parents=True)
    (folder / "BRD.md").write_text(CUSTOM, encoding="utf-8")
    shutil.copytree(REPO_TEMPLATES / "default", root / "default", dirs_exist_ok=True)
    assert resolve_markdown_template(root, "acme", DocType.BRD).path == folder / "BRD.md"
    assert resolve_markdown_template(root, "acme", DocType.SRS).path == root / "default" / "SRS.md"

    brd = render_markdown(chain, BRD, templates_root=root, company_id="acme")
    assert brd.startswith("# ") and "**対象要件**" in brd
    srs = render_markdown(chain, "DOC-SRS-0001", templates_root=root, company_id="acme")
    assert srs == render_markdown(chain, "DOC-SRS-0001")
    assert NO_ROWS not in brd


def test_a_missing_builtin_template_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(TemplateNotFoundError):
        resolve_markdown_template(tmp_path, "acme", DocType.BRD)
    with pytest.raises(InvalidTemplateError):
        resolve_markdown_template(tmp_path, "../x", DocType.BRD)
