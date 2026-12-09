"""Gate 1 of the UT quality gates: acceptance targets kept by UT cases (spec 44)."""

from factories import doc_id, make_document, make_test_item, make_test_spec
from masterba.models.enums import DocType, ItemStatus, Level
from masterba.models.payloads import TestCaseItem
from masterba.quality.report import project_quality, to_markdown
from masterba.quality.ut_gate import (
    acceptance_targets,
    content_words,
    lint_acceptance_targets,
)
from masterba.trace_store import ProjectStore, add_document, add_intake

UT = doc_id(DocType.TEST_UT)
PATHS = """Feature: Indexer paths
  Scenario Outline: LookupAssetBalances path
    When we make a Lookup Asset Balances call against asset index <index>
    Then expect the path used to be "<path>"
    Examples:
      | path              | index |
      | /v2/assets/100    | 100   |
"""


def case(n: int, expected: str, level: Level = Level.UT) -> TestCaseItem:
    return make_test_item(UT, n, f"TC-{level.value}-{n:04d}", level).model_copy(
        update={"expected": expected, "steps": ["Call the client"]}
    )


def test_content_words_drop_stop_words_short_words_and_suffixes() -> None:
    assert content_words("Then expect the paths used to be shown") == {"path", "shown"}


def test_targets_come_from_then_steps_without_quoted_values_or_placeholders() -> None:
    assert acceptance_targets(PATHS) == [frozenset({"path"})]
    assert acceptance_targets("Given a document\nWhen it opens\n") == []


def test_a_case_naming_another_observable_is_reported() -> None:
    targets = acceptance_targets(PATHS)
    off = case(1, "The returned balances correspond to asset 100.")
    kept = case(2, "The request path is /v2/assets/100.")
    [finding] = lint_acceptance_targets(make_test_spec(off, kept), targets)
    assert (finding.rule, finding.ref) == ("UTQ-01", "TC-UT-0001")
    assert "(path)" in finding.message


def test_only_active_ut_cases_are_checked_and_no_targets_means_no_finding() -> None:
    targets = acceptance_targets(PATHS)
    removed = case(1, "Balances are returned.").model_copy(update={"status": ItemStatus.REMOVED})
    it_case = case(2, "Balances are returned.", Level.IT)
    spec = make_test_spec(removed, it_case)
    assert lint_acceptance_targets(spec, targets) == []
    assert lint_acceptance_targets(make_test_spec(case(3, "x y z")), []) == []


def test_the_quality_report_runs_gate_1_on_a_ut_specification(store: ProjectStore) -> None:
    add_intake(store, "paths.md", PATHS)
    spec = make_test_spec(case(1, "The returned balances correspond to asset 100."))
    add_document(store, make_document(DocType.TEST_UT), spec)
    [report] = project_quality(store)
    assert [f.rule for f in report.findings] == ["UTQ-01"]
    assert "UTQ-01 (a UT case that names nothing" in to_markdown("PRJ-001", [report])
