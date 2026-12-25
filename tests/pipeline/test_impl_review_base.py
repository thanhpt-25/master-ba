"""The review of the system step reads what every resume changed (spec 47 section 6.11)."""

import pytest

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.review import MAX_DIFF_CHARS
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.team import impl_system
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import FIX, IT, SLICE_CODE, SLICE_TESTS, ST, fix, slices_green

MARK = "export class KeptByAStop {}"


def test_a_resume_reviews_the_fixes_of_the_stop_before_it(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")
    config = get_config(chain)
    set_config(chain, config.model_copy(update={"impl_max_attempts": 1}))
    first = Models(
        strong=[demo_architecture(), *[OK] * 6],
        std=[*SLICE_CODE, fix(MARK + "\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, failed=IT_IDS), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]))
    sandbox.add(run(ST, passed=ST_IDS))
    stopped = run_impl(chain, first.picker(), sandbox, stack=NEST)
    assert stopped.status is TeamRunStatus.ESCALATED
    assert MARK in (chain.path / "code" / "workspace" / FIX).read_text()

    second = Models(strong=[OK] * 4, std=[], light=[])  # now every case passes
    sandbox = FakeSandbox()
    sandbox.add(run(SandboxStep.TYPECHECK), *system_green())
    result = run_impl(chain, second.picker(), sandbox, resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    review = second.fakes["strong"].calls[0].user
    assert "System step (IT and ST fixes)" in review
    assert "+" + MARK in review


def test_production_files_come_first_in_the_difference() -> None:
    class Context:
        profile = load_profile(STACKS_DIR, "nestjs-react")

    test = "backend/test/unit/access/a.spec.ts"
    now = {test: "x" * (MAX_DIFF_CHARS - 200), "frontend/src/App.tsx": "const shown = 1;\n" * 40}
    text, paths = impl_system._step_diff(Context(), {}, now)  # type: ignore[arg-type]
    assert "const shown" in text and f"not shown, over the size limit: {test}" in text
    assert set(paths) == set(now)
