from implhelpers import BASIC, d, demo_architecture, element
from masterba.impl.agents import ArchitectDraft, DraftContext, DraftSlice, LeftOut
from masterba.impl.architecture import (
    Architecture,
    assign_architecture,
    check_architecture,
    domain_model_markdown,
)
from masterba.models import BasicDesignItem, DetailDesignItem, DomainKind, TestCaseItem
from masterba.models.enums import BasicDesignKind, DetailDesignKind, Level

KINDS = [
    DetailDesignKind.MODULE,
    DetailDesignKind.PROCESSING_STEP,
    DetailDesignKind.MODULE,
    DetailDesignKind.MODULE,
    DetailDesignKind.API,
]
DETAIL = [
    DetailDesignItem(item_id=d(n), kind=k, name=f"Item {n}", spec="spec")
    for n, k in enumerate(KINDS, start=1)
]


def case(tc: str) -> TestCaseItem:
    level = Level(tc.split("-")[1])
    doc = {"UT": "DOC-TEST_UT-0001", "IT": "DOC-TEST_IT-0001", "ST": "DOC-TEST_ST-0001"}[
        level.value
    ]
    n = int(tc[-4:])
    return TestCaseItem(
        item_id=f"{doc}#item.{n}",
        test_id=tc,
        level=level,
        precondition="-",
        input="-",
        steps=["run"],
        expected="ok",
    )


CASES = [case(f"TC-{lvl}-000{n}") for lvl in ("UT", "IT") for n in range(1, 6)] + [
    case("TC-ST-0001")
]
KNOWN = {d(n) for n in range(1, 6)}


def assigned(draft: ArchitectDraft) -> Architecture:
    architecture, errors = assign_architecture(draft)
    assert errors == [] and architecture is not None
    return architecture


SCREEN = BasicDesignItem(
    item_id=f"{BASIC}#item.1",
    kind=BasicDesignKind.SCREEN,
    name="Login screen",
    description="Email and password form.",
)


def gate(draft: ArchitectDraft, *, frontend: bool = True) -> list[str]:
    return check_architecture(
        assigned(draft),
        detail_items=DETAIL,
        test_cases=CASES,
        known_refs=KNOWN | {SCREEN.item_id},
        reserved_contexts=["identity"],
        basic_items=[SCREEN],
        frontend=frontend,
    )


def test_code_assigns_every_id() -> None:
    architecture = assigned(demo_architecture())
    model, plan = architecture.model, architecture.plan
    assert [c.id for c in model.contexts] == ["BC-01", "BC-02"]
    assert [e.ref for e in model.contexts[0].elements] == [
        "BC-01#aggregate.1",
        "BC-01#repository.1",
        "BC-01#service.1",
        "BC-01#service.2",
    ]
    assert model.contexts[0].elements[1].aggregate == "BC-01#aggregate.1"
    assert [s.id for s in plan.slices] == ["SL-01", "SL-02", "SL-03"]
    assert plan.slices[1].depends_on == ["SL-01"]
    assert plan.slices[2].domain_refs == [
        "BC-02#aggregate.1",
        "BC-02#repository.1",
        "BC-02#service.1",
    ]
    assert gate(demo_architecture()) == []


def test_keys_and_positions_are_checked_before_ids() -> None:
    draft = demo_architecture()
    broken = draft.model_copy(
        update={
            "contexts": [
                *draft.contexts,
                DraftContext(
                    name="access",
                    elements=[
                        element("account", DomainKind.ENTITY, d(1)),
                        element("bad_repo", DomainKind.REPOSITORY, d(1), aggregate="account"),
                        element("lost", DomainKind.REPOSITORY, d(1), aggregate="nope"),
                        element("far", DomainKind.REPOSITORY, d(5), aggregate="order"),
                        element("child", DomainKind.ENTITY, d(5), aggregate="ghost"),
                    ],
                ),
            ],
            "slices": [
                *draft.slices,
                DraftSlice(title="x", elements=["missing"], design_refs=[d(1)], depends_on=[4, 9]),
            ],
        }
    )
    architecture, errors = assign_architecture(broken)
    assert architecture is None
    text = "\n".join(errors)
    for expected in (
        "context 'access' appears 2 times",
        "element key 'account' is used twice",
        "'lost' names no known aggregate key",
        "not an aggregate root",
        "is not in its aggregate's context",
        "unknown aggregate key",
        "unknown element keys ['missing']",
        "depends on positions [4, 9]",
    ):
        assert expected in text


def test_gate_finds_coverage_and_model_problems() -> None:
    draft = demo_architecture()
    contexts = list(draft.contexts)
    contexts[1] = DraftContext(
        name="identity",
        elements=[element("order", DomainKind.AGGREGATE, d(5), "DOC-DETAIL_DESIGN-0001#item.99")],
    )
    slices = list(draft.slices)
    slices[0] = slices[0].model_copy(
        update={
            "test_ids": ["TC-UT-0001", "TC-ST-0001", "TC-UT-0099"],
            "design_refs": [d(1), d(5)],
        }
    )
    slices[2] = slices[2].model_copy(
        update={
            "elements": ["order"],
            "design_refs": [d(5), d(3)],
            "test_ids": ["TC-UT-0001", "TC-UT-0005"],
        }
    )
    errors = gate(
        draft.model_copy(
            update={
                "contexts": contexts,
                "slices": slices,
                "left_out": [LeftOut(ref=d(3), reason="x"), LeftOut(ref=d(9), reason="y")],
            }
        )
    )
    text = "\n".join(errors)
    for expected in (
        "context 'identity' already exists",
        "cites DOC-DETAIL_DESIGN-0001#item.99",
        "BC-02#aggregate.1 (Order) has no repository",
        f"{d(2)} (Item 2) is in no slice",
        f"{d(5)} (Item 5) is in 2 slices",
        f"{d(3)} (Item 3) is both in",
        f"{d(4)} (Item 4) is in no slice and not left out",
        "left_out names " + d(9),
        "TC-ST-0001, a ST case",
        "TC-UT-0099, which is not an active test case",
        "TC-UT-0002 is in no slice",
        "TC-UT-0001 is in 2 slices",
    ):
        assert expected in text, expected


def test_domain_model_markdown_draws_every_context() -> None:
    architecture = assigned(demo_architecture())
    text = domain_model_markdown(architecture.model, architecture.plan)
    assert text.count("```mermaid") == 2
    assert "BC_01_repository_1 --> BC_01_aggregate_1" in text
    assert "| SL-02 | Password reset |" in text


def test_a_basic_design_screen_is_in_one_slice_or_left_out() -> None:
    draft = demo_architecture()
    kept = [x for x in draft.left_out if x.ref != SCREEN.item_id]
    assert gate(draft) == []
    missing = gate(draft.model_copy(update={"left_out": kept}))
    assert missing == [f"{SCREEN.item_id} (Login screen) is in no slice and not left out"]
    slices = [
        s.model_copy(update={"design_refs": [*s.design_refs, SCREEN.item_id]})
        for s in draft.slices[:2]
    ]
    twice = gate(draft.model_copy(update={"slices": [*slices, draft.slices[2]], "left_out": kept}))
    assert any("is in 2 slices" in e for e in twice)
    both = draft.slices[0].model_copy(
        update={"design_refs": [*draft.slices[0].design_refs, SCREEN.item_id]}
    )
    assert any(
        "both in" in e for e in gate(draft.model_copy(update={"slices": [both, *draft.slices[1:]]}))
    )


def test_without_a_frontend_a_screen_needs_no_slice() -> None:
    draft = demo_architecture()
    kept = [x for x in draft.left_out if x.ref != SCREEN.item_id]
    assert gate(draft.model_copy(update={"left_out": kept}), frontend=False) == []
