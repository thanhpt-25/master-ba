"""Gate 1 of the UT quality gates: acceptance targets kept by UT cases (spec 47)."""

from pathlib import Path

import pytest

from factories import (
    doc_id,
    make_config,
    make_document,
    make_requirement,
    make_test_item,
    make_test_spec,
)
from masterba.models import TraceLink
from masterba.models.enums import DocLanguage, DocType, ItemStatus, Level, LinkType
from masterba.models.payloads import TestCaseItem
from masterba.quality.report import project_quality, to_markdown
from masterba.quality.ut_gate import (
    acceptance_targets,
    content_words,
    lint_acceptance_targets,
    traced_targets,
)
from masterba.trace_store import (
    ProjectStore,
    add_document,
    add_intake,
    add_requirement,
    add_trace_link,
    create_project,
)

UT = doc_id(DocType.TEST_UT)
PATHS = """Feature: Indexer paths
  Scenario Outline: LookupAssetBalances path
    When we make a Lookup Asset Balances call against asset index <index>
    Then expect the path used to be "<path>"
    Examples:
      | path              | index |
      | /v2/assets/100    | 100   |

  Scenario: Lookup response
    When we parse the response
    Then the balances are listed
"""
WHEN_PATH, WHEN_RESPONSE = "#L3-L3", "#L10-L10"
OFF = "The returned balances correspond to asset 100."


def case(n: int, expected: str, level: Level = Level.UT) -> TestCaseItem:
    return make_test_item(UT, n, f"TC-{level.value}-{n:04d}", level).model_copy(
        update={"expected": expected, "steps": ["Call the client"]}
    )


def add_specification(store: ProjectStore, cited: str, *cases: TestCaseItem) -> None:
    """A UT specification whose first case traces to one requirement citing `paths.md`."""
    add_intake(store, "paths.md", PATHS)
    source = {"source_ref": f"intake/paths.md{cited}"}
    add_requirement(store, make_requirement().model_copy(update=source))
    add_document(store, make_document(DocType.TEST_UT), make_test_spec(*cases))
    add_trace_link(
        store,
        TraceLink(from_id="REQ-0001", to_id=cases[0].test_id, link_type=LinkType.VERIFIES),
    )


def rules(store: ProjectStore) -> list[str]:
    [report] = project_quality(store)
    return [f.rule for f in report.findings if f.rule == "UTQ-01"]


def test_content_words_drop_stop_words_short_words_and_suffixes() -> None:
    assert content_words("Then expect the paths used to be shown") == {"path", "shown"}


@pytest.mark.parametrize(
    "words",
    [
        "submit submits submitted submitting",
        "close closes closed closing",
        "entry entries",
        "cookie cookies",
        "key keys",
        "retry retries retried",
        "address addresses addressed",
        "status",
        "string strings",
    ],
)
def test_the_inflections_of_a_word_are_one_word(words: str) -> None:
    assert len(content_words(words)) == 1


def test_different_words_stay_different() -> None:
    assert len(content_words("status state string submit process path")) == 6


def test_targets_come_from_then_steps_without_quoted_values_or_placeholders() -> None:
    assert acceptance_targets(PATHS) == [{"path"}, {"balanc", "list"}]
    assert acceptance_targets("Given a document\nWhen it opens\n") == []


@pytest.mark.parametrize("mark", ["", "- ", "* ", "+ ", "  - ", "1. ", "2) "])
def test_a_then_step_may_be_a_list_item(mark: str) -> None:
    assert acceptance_targets(f"{mark}Then the path is shown") == [{"path", "shown"}]


def test_and_counts_only_after_then() -> None:
    intake = """Scenario: one
  Given a client
  And a token
  When it calls
  And it waits
  Then the path is kept
  And the header is sent
  But no cookie
Scenario: two
  And a stray line
"""
    assert acceptance_targets(intake) == [{"path", "kept"}, {"header", "sent"}, {"cooki"}]


def test_a_citation_is_widened_to_the_scenarios_it_touches() -> None:
    both = acceptance_targets(PATHS)
    assert acceptance_targets(PATHS, (3, 3)) == both[:1]
    assert acceptance_targets(PATHS, (10, 10)) == both[1:]
    assert acceptance_targets(PATHS, (3, 10)) == both
    assert acceptance_targets(PATHS, (1, 1)) == both  # the Feature line: no scenario
    assert acceptance_targets("Then the path is kept\n", (1, 1)) == [{"path", "kept"}]


def test_a_case_naming_another_observable_is_reported() -> None:
    off, kept = case(1, OFF), case(2, "The request path is /v2/assets/100.")
    path = [frozenset({"path"})]
    targets = {off.test_id: path, kept.test_id: path}
    [finding] = lint_acceptance_targets(make_test_spec(off, kept), targets)
    assert (finding.rule, finding.ref) == ("UTQ-01", "TC-UT-0001")
    assert "(path)" in finding.message


def test_only_active_ut_cases_are_checked_and_no_targets_means_no_finding() -> None:
    removed = case(1, OFF).model_copy(update={"status": ItemStatus.REMOVED})
    it_case = case(2, OFF, Level.IT)
    targets = {c.test_id: [frozenset({"path"})] for c in (removed, it_case)}
    assert lint_acceptance_targets(make_test_spec(removed, it_case), targets) == []
    assert lint_acceptance_targets(make_test_spec(case(3, "x y z")), {}) == []


def test_the_quality_report_runs_gate_1_on_a_ut_specification(store: ProjectStore) -> None:
    add_specification(store, WHEN_PATH, case(1, OFF))
    [report] = project_quality(store)
    assert [f.rule for f in report.findings] == ["UTQ-01"]
    assert "UTQ-01 (a UT case that names nothing" in to_markdown("PRJ-001", [report])


def test_a_case_is_compared_with_its_own_scenario_only(store: ProjectStore) -> None:
    add_specification(store, WHEN_RESPONSE, case(1, OFF))
    assert rules(store) == []


def test_an_unrelated_intake_does_not_hide_a_finding(store: ProjectStore) -> None:
    add_specification(store, WHEN_PATH, case(1, OFF))
    add_intake(store, "other.md", "Then the balances of the asset are returned\n")
    assert rules(store) == ["UTQ-01"]


def test_a_case_without_a_trace_to_an_intake_is_not_reported(store: ProjectStore) -> None:
    traced, untraced = case(1, OFF), case(2, OFF)
    add_specification(store, WHEN_PATH, traced, untraced)
    content = make_test_spec(traced, untraced)
    assert traced_targets(store, content) == {traced.test_id: [{"path"}]}


def test_a_japanese_document_is_skipped(projects_root: Path) -> None:
    store = create_project(projects_root, make_config(language=DocLanguage.JA))
    add_specification(store, WHEN_PATH, case(1, "リクエストのパスが /v2/assets/100 である。"))
    assert rules(store) == []


def test_submitted_matches_submit() -> None:
    targets = acceptance_targets("Then the form is submitted")
    spec = make_test_spec(case(1, "Submit succeeds."))
    assert lint_acceptance_targets(spec, {"TC-UT-0001": targets}) == []
