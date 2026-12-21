from masterba.impl.agents import CodeIssue, CodeReview
from masterba.impl.review import (
    LATE_BLOCKER_CAP,
    diff_text,
    issue_line,
    load_checklists,
    normalise,
    reviewer_system,
    settle,
    stalled,
)
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.models.enums import DocLanguage

NEST = load_profile(STACKS_DIR, "nestjs-react")
CHECKLISTS = load_checklists()
SRC = "backend/src/o/application/place.ts"
TEST = "backend/test/unit/o/place.spec.ts"


def issue(
    check: str = "DDD-03",
    severity: str = "blocking",
    path: str | None = SRC,
    action: str | None = "use the repository",
) -> CodeIssue:
    return CodeIssue.model_validate(
        {
            "checklist_id": check,
            "severity": severity,
            "path": path,
            "message": "m",
            "action_required": action,
        }
    )


def test_the_checklists_and_the_system_prompt() -> None:
    assert [c.stage for c in CHECKLISTS] == ["IMPL_DDD", "IMPL_SECURITY", "IMPL_UI"]
    system = reviewer_system(CHECKLISTS, DocLanguage.JA)
    assert "submit_code_review" in system and "- SEC-03 (blocking)" in system
    assert system.endswith("Write `message` and `action_required` in Japanese (日本語).")
    keeps = {c.id for cl in CHECKLISTS for c in cl.checks if c.keeps_blocking}
    assert keeps == {"DDD-01", "DDD-04", "SEC-01", "SEC-02", "SEC-03", "SEC-06", "SEC-07"}


def test_normalise_keeps_only_actionable_blockers_on_code() -> None:
    review = CodeReview(
        issues=[
            issue(),
            issue(check="XX-01"),
            issue(check="DDD-05"),  # an advisory check reported as blocking
            issue(action=" "),
            issue(path=TEST),
            issue(path="backend/src/elsewhere.ts", severity="advisory"),
        ]
    )
    issues, notes = normalise(review, CHECKLISTS, NEST, [SRC, TEST])
    assert [(i.checklist_id, i.severity, i.path) for i in issues] == [
        ("DDD-03", "blocking", SRC),
        ("DDD-05", "advisory", SRC),
        ("DDD-03", "advisory", SRC),
        ("DDD-03", "advisory", TEST),
        ("DDD-03", "advisory", None),
    ]
    assert notes == [
        "[XX-01] dropped (not a checklist entry)",
        f"[DDD-05] {SRC}: downgraded (advisory check)",
        f"[DDD-03] {SRC}: downgraded (no action required)",
        f"[DDD-03] {TEST}: downgraded (a test file; the coder may not change tests)",
    ]


def test_settle_applies_the_late_blocker_rule_to_files() -> None:
    first = settle([issue()], CHECKLISTS, first=True, previous=(), changed=())
    assert len(first.blockers) == 1 and first.keys == {("DDD-03", SRC)}
    other = "backend/src/o/domain/order.ts"
    later = settle(
        [
            issue(),  # already blocking: stays
            issue(check="DDD-02", path=other),  # unchanged file, ordinary check: advisory
            issue(check="DDD-02", path=SRC),  # its file changed: stays
            issue(check="SEC-02", path=other),  # keeps_blocking: stays
            issue(severity="advisory"),
        ],
        CHECKLISTS,
        first=False,
        previous=first.keys,
        changed=[SRC],
    )
    assert [(i.checklist_id, i.path) for i in later.blockers] == [
        ("DDD-03", SRC),
        ("DDD-02", SRC),
        ("SEC-02", other),
    ]
    assert len(later.advisories) == 2
    assert later.notes == (f"[DDD-02] {other}: late blocker downgraded to advisory",)
    many = [issue(check="SEC-01", path=f"backend/src/f{n}.ts") for n in range(7)]
    capped = settle(many, CHECKLISTS, first=False, previous=(), changed=())
    assert len(capped.blockers) == LATE_BLOCKER_CAP and len(capped.advisories) == 2


def test_stalled_reviews() -> None:
    assert stalled([2], same_set=True) == "no progress: the reviewer raised the same blockers again"
    assert stalled([2, 2, 2], same_set=False) == (
        "no progress: review blockers did not go down in 2 reviews"
    )
    assert stalled([3, 2, 2], same_set=False) is None
    assert stalled([1, 1], same_set=False) is None


def test_diff_text_and_issue_lines() -> None:
    before = {"a.ts": "x\n", "gone.ts": "y\n", "same.ts": "z\n"}
    after = {"a.ts": "x2\n", "new.ts": "n\n", "same.ts": "z\n"}
    diff, paths = diff_text(before, after)
    assert paths == ["a.ts", "gone.ts", "new.ts"]
    assert "--- a/a.ts\n+++ b/a.ts" in diff and "+x2" in diff
    assert "--- /dev/null\n+++ b/new.ts" in diff and "+++ /dev/null" in diff
    small, _ = diff_text(before, after, limit=60)
    assert "(not shown, over the size limit:" in small
    assert issue_line(issue()) == f"[DDD-03] {SRC}: m Fix: use the repository"
    assert issue_line(issue(path=None, action=None)) == "[DDD-03] slice: m"
