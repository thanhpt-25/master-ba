"""Diagram gate of the design drafts (spec 31 section 6.2)."""

from factories import login_design_draft
from masterba.agents.diagrams import (
    MAX_DIAGRAMS,
    DraftDiagram,
    diagrams_view,
    item_kinds,
    to_diagrams,
    validate_diagrams,
)
from masterba.models.enums import DiagramKind, DocLanguage, DocType

DOC = "DOC-BASIC_DESIGN-0001"
SCREEN, AUTH = f"{DOC}#item.1", f"{DOC}#item.2"
KINDS = item_kinds(login_design_draft(), DOC)


def diagram(
    kind: DiagramKind = DiagramKind.SEQUENCE,
    source: str = "sequenceDiagram\n  User->>Login screen: submit",
    refs: tuple[str, ...] = (SCREEN, AUTH),
    title: str = "Sign in",
) -> DraftDiagram:
    return DraftDiagram(kind=kind, title=title, source=source, refs=list(refs))


def check(*diagrams: DraftDiagram, doc_type: DocType = DocType.BASIC_DESIGN) -> list[str]:
    return validate_diagrams(
        diagrams, doc_type, KINDS, language=DocLanguage.EN, screen_kind="screen"
    )


def test_item_kinds_number_the_draft_items_from_one() -> None:
    assert KINDS[SCREEN] == "screen" and KINDS[AUTH] == "function" and len(KINDS) == 5


def test_valid_diagrams_pass() -> None:
    flow = diagram(
        DiagramKind.SCREEN_FLOW, "%% comment\nstateDiagram-v2\n  [*] --> Login", (SCREEN,), "F"
    )
    wire = diagram(DiagramKind.WIREFRAME, "[ Email ]\n[ Password ]\n( Sign in )", (SCREEN,), "W")
    er = diagram(DiagramKind.ER, "erDiagram\n  A ||--o{ B : has", (AUTH,), "Data")
    assert check(diagram(), flow, wire, er) == []


def test_each_gate_rule_names_the_diagram() -> None:
    errors = check(
        diagram(DiagramKind.FLOW, "flowchart TD\n  a --> b", title="A"),
        diagram(source="graph TD\n  a --> b", title="B"),
        diagram(refs=(f"{DOC}#item.9",), title="C"),
        diagram(DiagramKind.SCREEN_FLOW, "flowchart LR\n  a --> b", (AUTH,), "D"),
        diagram(source="sequenceDiagram\n  click A href 'x'", title="E"),
        diagram(source="%%{init: {}}%%\nsequenceDiagram", title="F"),
        diagram(source="sequenceDiagram\n```", title="G"),
        diagram(DiagramKind.WIREFRAME, "<script>x</script>", (SCREEN,), "H"),
        diagram(title="a"),
        diagram(title="A "),
        diagram(source="sequenceDiagram\n" + "x" * 6_000, title="I"),
    )
    assert errors == [
        "diagram 1 (flow): not a diagram of this document "
        "(allowed: screen_flow, sequence, er, system, wireframe)",
        "diagram 2 (sequence): source must start with sequenceDiagram",
        f"diagram 3 (sequence): {DOC}#item.9 is not an item of the draft",
        "diagram 4 (screen_flow): refs name no screen item",
        "diagram 5 (sequence): source must not contain a `click` line",
        "diagram 6 (sequence): source must not contain '%%{'",
        "diagram 7 (sequence): source must not contain '```'",
        "diagram 8 (wireframe): source must not contain '<script'",
        "diagram 9 (sequence): title duplicates diagram 1",
        "diagram 10 (sequence): title duplicates diagram 1",
        "diagram 11 (sequence): source is longer than 6000 characters",
    ]


def test_the_count_and_the_language_are_checked() -> None:
    many = [diagram(title=f"D{i}") for i in range(MAX_DIAGRAMS + 1)]
    assert check(*many)[0] == f"diagrams: more than {MAX_DIAGRAMS}"
    japanese = validate_diagrams(
        [diagram(title="Sign in flow")],
        DocType.BASIC_DESIGN,
        KINDS,
        language=DocLanguage.JA,
    )
    assert japanese and japanese[0].startswith("diagram 1 (sequence): title ")


def test_detail_design_allows_flow_but_not_wireframes() -> None:
    errors = check(
        diagram(DiagramKind.FLOW, "flowchart TD\n  a --> b", title="A"),
        diagram(DiagramKind.WIREFRAME, "[ x ]", (SCREEN,), "B"),
        doc_type=DocType.DETAIL_DESIGN,
    )
    assert errors == [
        "diagram 2 (wireframe): not a diagram of this document (allowed: sequence, flow, er)"
    ]


def test_stored_diagrams_and_the_view_keep_the_source() -> None:
    (stored,) = to_diagrams([diagram()])
    assert stored.source == diagram().source and stored.refs == [SCREEN, AUTH]
    view = diagrams_view([stored])
    assert view.splitlines() == [
        "Diagrams:",
        f"- [sequence] Sign in (draws {SCREEN}, {AUTH}):",
        "    sequenceDiagram",
        "      User->>Login screen: submit",
    ]
    assert diagrams_view([]) == ""
