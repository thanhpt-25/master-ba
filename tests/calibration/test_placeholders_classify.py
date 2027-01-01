import pytest

from masterba.calibration.placeholders import (
    PlaceholderCandidate,
    PlaceholderClass,
    PlaceholderKind,
    Signal,
    classify_by_code,
    validate_classification,
)
from masterba.models.enums import DocType

K = PlaceholderKind


def candidate(n: int, label: str, *signals: Signal, sample: str = "") -> PlaceholderCandidate:
    return PlaceholderCandidate(
        id=f"C-{n:03d}",
        location=f"p{n}",
        label=label,
        sample=sample,
        signals=list(signals) or [Signal.EMPTY_VALUE_CELL],
    )


CANDIDATES = [
    candidate(1, "要件名"),
    candidate(2, "作成日"),
    candidate(3, "検印"),
    candidate(4, "背景・目的", Signal.INSTRUCTION_PARAGRAPH),
    candidate(5, "運用体制"),
]


def test_code_classes_by_label() -> None:
    classes = classify_by_code(CANDIDATES, DocType.BRD)

    assert [(c.kind, c.field or c.source or c.proposed_key) for c in classes] == [
        (K.EXISTING_FIELD, "title"),
        (K.DOCUMENT_INFO, "$document.created_on"),
        (K.MANUAL, None),
        (K.EXISTING_FIELD, "section:background"),
        (K.NEW_CONTENT, "new_1"),
    ]
    assert validate_classification(classes, CANDIDATES, DocType.BRD) == []


def test_a_heading_of_a_section_the_type_lacks_is_new_content() -> None:
    classes = classify_by_code([CANDIDATES[3]], DocType.TEST_UT)

    assert classes[0].kind is K.NEW_CONTENT


def test_a_heading_label_matches_a_section_outside_instructions_too() -> None:
    classes = classify_by_code([candidate(1, "2. 制約事項")], DocType.SRS)

    assert classes[0].field == "section:constraints"


def test_a_tag_keeps_its_name_once_and_never_takes_an_item_field_name() -> None:
    tagged = [
        candidate(1, "new_1", Signal.EXPLICIT_TAG),
        candidate(2, "note", Signal.EXPLICIT_TAG),
        candidate(3, "note", Signal.EXPLICIT_TAG),
        candidate(4, "自由記述"),
    ]

    classes = classify_by_code(tagged, DocType.BRD)

    assert [c.proposed_key for c in classes] == ["new_1", "note", "new_2", "new_3"]
    assert validate_classification(classes, tagged, DocType.BRD) == []


def good() -> list[PlaceholderClass]:
    return classify_by_code(CANDIDATES, DocType.BRD)


def replace(index: int, **update: object) -> list[PlaceholderClass]:
    classes = good()
    classes[index] = classes[index].model_copy(update=update)
    return classes


@pytest.mark.parametrize(
    ("classes", "problem"),
    [
        (good()[:-1], "C-005: not classified"),
        ([*good(), good()[0]], "C-001: classified 2 times"),
        (
            [*good(), PlaceholderClass(candidate="C-099", kind=K.MANUAL, reason="x")],
            "C-099: no such candidate",
        ),
        (replace(0, field="invented"), "invented is not a BRD item field"),
        (replace(0, field=None), "existing_field needs a field"),
        (replace(0, field="section:it_viewpoints"), "BRD has no section section:it_viewpoints"),
        (replace(1, source="$nowhere"), "$nowhere is not a header source"),
        (replace(4, proposed_key="Bad Key"), "needs a proposed_key"),
        (replace(4, proposed_key="title"), "title is already an item field"),
        (replace(4, value_type=None), "needs value_type and required"),
        (replace(0, proposed_key="x"), "existing_field takes no proposed_key"),
        (replace(2, field="title"), "manual takes no field"),
        (replace(2, reason=" "), "C-003: reason is empty"),
    ],
)
def test_the_gate_refuses(classes: list[PlaceholderClass], problem: str) -> None:
    problems = validate_classification(classes, CANDIDATES, DocType.BRD)

    assert any(problem in p for p in problems), problems


def test_the_gate_refuses_a_key_used_twice() -> None:
    two = [candidate(1, "a"), candidate(2, "b")]
    classes = [
        PlaceholderClass(
            candidate=c.id,
            kind=K.NEW_CONTENT,
            proposed_key="same",
            value_type="text",
            required=False,
            reason="r",
        )
        for c in two
    ]

    assert "proposed_key same is used 2 times" in validate_classification(classes, two, DocType.BRD)
