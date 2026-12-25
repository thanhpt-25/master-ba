"""Scripted answers for the implementation team on the login demo chain (spec 44)."""

from collections.abc import Iterable

from masterba.impl.agents import (
    ArchitectDraft,
    CodeChanges,
    CodeIssue,
    CodeReview,
    DraftContext,
    DraftElement,
    DraftSlice,
    FileChanges,
    FilePicks,
    FileWrite,
    LeftOut,
)
from masterba.impl.readiness import ReadinessReview
from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.llm import FakeLLM
from masterba.models import DomainKind
from masterba.models.enums import TestResult

DETAIL = "DOC-DETAIL_DESIGN-0001"
BASIC = "DOC-BASIC_DESIGN-0001"
ENV = {
    "MASTERBA_MODEL": "std",
    "MASTERBA_STRONG_MODEL": "strong",
    "MASTERBA_LIGHT_MODEL": "light",
    # the test writer is a standard-tier role (spec 44 section 10.4); the scripts keep a
    # separate model for it so the coder's and the test writer's answers stay apart
    "MASTERBA_IMPL_TEST_WRITER_MODEL": "light",
    "MASTERBA_IMPL_E2E_WRITER_MODEL": "light",
    # the readiness review (spec 47 section 4) finds nothing unless a test scripts it
    "MASTERBA_IMPL_DESIGN_READER_MODEL": "reader",
    # the file scout (spec 47 section 6.5) names nothing unless a test scripts it
    "MASTERBA_IMPL_FILE_SCOUT_MODEL": "scout",
}
# The UT and IT cases of each demo slice.
SLICE_TESTS = {
    1: ["TC-UT-0001", "TC-UT-0002", "TC-UT-0004", "TC-IT-0001", "TC-IT-0002", "TC-IT-0004"],
    2: ["TC-UT-0003", "TC-IT-0003"],
    3: ["TC-UT-0005", "TC-IT-0005"],
}


def d(n: int) -> str:
    return f"{DETAIL}#item.{n}"


def element(key: str, kind: DomainKind, *refs: str, aggregate: str | None = None) -> DraftElement:
    return DraftElement(
        key=key, kind=kind, name=key.title(), design_refs=list(refs), aggregate=aggregate
    )


def demo_architecture() -> ArchitectDraft:
    return ArchitectDraft(
        contexts=[
            DraftContext(
                name="access",
                elements=[
                    element("account", DomainKind.AGGREGATE, d(1), d(2)),
                    element("accounts", DomainKind.REPOSITORY, d(1), aggregate="account"),
                    element("sign_in", DomainKind.SERVICE, d(2)),
                    element("password_reset", DomainKind.SERVICE, d(3)),
                ],
            ),
            DraftContext(
                name="order_history",
                elements=[
                    element("order", DomainKind.AGGREGATE, d(5)),
                    element("orders", DomainKind.REPOSITORY, d(5), aggregate="order"),
                    element("list_orders", DomainKind.SERVICE, d(5)),
                ],
            ),
        ],
        slices=[
            DraftSlice(
                title="Sign in",
                elements=["account", "accounts", "sign_in"],
                design_refs=[d(1), d(2)],
                test_ids=SLICE_TESTS[1],
            ),
            DraftSlice(
                title="Password reset",
                elements=["password_reset"],
                design_refs=[d(3)],
                test_ids=SLICE_TESTS[2],
                depends_on=[1],
            ),
            DraftSlice(
                title="Order history",
                elements=["order", "orders", "list_orders"],
                design_refs=[d(5)],
                test_ids=SLICE_TESTS[3],
            ),
        ],
        left_out=[
            LeftOut(ref=d(4), reason="An availability policy; no code of its own."),
            LeftOut(ref=f"{BASIC}#item.1", reason="The login screen the scaffold already has."),
        ],
    )


def slice_tests(n: int, context: str = "access") -> FileChanges:
    ids = SLICE_TESTS[n]
    unit = "\n".join(f"it('{tc} works', () => expect(1).toBe(2));" for tc in ids if "UT" in tc)
    it = "\n".join(f"it('{tc} works', () => expect(1).toBe(2));" for tc in ids if "IT" in tc)
    return FileChanges(
        files=[
            FileWrite(path=f"backend/test/unit/{context}/slice{n}.spec.ts", content=unit),
            FileWrite(path=f"backend/test/it/slice{n}.it-spec.ts", content=it),
        ]
    )


# A design item each slice of `demo_architecture` owns.
SLICE_ITEM = {1: 1, 2: 3, 3: 5}


def code_for(n: int, context: str = "access") -> CodeChanges:
    return CodeChanges(
        files=[
            FileWrite(
                path=f"backend/src/{context}/application/slice{n}.service.ts",
                content=f"// @trace {d(SLICE_ITEM[n])}\nexport class Slice{n} {{}}\n",
            )
        ]
    )


def run(
    step: SandboxStep,
    passed: Iterable[str] = (),
    failed: Iterable[str] = (),
    exit_code: int | None = None,
    skipped: Iterable[str] = (),
) -> SandboxResult:
    cases = (
        [
            CaseOutcome(
                name=f"{tc} works", classname="unit", result=TestResult.PASSED, tc_ids=(tc,)
            )
            for tc in passed
        ]
        + [
            CaseOutcome(
                name=f"{tc} works",
                classname="unit",
                result=TestResult.FAILED,
                message="expected 2",
                tc_ids=(tc,),
            )
            for tc in failed
        ]
        + [
            CaseOutcome(
                name=f"{tc} works", classname="unit", result=TestResult.SKIPPED, tc_ids=(tc,)
            )
            for tc in skipped
        ]
    )
    code = exit_code if exit_code is not None else (1 if list(failed) else 0)
    return SandboxResult(step=step, exit_code=code, cases=tuple(cases))


def ut(*slices: int) -> list[str]:
    return [tc for n in slices for tc in SLICE_TESTS[n] if "UT" in tc]


def green(*slices: int) -> list[SandboxResult]:
    """Typecheck, lint, unit tests passing with the UT cases of these slices, and coverage."""
    return [
        run(SandboxStep.TYPECHECK),
        run(SandboxStep.LINT),
        run(SandboxStep.TEST_UNIT, passed=ut(*slices)),
        run(SandboxStep.COVERAGE),
    ]


OK = CodeReview(issues=[])


def blocker(
    path: str | None, check: str = "DDD-03", message: str = "reaches the ORM"
) -> CodeReview:
    """A review with one blocking issue that names the change to make."""
    return CodeReview(
        issues=[
            CodeIssue(
                checklist_id=check,
                severity="blocking",
                path=path,
                message=message,
                action_required="go through the repository interface",
            )
        ]
    )


IT_IDS = [f"TC-IT-000{n}" for n in range(1, 6)]
ST_IDS = [f"TC-ST-000{n}" for n in range(1, 5)]


def e2e_tests(ids: Iterable[str] = ST_IDS) -> FileChanges:
    """The end-to-end writer's answer: one Playwright test per ST case."""
    body = "\n".join(f"test('{tc} works', async () => {{}});" for tc in ids)
    return FileChanges(files=[FileWrite(path="e2e/tests/system.e2e.ts", content=body)])


def system_green() -> list[SandboxResult]:
    """IT and ST runs where every case of the demo chain passes."""
    return [run(SandboxStep.TEST_IT, passed=IT_IDS), run(SandboxStep.TEST_ST, passed=ST_IDS)]


class Scout(FakeLLM):
    """The file scout: scripted picks, then "nothing is missing" for every other call."""

    def __init__(self, *picks: FilePicks | Exception) -> None:
        super().__init__([*picks, *(FilePicks() for _ in range(60))])


class Reader(FakeLLM):
    """The design reader: scripted reviews, then "no gap" for every other call."""

    def __init__(self, *reviews: ReadinessReview | Exception) -> None:
        super().__init__(
            [
                *reviews,
                *(
                    ReadinessReview(
                        gaps=[],
                    )
                    for _ in range(20)
                ),
            ]
        )
