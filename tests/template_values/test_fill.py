"""Spec 59 section 4: the template-filler fills a document's template fields, or asks."""

import json
from pathlib import Path

import pytest

from fieldhelpers import FIELDS
from masterba.cli import main
from masterba.llm import FakeLLM, LLMError, LLMOutputError
from masterba.models.enums import DocType, QuestionStatus
from masterba.template_values import TemplateValue, TemplateValues, fill_document
from masterba.template_values.check import check_values, missing_values
from masterba.template_values.filler import TemplateQuestion, validate_values
from masterba.trace_store import ProjectStore, get_document, latest_documents, list_questions

BD = DocType.BASIC_DESIGN


def _design(store: ProjectStore) -> tuple[str, list[str]]:
    doc, content = next((d, c) for d, c in latest_documents(store) if d.type is BD)
    return doc.id, [i.item_id for i in content.items if i.status.value == "active"]


def _answer(items: list[str], ask_first: bool = False) -> TemplateValues:
    values = []
    questions = []
    for n, item in enumerate(items):
        if ask_first and n == 0:
            questions.append(TemplateQuestion(item=item, key="owner_team", text="担当は誰ですか"))
        else:
            values.append(TemplateValue(item=item, key="owner_team", value="会計チーム"))
        values.append(TemplateValue(item=item, key="priority", value="高"))
    return TemplateValues(values=values, questions=questions, notes=["from the intake"])


@pytest.mark.parametrize(
    ("index", "value", "problem"),
    [
        (0, "", "empty"),
        (1, "最高", "one of"),
        (2, "2027/01/02", "YYYY-MM-DD"),
        (2, "2027-02-30", "YYYY-MM-DD"),
        (0, "a\n" * 30, "lines"),
        (0, "x" * 2001, "longer"),
    ],
)
def test_a_value_is_checked_against_its_field(index: int, value: str, problem: str) -> None:
    reason = check_values(FIELDS[index], value)
    assert reason is not None and problem in reason


def test_good_values_pass() -> None:
    from masterba.models import TemplateField

    number = TemplateField(key="cost", label="工数", value_type="number")
    assert check_values(number, "1,200.5") is None
    assert check_values(number, "約3") is not None
    assert check_values(FIELDS[2], "2027-01-02") is None
    assert check_values(FIELDS[1], "中") is None


def test_the_fill_writes_a_version_and_asks_what_it_could_not_find(
    with_fields: Path, chain: ProjectStore
) -> None:
    doc_id, items = _design(chain)
    before = get_document(chain, doc_id)[0].version
    llm = FakeLLM([_answer(items, ask_first=True)])
    result = fill_document(chain, with_fields / "templates", doc_id, llm)
    assert result.written and result.version == before + 1
    assert result.message is None and result.notes == ("from the intake",)
    _, content = get_document(chain, doc_id)
    assert content.items[0].template_fields == {"priority": "高"}
    assert content.items[1].template_fields == {"owner_team": "会計チーム", "priority": "高"}
    assert [(g.item, g.key) for g in result.missing] == [(items[0], "owner_team")]
    (question,) = [q for q in list_questions(chain) if q.id in result.questions]
    assert question.status is QuestionStatus.OPEN and question.refs == [items[0]]
    assert question.text == "担当チーム: 担当は誰ですか"
    request = llm.calls[0].user
    assert "<template_fields>" in request and '"owner_team"' in request
    assert items[0] in request
    summary = json.loads(
        (chain.path / "runs" / str(result.run_id) / "team-summary.json").read_text("utf-8")
    )
    assert summary["status"] == "waiting_for_input"


def test_a_refused_answer_goes_back_once_then_nothing_is_written(
    with_fields: Path, chain: ProjectStore
) -> None:
    doc_id, items = _design(chain)
    before = get_document(chain, doc_id)[0].version
    wrong = TemplateValues(values=[TemplateValue(item=items[0], key="ghost", value="x")])
    llm = FakeLLM([wrong, LLMOutputError("unreadable")])
    result = fill_document(chain, with_fields / "templates", doc_id, llm)
    assert not result.written and result.version == before
    assert result.message is not None and "refused twice" in result.message
    assert "ghost is not a template field" in llm.calls[1].user or len(llm.calls) == 2
    assert get_document(chain, doc_id)[0].version == before


def test_a_second_answer_can_be_accepted(with_fields: Path, chain: ProjectStore) -> None:
    doc_id, items = _design(chain)
    missing = TemplateValues(values=[TemplateValue(item=items[0], key="priority", value="高")])
    llm = FakeLLM([missing, _answer(items)])
    result = fill_document(chain, with_fields / "templates", doc_id, llm)
    assert result.written and not result.missing and not result.questions
    assert "owner_team is required" in llm.calls[1].user


def test_a_model_error_writes_nothing(with_fields: Path, chain: ProjectStore) -> None:
    doc_id, _ = _design(chain)
    result = fill_document(chain, with_fields / "templates", doc_id, FakeLLM([LLMError("down")]))
    assert not result.written and result.message is not None and "down" in result.message


def test_the_same_values_write_no_new_version(with_fields: Path, chain: ProjectStore) -> None:
    doc_id, items = _design(chain)
    fill_document(chain, with_fields / "templates", doc_id, FakeLLM([_answer(items)]))
    version = get_document(chain, doc_id)[0].version
    again = fill_document(chain, with_fields / "templates", doc_id, FakeLLM([_answer(items)]))
    assert not again.written and again.version == version
    _, content = get_document(chain, doc_id)
    assert missing_values(content, FIELDS) == []


def test_the_gate_refuses_places_that_do_not_exist_or_repeat(
    with_fields: Path, chain: ProjectStore
) -> None:
    _, content = get_document(chain, _design(chain)[0])
    items = list(content.items)
    first = items[0].item_id
    answer = TemplateValues(
        values=[
            TemplateValue(item="DOC-BASIC_DESIGN-0009#item.1", key="owner_team", value="x"),
            TemplateValue(item=first, key="owner_team", value="x"),
        ],
        questions=[TemplateQuestion(item=first, key="owner_team", text="again")],
    )
    problems = validate_values(answer, FIELDS, items)
    assert any("not an active item" in p for p in problems)
    assert any("more than once" in p for p in problems)


def test_a_set_without_fields_is_refused(chain: ProjectStore, work: Path) -> None:
    doc_id, _ = _design(chain)
    with pytest.raises(ValueError, match="no template fields"):
        fill_document(chain, work / "templates", doc_id, FakeLLM([]))


def _cli(root: Path, llm: FakeLLM, *args: str) -> int:
    return main(["--root", str(root), *args], llm_factory=lambda model: llm)


def test_the_command_line_fills_and_checks(
    with_fields: Path, chain: ProjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    doc_id, items = _design(chain)
    base = ("template", "fill", "--project", "PRJ-001", "--doc", doc_id)
    assert _cli(with_fields, FakeLLM([]), *base, "--check") == 0
    checked = json.loads(capsys.readouterr().out)
    assert checked["fields"] == ["owner_team", "priority", "release_on"]
    assert len(checked["missing"]) == 2 * len(items) and checked["unknown"] == []
    assert _cli(with_fields, FakeLLM([_answer(items)]), *base, "--model", "m") == 0
    filled = json.loads(capsys.readouterr().out)
    assert filled["written"] and filled["missing"] == []
    assert _cli(with_fields, FakeLLM([LLMError("down")]), *base) == 3


def test_the_command_line_edits_a_sets_fields(
    with_fields: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = ("--company", "acme", "--type", "BASIC_DESIGN")
    assert _cli(with_fields, FakeLLM([]), "template", "fields", "list", *target) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [f["key"] for f in listed["fields"]] == ["owner_team", "priority", "release_on"]
    add = ("template", "fields", "add", *target, "--key", "rank", "--label", "ランク")
    assert _cli(with_fields, FakeLLM([]), *add, "--value-type", "choice", "--choices", "A,B") == 0
    capsys.readouterr()
    bind = ("template", "fields", "bind", *target, "--sheet", "t1", "--col", "G", "--key", "rank")
    assert _cli(with_fields, FakeLLM([]), *bind) == 0
    capsys.readouterr()
    remove = ("template", "fields", "remove", *target, "--key", "rank")
    assert _cli(with_fields, FakeLLM([]), *remove) == 1
    assert _cli(with_fields, FakeLLM([]), "template", "fields", "adopt", "--company", "acme",
                str(tmp_path / "none.json")) == 1  # fmt: skip
