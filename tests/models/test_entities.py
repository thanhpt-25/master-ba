import datetime as dt
from typing import Any

import pytest
from pydantic import ValidationError

from factories import make_config, make_document, make_requirement
from masterba.models import DecisionRecord, Document, ProjectConfig, RequirementItem, TraceLink
from masterba.models.enums import (
    DocLanguage,
    DocStatus,
    DocType,
    DrStatus,
    DrTrigger,
    LinkType,
    PropagationMode,
)


def test_unknown_field_is_rejected() -> None:
    data = {**make_document(DocType.BRD).model_dump(), "extra": 1}
    with pytest.raises(ValidationError):
        Document.model_validate(data)


def test_models_are_frozen() -> None:
    req = make_requirement()
    with pytest.raises(ValidationError):
        req.text = "changed"


def test_document_type_must_match_id() -> None:
    with pytest.raises(ValidationError, match="does not match"):
        Document(
            id="DOC-SRS-0001",
            type=DocType.BRD,
            version=1,
            status=DocStatus.DRAFT,
            template_id="default/v1",
            content_ref="json/srs/DOC-SRS-0001.v1.json",
            project_id="PRJ-001",
        )


def test_document_content_ref_must_match_version() -> None:
    data = {**make_document(DocType.BRD, version=2).model_dump(), "content_ref": "x.v1.json"}
    with pytest.raises(ValidationError, match="content_ref"):
        Document.model_validate(data)


def test_requirement_cannot_be_its_own_parent() -> None:
    data = {**make_requirement().model_dump(), "parent_id": "REQ-0001"}
    with pytest.raises(ValidationError, match="parent_id"):
        RequirementItem.model_validate(data)


def test_trace_link_ends_must_differ() -> None:
    with pytest.raises(ValidationError):
        TraceLink(from_id="REQ-0001", to_id="REQ-0001", link_type=LinkType.REALIZES)


def test_trace_link_rejects_non_traceable_ids() -> None:
    with pytest.raises(ValidationError):
        TraceLink(from_id="DR-0001", to_id="REQ-0001", link_type=LinkType.REALIZES)


def _dr(**overrides: Any) -> DecisionRecord:
    base: dict[str, Any] = {
        "id": "DR-0007",
        "date": dt.date(2026, 10, 31),
        "trigger": DrTrigger.REQUIREMENT_CHANGE,
        "description": "Customer adds SSO.",
        "impacted_items": ["REQ-0001"],
        "affected_documents": ["DOC-SRS-0001"],
        "status": DrStatus.PROPOSED,
    }
    return DecisionRecord.model_validate({**base, **overrides})


def test_proposed_dr_needs_no_approver() -> None:
    assert _dr().approver is None


@pytest.mark.parametrize("status", [DrStatus.APPROVED, DrStatus.PROPAGATED, DrStatus.CLOSED])
def test_dr_past_proposed_requires_approver_and_decision(status: DrStatus) -> None:
    with pytest.raises(ValidationError, match="approver and decision"):
        _dr(status=status)
    ok = _dr(status=status, approver="pm@example.com", decision="Accepted")
    assert ok.status is status


def test_project_config_defaults() -> None:
    cfg = make_config()
    assert cfg.propagation_mode is PropagationMode.MANUAL_GATE
    assert cfg.team_max_rounds == 3
    assert cfg.team_token_budget is None


def test_new_project_config_defaults_to_the_token_cap() -> None:
    assert ProjectConfig(project_id="PRJ-001", company_id="default").team_token_budget == 100_000


def test_project_config_rejects_zero_rounds() -> None:
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate(
            {"project_id": "PRJ-001", "company_id": "default", "team_max_rounds": 0}
        )


def test_project_config_without_language_loads_as_japanese() -> None:
    data = make_config().model_dump(mode="json")
    del data["document_language"]
    assert ProjectConfig.model_validate(data).document_language is DocLanguage.JA


def test_an_old_project_config_with_dashboard_roles_still_loads() -> None:
    data = {**make_config().model_dump(mode="json"), "dashboard_roles": ["admin", "viewer"]}
    cfg = ProjectConfig.model_validate(data)
    assert "dashboard_roles" not in cfg.model_dump()
    with pytest.raises(ValidationError):  # other unknown fields are still refused
        ProjectConfig.model_validate({**data, "dashbord": 1})


def test_a_stage_round_limit_overrides_the_default() -> None:
    cfg = ProjectConfig.model_validate(
        {
            "project_id": "PRJ-001",
            "company_id": "default",
            "team_max_rounds_by_stage": {"BASIC_DESIGN": 6},
        }
    )
    assert cfg.max_rounds_for(DocType.BASIC_DESIGN) == 6
    assert cfg.max_rounds_for(DocType.SRS) == 3
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate(
            {"project_id": "PRJ-001", "company_id": "d", "team_max_rounds_by_stage": {"SRS": 0}}
        )


def test_a_stage_may_have_its_own_token_budget() -> None:
    """Spec 73 section 3."""
    cfg = ProjectConfig.model_validate(
        {
            "project_id": "PRJ-001",
            "company_id": "default",
            "team_token_budget": 300_000,
            "team_token_budget_by_stage": {"BASIC_DESIGN": 600_000},
        }
    )
    assert cfg.token_budget_for(DocType.BASIC_DESIGN) == 600_000
    assert cfg.token_budget_for(DocType.SRS) == 300_000
    assert cfg.draft_part_size is None
    assert cfg.evidence_match == "normalised"
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate(
            {"project_id": "PRJ-001", "company_id": "d", "team_token_budget_by_stage": {"SRS": 0}}
        )


def test_the_qa_question_budget_is_between_5_and_10_and_defaults_to_8() -> None:
    cfg = ProjectConfig.model_validate({"project_id": "PRJ-001", "company_id": "default"})
    assert (cfg.question_budget_for(DocType.BASIC_DESIGN), cfg.qa_scope) == (8, "delta")
    cfg = ProjectConfig.model_validate(
        {
            "project_id": "PRJ-001",
            "company_id": "default",
            "qa_question_budget_by_stage": {"BASIC_DESIGN": 10},
        }
    )
    assert cfg.question_budget_for(DocType.BASIC_DESIGN) == 10
    assert cfg.question_budget_for(DocType.SRS) == 8
    for bad in (4, 11):
        with pytest.raises(ValidationError):
            ProjectConfig.model_validate(
                {"project_id": "PRJ-001", "company_id": "d", "qa_question_budget": bad}
            )
