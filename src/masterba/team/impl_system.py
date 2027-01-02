"""The system step of the implementation team, after the last slice (spec 44 section 4.6).

Every slice is green. The end-to-end writer writes Playwright tests for the ST cases, then the
sandbox runs the integration tests (IT) against a throwaway PostgreSQL and the system tests (ST)
against the started system. Failures go to the coder, whose fixes must keep the unit tests green
and pass the code gates before IT and ST run again.
"""

import hashlib
import posixpath
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, fields
from functools import partial
from typing import Any

from masterba.impl.agents import (
    CodeChanges,
    CoderQuestion,
    Dispute,
    FileChanges,
    FileWrite,
    answer_questions,
    write_e2e_tests,
)
from masterba.impl.budget import take_stop
from masterba.impl.causes import NO_MESSAGE, cause_lines, group_causes, normalised, signature
from masterba.impl.code_gates import check_auth_contract, check_coverage, hashes, snapshot
from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.e2e_blocks import keep_tests, weakened
from masterba.impl.e2e_routes import app_routes, route_problems, route_table
from masterba.impl.paths import is_junk, layer_of
from masterba.impl.readiness import Readiness, earlier_data
from masterba.impl.review import (
    MAX_REVIEW_ROUNDS,
    diff_text,
    issue_line,
    key_of,
    normalise,
    reviewer_system,
    settle,
    stalled,
)
from masterba.impl.sandbox import SandboxResult, SandboxStep, cut, tc_ids_in
from masterba.impl.test_accounts import account_names, provisioning_gap, setup_refusal
from masterba.impl.tiers import UPGRADE_AFTER, Role, upgrade_due
from masterba.impl.version import harness_version
from masterba.impl.workspace import (
    CODER,
    SECRET_TOKEN,
    change_problems,
    without_it_test,
    workspace_files,
)
from masterba.impl.workspace import Role as WriteRole
from masterba.llm import LLM, LLMError, LLMResult
from masterba.models import Layer, Slice
from masterba.models.enums import Level, TestResult
from masterba.team.impl_briefs import (
    SMOKE_ID,
    Brief,
    _e2e_files,
    _failing_files,
    _owners,
    _Target,
    _test_layer,
    _traced,
    _under,
    account_keys,
    api_key_names,
    case_line,
    compile_brief,
    e2e_brief,
    early_e2e_brief,
    history_block,
    judge_brief,
    level_ids,
    pick_brief,
    system_brief,
)
from masterba.team.impl_context import (
    MAX_ADVISORIES,
    ImplContext,
    SliceStats,
)
from masterba.team.impl_loop import (
    GREEN_STEPS,
    MAX_QUESTIONS,
    MAX_TEST_FIXES,
    _apply,
    _call,
    _call_with_files,
    _gates,
    _only_coverage,
    _only_in_tests,
    _review,
    _SliceState,
    _Stop,
    answer_problems,
    failure_text,
    run_step,
    unread,
    write_code_with,
)
from masterba.team.impl_loop import (
    _answer as _slice_answer,
)
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import LEFTOVER

E2E_WRITER = WriteRole("e2e-writer", tests_only=True)
E2E_SUFFIX = ".e2e.ts"
# Attempts beyond the limit while the code does not compile (spec 44 10.27).
COMPILE_EXTRA = 2
# The head of a failing case's message that the digest keeps (spec 44 10.37).
CASE_DIGEST_CHARS = 700
# What the digest shows of the pages the failing cases ended on, all cases together.
DIGEST_PAGE_CHARS = 20_000
# The names an end-to-end test may read from the environment: `process.env.NAME`.
_ENV_READ = re.compile(
    r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)|process\.env\[['\"]([^'\"]+)['\"]\]"
)


@dataclass
class _Rounds:
    """The reviews of the system step so far (spec 44 10.26)."""

    counts: list[int] = field(default_factory=list)  # of this process, a resume starts again
    previous: frozenset[tuple[str, str | None]] = frozenset()
    # The files as the last review read them: path -> hash.
    seen: dict[str, str] = field(default_factory=dict)
    # The blockers of the last review, line by line, until the coder was reminded of them.
    open: list[tuple[tuple[str, str | None], str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "previous": sorted(([c, p] for c, p in self.previous), key=str),
            "seen": dict(self.seen),
            "open": [[check, path, line] for (check, path), line in self.open],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "_Rounds":
        return cls(
            previous=frozenset((c, p) for c, p in data.get("previous", [])),
            seen=dict(data.get("seen", {})),
            open=[((c, p), line) for c, p, line in data.get("open", [])],
        )


@dataclass
class _Reviews:
    """What the reviews of the step found, kept over a stop (spec 47 section 6.13)."""

    key: str = ""  # the design and the checklists they were made for
    step: _Rounds = field(default_factory=_Rounds)
    sweep: _Rounds = field(default_factory=_Rounds)
    disputes: list[Dispute] = field(default_factory=list)
    # Findings about rights whose fix still gets IT tests (spec 44 10.36).
    access: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "step": self.step.as_dict(),
            "sweep": self.sweep.as_dict(),
            "disputes": [d.model_dump() for d in self.disputes],
            "access": list(self.access),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "_Reviews":
        return cls(
            key=str(data.get("key", "")),
            step=_Rounds.from_dict(data.get("step", {})),
            sweep=_Rounds.from_dict(data.get("sweep", {})),
            disputes=[Dispute.model_validate(d) for d in data.get("disputes", [])],
            access=list(data.get("access", [])),
        )


@dataclass
class SystemStats:
    e2e_attempts: int = 0
    fix_attempts: int = 0
    # Spec 47 section 6: how often each cause was given to the coder, the most passing cases,
    # the fixes in a row without more of them, and what these counts depend on. Across resumes.
    tried: dict[str, int] = field(default_factory=dict)
    best: int = 0
    no_gain: int = 0
    basis: str = ""
    upgraded: list[str] = field(default_factory=list)
    questions: int = 0
    gate_failures: int = 0
    # The last IT and ST runs: case id -> result.
    results: dict[str, str] = field(default_factory=dict)
    advisories: list[str] = field(default_factory=list)
    # Case id -> the head of the runner's message in the last run (spec 44 10.37).
    failures: dict[str, str] = field(default_factory=dict)
    # Case id -> the rest of the report and the page it ended on (spec 47 section 6.6).
    details: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Files under the coverage limit that a kept fix brought (spec 47 section 6.9).
    uncovered: list[str] = field(default_factory=list)
    # The UTC time the last IT or ST step's clock started at, when it was moved (spec 45 s. 6).
    clock: str | None = None
    reviews: _Reviews = field(default_factory=_Reviews)

    def progress(self) -> dict[str, Any]:
        """What the checkpoint keeps: the stats, and the reviews a resume goes on from."""
        return {**self.as_dict(), "reviews": self.reviews.as_dict()}

    def as_dict(self) -> dict[str, Any]:
        return {
            "e2e_attempts": self.e2e_attempts,
            "fix_attempts": self.fix_attempts,
            "tried": dict(self.tried),
            "best": self.best,
            "no_gain": self.no_gain,
            "basis": self.basis,
            "upgraded": list(self.upgraded),
            "questions": self.questions,
            "gate_failures": self.gate_failures,
            "results": {tc: r for tc, r in self.results.items() if tc != SMOKE_ID},
            "advisories": list(self.advisories),
            "uncovered": list(self.uncovered),
            "clock": self.clock,
        }

    def digest(self, ids: Sequence[str]) -> list[str]:
        """Per failed case of `ids`: its id, the head of the runner's message, where it failed
        and, while there is room, the page it ended on."""
        out: list[str] = []
        room = DIGEST_PAGE_CHARS
        for tc in ids:
            if tc not in self.failures:
                continue
            text = f"{tc}: {self.failures[tc]}"
            detail, page = self.details.get(tc, ("", ""))
            if detail:
                text += f"\n{detail}"
            if page and len(page) <= room:
                room -= len(page)
                text += f"\nThe page at that moment:\n{page}"
            out.append(text)
        return out

    def advise(self, lines: Sequence[str]) -> None:
        for line in lines:
            if line not in self.advisories and len(self.advisories) < MAX_ADVISORIES:
                self.advisories.append(line)


def _groups(ctx: ImplContext, failing: Sequence[str]) -> list[list[str]]:
    """The failing cases grouped by the test file that holds them; the rest form the last group."""
    groups: list[list[str]] = []
    placed: set[str] = set()
    for path in sorted(_test_layer(ctx)):
        text = (ctx.workspace / path).read_text(encoding="utf-8", errors="replace")
        ids = set(tc_ids_in(text)) & set(failing)
        if ids:
            groups.append([tc for tc in failing if tc in ids])
            placed |= ids
    rest = [tc for tc in failing if tc not in placed]
    return [*groups, rest] if rest else groups


# Cases of a cause that run before the whole of IT and ST (section 6.2).
FIRST_CASES = 2
# A text of the last run in the feedback when the brief has the messages of the cause.
FEEDBACK_CHARS = 6_000
# Fixes in a row without more passing cases that end the step (section 6.3).
NO_GAIN_LIMIT = 2


def _target(ctx: ImplContext, stats: SystemStats, failing: Sequence[str]) -> _Target:
    """The cause tried the fewest times, then the one with the most cases (section 6.1)."""
    known = {tc: stats.failures[tc] for tc in failing if tc in stats.failures}
    targets = [_Target(c.key, c.cases, c) for c in group_causes(known)]
    for group in _groups(ctx, [tc for tc in failing if tc not in known]):
        targets.append(_Target(f"cases {', '.join(group[:3])}", tuple(group)))
    if not targets:
        return _Target("review", ())
    return min(targets, key=lambda t: stats.tried.get(t.key, 0))  # a tie keeps the order


UNDONE_CHARS = 2500
EARLIER_ERRORS = 4
ERROR_CHARS = 600


def _production_diff(ctx: ImplContext, before: dict[str, str], limit: int) -> str:
    now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    keep = {
        p
        for p in set(before) | set(now)
        if before.get(p) != now.get(p) and layer_of(ctx.profile, p) is not Layer.TEST
    }
    diff, _ = diff_text(
        {p: before[p] for p in keep if p in before}, {p: now[p] for p in keep if p in now}, limit
    )
    return cut(diff, limit)


def _remember(state: _SliceState, feedback: Sequence[str]) -> list[str]:
    """Spec 44 10.29: the feedback plus the errors and undone change of earlier attempts."""
    seen = [cut(f, ERROR_CHARS) for f in feedback if f.strip()]
    memory = [e for e in state.earlier if e not in seen]
    state.earlier = [*memory, *seen][-EARLIER_ERRORS:]
    extra: list[str] = []
    if state.undone:
        extra += [
            "The change that was undone (do not repeat its mistake, keep its good parts):",
            state.undone,
        ]
        state.undone = ""
    if memory:
        extra += ["Earlier in this step (all of these must stay fixed):", *memory]
    return [*feedback, *extra]


_RAW_TEST_IMPORT = re.compile(r"import\s*\{([^}]*)\}\s*from\s*['\"]@playwright/test['\"];?")


def _base_import(path: str, root: str) -> str:
    """The import path of `<e2e folder>/support/base` from a test file."""
    relative = posixpath.relpath(f"{root}/support/base", posixpath.dirname(path))
    return relative if relative.startswith(".") else f"./{relative}"


def _rewrite_import(match: re.Match[str], *, base: str) -> str:
    names = [n.strip() for n in match.group(1).split(",") if n.strip()]
    ours = [n for n in names if n.split(" as ")[0].strip() in ("test", "expect")]
    if not any(n.split(" as ")[0].strip() == "test" for n in ours):
        return match.group(0)
    rest = [n for n in names if n not in ours]
    lines = [f"import {{ {', '.join(ours)} }} from '{base}';"]
    if rest:
        lines.append(f"import {{ {', '.join(rest)} }} from '@playwright/test';")
    return "\n".join(lines)


_BAD_UPLOAD = re.compile(
    r"buffer:\s*new\s+(?:TextEncoder\(\)\.encode|Uint8Array)\b|buffer:\s*Uint8Array\."
)
_TEXT_UPLOAD = re.compile(r"buffer:\s*new\s+TextEncoder\(\)\.encode\(([^()]*)\)")


def use_buffer_uploads(ctx: ImplContext) -> list[str]:
    """Spec 44 10.38: `setInputFiles` reads a Uint8Array as base64; a text buffer is made with
    `Buffer.from`. Done in code, like `use_base_test`."""
    changed: list[str] = []
    for rel in _e2e_files(ctx):
        if not rel.endswith(".ts"):
            continue
        path = ctx.workspace / rel
        text = path.read_text(encoding="utf-8", errors="replace")
        fixed = _TEXT_UPLOAD.sub(lambda m: f"buffer: Buffer.from({m.group(1)}, 'utf8')", text)
        if fixed != text:
            path.write_text(fixed, encoding="utf-8")
            changed.append(rel)
    return changed


def use_base_test(ctx: ImplContext) -> list[str]:
    """Spec 45 section 6: every test file takes `test` and `expect` from `support/base`, which
    gives the page the runner's time. Done in code, so no model call is needed for it."""
    root = posixpath.dirname(ctx.profile.workspace.e2e_root.rstrip("/")) or "."
    if not (ctx.workspace / root / "support" / "base.ts").is_file():
        return []
    changed: list[str] = []
    for rel in _e2e_files(ctx):
        if not rel.endswith(".e2e.ts"):
            continue
        path = ctx.workspace / rel
        text = path.read_text(encoding="utf-8")
        base = _base_import(rel, root)
        fixed = _RAW_TEST_IMPORT.sub(partial(_rewrite_import, base=base), text)
        if fixed != text:
            path.write_text(fixed, encoding="utf-8")
            changed.append(rel)
    return changed


def _apply_e2e(ctx: ImplContext, changes: FileChanges) -> tuple[list[str], list[str]]:
    touched, problems = _apply(ctx, E2E_WRITER, changes)
    if not problems:
        touched = list(dict.fromkeys([*touched, *use_base_test(ctx), *use_buffer_uploads(ctx)]))
    return touched, problems


def _e2e_problems(ctx: ImplContext, changes: FileChanges) -> list[str]:
    root = ctx.profile.workspace.e2e_root
    problems = change_problems(ctx.profile, E2E_WRITER, changes)
    for path in [f.path for f in changes.files] + list(changes.delete):
        if not _under(root, path) or not path.endswith(".ts"):
            problems.append(f"{path}: write only {root}/*.ts files")
    allowed = set(ctx.profile.workspace.e2e_env) | set(
        account_keys(ctx)  # spec 44 10.44
    )
    allowed |= set(api_key_names(ctx))
    known = app_routes(ctx.workspace, ctx.profile, workspace_files(ctx.workspace))
    for f in changes.files:
        if f.path.endswith(".ts"):
            problems += route_problems(f.path, f.content, known)  # spec 44 10.42
        if _BAD_UPLOAD.search(f.content):
            problems.append(
                f"{f.path}: give setInputFiles a buffer made with Buffer.from(text, 'utf8'), "
                "never a Uint8Array or TextEncoder (the runner reads it as base64)"
            )
        names = {a or b for a, b in _ENV_READ.findall(f.content)}
        unknown = sorted(names - allowed)
        if unknown:
            problems.append(
                f"{f.path} reads {', '.join(unknown)} from the environment; no file defines it. "
                f"Only {', '.join(sorted(allowed))} exist: create data through the routes of "
                "the application; a sign-in account of another role is not created by a test"
            )
    return problems


def _holds_secret_token(ctx: ImplContext, paths: Sequence[str]) -> bool:
    """True when a file holds a masked-secret placeholder (10.14): the suite is rewritten."""
    return any(
        SECRET_TOKEN.search((ctx.workspace / p).read_text(encoding="utf-8", errors="replace"))
        for p in paths
    )


def _unnamed(ctx: ImplContext, wanted: Sequence[str]) -> list[str]:
    named: set[str] = set()
    for rel in _e2e_files(ctx):
        named.update(tc_ids_in((ctx.workspace / rel).read_text(encoding="utf-8")))
    return [f"{tc} has no test named after it" for tc in wanted if tc not in named]


def is_automatic(ctx: ImplContext, tc: str) -> bool:
    """False for a case that turned out to be manual during the run (spec 47 section 4)."""
    return tc == SMOKE_ID or tc in ctx.cases


def _take_manual(ctx: ImplContext, answer: FileChanges, cases: Collection[str]) -> list[str]:
    """Keep the cases the writer calls manual; the problems of those that may not be."""
    if not answer.manual:
        return []
    asked = {tc: case for tc, case in ctx.cases.items() if tc in cases}
    old = ctx.readiness or Readiness(gaps=[], settled=True)
    named = {tc: why for tc, why in answer.manual.items() if tc not in old.reasons()}
    kept, problems = earlier_data(named, asked)
    for item in kept:
        del ctx.cases[item.test_id]
        ctx.waiting.pop(item.test_id, None)
        ctx.results.pop(item.test_id, None)
        ctx.team.post(
            "e2e-writer", "team", MessageType.DONE, None, f"{item.test_id} manual: {item.reason}"
        )
    ctx.readiness = old.model_copy(update={"manual": [*old.manual, *kept]})
    return problems


def _put_off(ctx: ImplContext, answer: FileChanges, cases: Collection[str]) -> list[str]:
    """Keep the cases an answer puts off (spec 47 section 5.6); the problems of the others."""
    for tc in tc_ids_in(*(f.content for f in answer.files)):  # it has a test after all
        if tc in cases:
            ctx.waiting.pop(tc, None)
    if not ctx.unbuilt or not answer.later:
        return []
    open_slices = [s.id for s in ctx.unbuilt]
    problems = []
    for tc, slice_id in answer.later.items():
        if tc not in cases or tc == SMOKE_ID:
            problems.append(f"{tc} is not a case you may put off")
        elif slice_id not in open_slices:
            problems.append(
                f"{tc} waits for {slice_id}, which is no slice that is still to be built "
                f"({', '.join(open_slices)}): write its test now"
            )
        else:
            ctx.waiting[tc] = slice_id
    return problems


def _write_e2e(
    ctx: ImplContext,
    stats: SystemStats,
    st_ids: Sequence[str],
    first: Sequence[str] = (),
    make: Callable[[Sequence[str]], Brief] | None = None,
    pick: Callable[[Collection[str]], str] | None = None,
    slice_id: str = "system",
) -> list[str]:
    """Run the end-to-end writer until every ST case has a Playwright test.

    `make` builds the brief for some cases; the writer may then ask for files, which stay in its
    briefs under `slice_id`, and `pick` is the brief of the file scout (spec 47 section 6.18)."""
    team = ctx.team
    feedback: list[str] = list(first)
    written: list[str] = []
    for attempt in range(1, ctx.max_attempts + 1):
        stats.e2e_attempts = attempt
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "e2e-writer" not in stats.upgraded:
            stats.upgraded.append("e2e-writer")
            team.emit(f"{team.run_id} system: e2e writer moved to the strong tier")
        write = partial(write_e2e_tests, feedback=tuple(feedback), conventions=ctx.conventions)
        problems: list[str] = []
        if make is None:
            changes = _call(ctx, Role.E2E_WRITER, upgraded, partial(write, brief=e2e_brief(ctx)))
        else:
            changes, problems = _call_with_files(
                ctx,
                Role.E2E_WRITER,
                upgraded,
                make,
                lambda llm, text, write=write: write(llm, brief=text),  # type: ignore[misc]
                slice_id,
                pick if attempt == 1 else None,
            )
        if changes is None:
            feedback = [unread(ctx, Role.E2E_WRITER)]
            continue
        team.log("e2e-writer-files", changes.model_dump_json(indent=2))
        if not problems:
            problems = [
                *_take_manual(ctx, changes, st_ids),
                *_put_off(ctx, changes, st_ids),
                *_e2e_problems(ctx, changes),
            ]
        if not problems:
            touched, problems = _apply_e2e(ctx, changes)
            written = list(dict.fromkeys([*written, *touched]))
            problems += _unnamed(
                ctx, [tc for tc in st_ids if tc not in ctx.waiting and is_automatic(ctx, tc)]
            )
        if not problems:
            team.post(
                "e2e-writer", "coder", MessageType.DONE, None, f"{len(st_ids)} ST case(s) written"
            )
            return written
        feedback = problems
        ctx.ledger.refused(Role.E2E_WRITER.value)
        team.post("sandbox", "e2e-writer", MessageType.FEEDBACK, None, "; ".join(problems))
    raise _Stop(f"system: the e2e writer did not cover the ST cases in {ctx.max_attempts} attempts")


def _ask_test_writer(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    questions: Sequence[CoderQuestion],
) -> list[str]:
    """Questions on IT cases go to the test writer, with the brief of the slice that owns them."""
    plan = ctx.architecture.plan.slices
    notes: list[str] = []
    for item in plan:
        asked = [q for q in questions if q.test_id in item.test_ids]
        if not asked:
            continue
        if stats.questions >= MAX_QUESTIONS:
            notes.append(f"No more questions ({MAX_QUESTIONS} were asked).")
            break
        stats.questions += 1
        owner = _SliceState(
            before=state.before,
            test_files=list(hashes(ctx.workspace, _test_layer(ctx))),
        )
        notes.append(_slice_answer(ctx, item, SliceStats(), owner, asked, counted=False))
        state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    return notes


def write_missing_it(ctx: ImplContext, state: _SliceState, ids: Sequence[str]) -> list[str]:
    """Spec 47 5.5: the test writer writes the IT tests that are missing; what still has none."""
    missing = without_it_test(ctx.workspace, ids, _test_layer(ctx))
    if not missing:
        return []
    for item in ctx.architecture.plan.slices:
        own = [tc for tc in missing if tc in item.test_ids]
        if not own:
            continue
        ask = (
            "No integration test is named after this case, so it was never run. Write it in an "
            "integration test file, against the running application and its database."
        )
        asked = [CoderQuestion(test_id=tc, question=ask) for tc in own]
        owner = _SliceState(
            before=state.before, test_files=list(hashes(ctx.workspace, _test_layer(ctx)))
        )
        _slice_answer(ctx, item, SliceStats(), owner, asked, counted=False)
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    return without_it_test(ctx.workspace, ids, _test_layer(ctx))


def _answer(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    questions: Sequence[CoderQuestion],
    st_ids: Sequence[str],
    it_ids: Sequence[str] = (),
    extra: Sequence[str] = (),
    make: Callable[[Sequence[str]], Brief] | None = None,
    slice_id: str = "system",
) -> str:
    """ST questions go to the e2e writer, those on `it_ids` to the test writer (10.8); unit cases
    are fixed, except while a finding of the reviewer is worked on (spec 47 section 6.12)."""
    team = ctx.team
    from_it = [q for q in questions if q.test_id in it_ids]
    fixed = [q.test_id for q in questions if q.test_id not in st_ids and q not in from_it]
    asked = [q for q in questions if q.test_id in st_ids]
    notes = (
        [f"The tests of {', '.join(fixed)} are fixed since their slice; make them pass."]
        if fixed
        else []
    )
    notes += _ask_test_writer(ctx, stats, state, from_it) if from_it else []
    if not asked:
        return " ".join(notes)
    if stats.questions >= MAX_QUESTIONS:
        return " ".join([*notes, f"No more questions ({MAX_QUESTIONS} were asked)."])
    stats.questions += 1
    text = "; ".join(f"{q.test_id}: {q.question}" for q in asked)
    team.post("coder", "e2e-writer", MessageType.QUESTION, None, cut(text, 1000))
    ask = partial(
        answer_questions,
        questions=tuple(asked),
        prompt="impl-e2e-writer.md",
        conventions=ctx.conventions,
    )
    note = ""
    for refused in (False, True):  # a refused change is sent back once (spec 47 section 6.6)
        answer, problems = _ask_e2e(
            ctx, stats, [q.test_id for q in asked], ask, make, note, slice_id
        )
        if answer is None:
            return " ".join([*notes, "The e2e writer could not answer; make the tests pass."])
        team.log("e2e-writer-answer", answer.model_dump_json(indent=2))
        note = answer.note.strip() or "(no explanation)"
        if make is not None:
            _put_off(ctx, answer, [q.test_id for q in asked])
            st_ids = [tc for tc in st_ids if tc not in ctx.waiting]
        problems = problems or _take_e2e(ctx, stats, answer, st_ids)
        if not problems:
            break
        team.post("sandbox", "e2e-writer", MessageType.FEEDBACK, None, "; ".join(problems))
        ctx.ledger.refused(Role.E2E_WRITER.value)
        if refused or make is not None:
            return " ".join(
                [*notes, f"Answer of the e2e writer: {note} (its change of the tests was refused)"]
            )
        note = "; ".join(problems)
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    team.post("e2e-writer", "coder", MessageType.ANSWER, None, cut(note, 1000))
    return " ".join([*notes, f"Answer of the e2e writer: {note}"])


def _ask_e2e(
    ctx: ImplContext,
    stats: SystemStats,
    cases: Sequence[str],
    ask: Callable[..., LLMResult[FileChanges]],
    early: Callable[[Sequence[str]], Brief] | None,
    refusal: str,
    slice_id: str,
) -> tuple[FileChanges | None, list[str]]:
    """The e2e writer's answer; it may ask for files. `early`: the brief of the early step."""
    if early is not None:
        return _call_with_files(
            ctx,
            Role.E2E_WRITER,
            False,
            early,
            lambda llm, text: ask(llm, brief=text),
            slice_id,
        )
    digest = stats.digest(cases)

    def answer(llm: LLM, text: str) -> LLMResult[FileChanges]:
        if refusal:
            text += f"\n\n## Your last change of the tests was refused\n\n{refusal}"
        return ask(llm, brief=text)

    pick = partial(pick_brief, ctx, "judge failing system tests", cases, digest)
    make = partial(judge_brief, ctx, cases, digest)
    return _call_with_files(ctx, Role.E2E_WRITER, False, make, answer, pick=pick)


def _only_failing(ctx: ImplContext, stats: SystemStats, answer: FileChanges) -> FileChanges:
    """The answer with the old test of every case that passes (spec 47 section 6.7)."""
    passing = {tc for tc, result in stats.results.items() if result == "passed"}
    files = []
    for item in answer.files:
        if (ctx.workspace / item.path).is_file():
            text, kept = keep_tests(_text(ctx, item.path), item.content, passing)
            if kept:
                ctx.team.log("e2e-tests-kept", f"{item.path}: {', '.join(kept)} pass; unchanged")
                item = item.model_copy(update={"content": text})
        files.append(item)
    return answer.model_copy(update={"files": files})


def _take_e2e(
    ctx: ImplContext, stats: SystemStats, answer: FileChanges, st_ids: Sequence[str]
) -> list[str]:
    """Write the changed end-to-end tests; the problems, with the old tests back, if refused."""
    problems = _e2e_problems(ctx, answer)
    for item in answer.files:
        if not problems and (ctx.workspace / item.path).is_file():
            problems += weakened(item.path, _text(ctx, item.path), item.content)
    if not problems:
        answer = _only_failing(ctx, stats, answer)
    if problems:
        return problems
    saved = snapshot(ctx.workspace, _e2e_files(ctx))
    touched, problems = _apply_e2e(ctx, answer)
    problems += _unnamed(ctx, st_ids)
    if problems:  # every ST case keeps its test
        _put_tests_back(ctx, saved, touched)
    return problems


def _put_tests_back(ctx: ImplContext, saved: dict[str, str], touched: Sequence[str]) -> None:
    for rel in touched:
        path = ctx.workspace / rel
        if rel in saved:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(saved[rel], encoding="utf-8")
        else:
            path.unlink(missing_ok=True)


# Failing cases, and characters of the files that hold them, judged in one call (section 6.6).
JUDGE_CASES = 30
JUDGE_FILE_CHARS = 50_000
REPORT_CHARS = 6_000
# Cases with a fault in the application that one fix of the coder is about.
REPORTED_CASES = 12


def _to_judge(
    ctx: ImplContext, stats: SystemStats, target: _Target, st_ids: Sequence[str]
) -> list[str]:
    """The failing ST cases of the target's test files, then of others while there is room."""
    if not any(tc in st_ids for tc in target.cases):
        return []
    failing = [tc for tc in st_ids if tc in stats.failures or tc in target.cases]
    held: list[tuple[int, list[str]]] = []
    for rel in _e2e_files(ctx):
        text = _text(ctx, rel)
        ids = [tc for tc in failing if tc in tc_ids_in(text)]
        if ids:
            held.append((len(text), ids))
    held.sort(key=lambda h: (-len(set(h[1]) & set(target.cases)), -len(h[1])))
    out: list[str] = []
    used = 0
    for size, ids in held:
        if out and used + size > JUDGE_FILE_CHARS:
            continue
        used += size
        out += [tc for tc in ids if tc not in out]
    first = [tc for tc in out if tc in target.cases]
    return [*first, *(tc for tc in out if tc not in first)][:JUDGE_CASES]


def _review_e2e(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    target: _Target,
    st_ids: Sequence[str],
    feedback: Sequence[str],
    broke: str = "",
) -> str:
    """The e2e writer judges the failing ST cases before the coder is asked: it corrects the tests
    that are wrong and names the faults of the app (spec 44 10.19 and 10.38, spec 47 6.6)."""
    cases = _to_judge(ctx, stats, target, st_ids)
    if not cases:
        return ""
    seen = frozenset((tc, stats.failures.get(tc, "")) for tc in cases)
    if (
        not broke and state.report and seen <= state.judged
    ):  # nothing moved since: the report stands, once
        report, state.report = state.report, ""
        return report
    text = (
        f"{'These system tests fail' if len(cases) > 1 else 'This system test fails'} against "
        "the running app; what each reported is in the brief. Judge every one of them. When the "
        "test and the app disagree on a title, a format or a value the design does not fix, the "
        "app is right: correct the test to match the app. Keep what the case checks. For each "
        "case whose fault is in the app, write one line in `note`: the case id, the file, and "
        "what must change there. Do not name a case there whose test you corrected."
    )
    if broke:
        text += (
            "\nYour last correction was undone, because these cases passed before it and failed "
            f"with it. Correct the failing cases again without breaking them:\n{broke}"
        )
    if not any(tc in stats.failures for tc in cases):
        text += "\n" + cut("\n".join(feedback), 1500)
    if unknown := _existing_route_problems(ctx):  # spec 44 10.42
        text += "\n" + "\n".join(unknown[:MAX_ROUTE_LINES])
    asked = [CoderQuestion(test_id=cases[0], question=text)]
    asked += [CoderQuestion(test_id=tc, question="Judge it in the same way.") for tc in cases[1:]]
    saved = stats.questions
    stats.questions = 0  # not counted in the quota of the coder's questions
    try:
        report = cut(_answer(ctx, stats, state, asked, st_ids), REPORT_CHARS)
    finally:
        stats.questions = saved
    state.judged, state.report = seen, report
    return report


def _passed(stats: SystemStats) -> int:
    return sum(1 for result in stats.results.values() if result == "passed")


def _try_tests(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    old: dict[str, str],
    ut_ids: Sequence[str],
    it_ids: Sequence[str],
    st_ids: Sequence[str],
) -> tuple[list[str], list[str], str]:
    """Run ST on corrected tests (sections 6.6 and 6.7): the failing cases, the output, and what
    the cases that passed before report now; with any of these the old tests are back."""
    results, failures, details = dict(stats.results), stats.failures, stats.details
    had = _passed(stats)
    still, texts = _run(ctx, stats, (), st_ids)
    lost = [tc for tc in st_ids if results.get(tc) == "passed" and stats.results[tc] != "passed"]
    if lost:
        ctx.team.log("e2e-regression", ", ".join(lost))
        broke = "\n".join(stats.digest(lost)) or ", ".join(lost)
        _put_tests_back(ctx, old, list(dict.fromkeys([*old, *_e2e_files(ctx)])))
        state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
        stats.results, stats.failures, stats.details = results, failures, details
        return [], [], broke
    _checked(ctx, state)
    if _passed(stats) > had:
        state.tested = True  # the gain counts whatever becomes of the coder's change
    if state.compiles and _passing(ctx, stats, ut_ids) >= stats.best:
        state.best = state.checked
    red_it = [tc for tc in it_ids if stats.results.get(tc) not in ("passed", "skipped")]
    return [*red_it, *still], texts, ""


MAX_ROUTE_LINES = 8


def _existing_route_problems(ctx: ImplContext) -> list[str]:
    """Spec 44 10.42: calls of the e2e files already in the workspace to routes nobody has."""
    known = app_routes(ctx.workspace, ctx.profile, workspace_files(ctx.workspace))
    out: list[str] = []
    for rel in _e2e_files(ctx):
        if rel.endswith(".ts"):
            text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
            out += route_problems(rel, text, known)
    return out


def _case_messages(result: SandboxResult, wanted: Sequence[str]) -> dict[str, str]:
    """Spec 44 10.37: the head of the message of each failing case, for the cases that ran."""
    out: dict[str, str] = {}
    for case in result.cases:
        if case.result not in (TestResult.FAILED, TestResult.ERROR):
            continue
        head = " ".join(case.reason.split())[:CASE_DIGEST_CHARS] or "(no message in the report)"
        for tc in case.tc_ids:
            if tc in wanted and tc not in out:
                out[tc] = head
    return out


def _case_details(result: SandboxResult) -> dict[str, tuple[str, str]]:
    """What the report says beside the message, and the page, of each failing case."""
    out: dict[str, tuple[str, str]] = {}
    for case in result.cases:
        if case.result in (TestResult.FAILED, TestResult.ERROR) and (case.detail or case.page):
            for tc in case.tc_ids:
                out.setdefault(tc, (case.detail, case.page))
    return out


def _text(ctx: ImplContext, path: str) -> str:
    return (ctx.workspace / path).read_text(encoding="utf-8", errors="replace")


def _selected(ctx: ImplContext, wanted: Sequence[str]) -> Sequence[str]:
    """`wanted` when the workspace still tests a manual case, else () for the whole step."""
    manual = ctx.readiness.reasons() if ctx.readiness else {}
    if manual and any(set(tc_ids_in(_text(ctx, p))) & manual.keys() for p in _test_layer(ctx)):
        return wanted
    return ()


def _run(
    ctx: ImplContext, stats: SystemStats, it_ids: Sequence[str], st_ids: Sequence[str]
) -> tuple[list[str], list[str]]:
    """Run IT and ST; returns the cases that did not pass and the output for the coder."""
    failing: list[str] = []
    texts: list[str] = []
    for step, wanted in ((SandboxStep.TEST_IT, it_ids), (SandboxStep.TEST_ST, st_ids)):
        if not wanted:
            continue
        result = run_step(ctx, step, _selected(ctx, wanted))
        if result.timed_out:
            # Spec 45 section 6: a step that ran out of time says nothing about the code; it is
            # a sandbox problem and is not given to the coder or the e2e writer.
            raise SandboxUnavailableError(
                f"the {step.value} step ran out of time after {result.seconds:.0f} s"
            )
        if result.clock is not None:
            stats.clock = result.clock
        by_tc = result.results_by_tc()
        stats.results.update({tc: str(by_tc.get(tc) or "not run") for tc in wanted})
        stats.failures = {
            **{tc: m for tc, m in stats.failures.items() if tc not in wanted},
            **_case_messages(result, wanted),
        }
        stats.details = {
            **{tc: d for tc, d in stats.details.items() if tc not in wanted},
            **_case_details(result),
        }
        # Spec 45 section 6: a skipped case is reported, it is not a failure for the coder.
        missing = [
            tc for tc in wanted if by_tc.get(tc) not in (TestResult.PASSED, TestResult.SKIPPED)
        ]
        if result.passed and not missing:
            line = f"{step.value} passed ({len(wanted)} cases)"
            ctx.team.emit(f"{ctx.team.run_id} system: {line}")
            ctx.team.log("system-passed", line)  # section 6.13: the proof stays with the run
            continue
        # spec 44 10.34: a step that did not pass and names no case (a suite that failed to load)
        # is a failure of its own
        failing += missing or [f"{step.value} step"]
        text = failure_text(result)
        if result.clock is not None:
            text = (
                f"The system under test ran with its clock started at {result.clock} (UTC), "
                "inside the project's working hours; do not change code for the time.\n" + text
            )
        ctx.team.log(f"system-{step.value}", text)
        if missing:
            ran = [tc for tc in missing if by_tc.get(tc)]
            idle = [tc for tc in missing if not by_tc.get(tc)]
            if ran:
                text += "\nCases failed: " + ", ".join(f"{tc} ({by_tc[tc]})" for tc in ran)
            if idle:
                text += f"\nCases that did not run: {', '.join(idle)}"
                if len(idle) * 2 >= len(wanted):
                    text += (
                        "\nHalf or more of the cases did not run at all: the system probably "
                        "did not start; fix the build or start error first."
                    )
        texts.append(text)
    return failing, texts


def _first_cases(
    ctx: ImplContext, target: _Target, it_ids: Sequence[str], st_ids: Sequence[str]
) -> str | None:
    """Section 6.2: run one or two cases of the cause; the output when the fix did not help.

    None when all of IT and ST must run: the cases pass, fail for another reason, or cannot run
    on their own.
    """
    if target.cause is None:
        return None
    cases = [tc for tc in target.cases if tc in it_ids or tc in st_ids][:FIRST_CASES]
    if not cases:
        return None
    step = SandboxStep.TEST_IT if cases[0] in it_ids else SandboxStep.TEST_ST
    result = ctx.sandbox.run(ctx.workspace, step, ctx.limits, cases=cases)
    if result.timed_out:
        return None
    messages = _case_messages(result, cases)
    same = [tc for tc in cases if tc in messages]
    if len(same) != len(cases) or any(
        signature(tc, messages[tc]) != target.cause.signature for tc in same
    ):
        return None
    text = failure_text(result)
    ctx.team.log(f"system-first-{step.value}", text)
    return (
        f"{', '.join(cases)} ran first and still fail for the same reason, so your last change "
        f"did not remove the cause:\n{text}"
    )


def _passing(ctx: ImplContext, stats: SystemStats, ut_ids: Sequence[str]) -> int:
    """The unit, IT and ST cases that pass in the latest results."""
    units = len(ut_ids) - len(_unit_red(ctx, ut_ids))
    return units + sum(1 for result in stats.results.values() if result == "passed")


def _design(ctx: ImplContext) -> list[str]:
    parts = list(ctx.decisions)
    parts += [f"{ref} {text}" for ref, text in sorted(ctx.design_lines.items())]
    return parts + [case_line(case) for _, case in sorted(ctx.cases.items())]


def _open_reviews(ctx: ImplContext, stats: SystemStats) -> _Reviews:
    """The reviews of the last resume, or new ones when the design or a checklist changed."""
    parts = [*_design(ctx), *(c.model_dump_json() for c in ctx.checklists)]
    key = hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]
    if stats.reviews.key != key:
        stats.reviews = _Reviews(key=key)
    ctx.disputes[:] = stats.reviews.disputes
    stats.reviews.disputes = ctx.disputes  # one list: the review that reads them clears it
    return stats.reviews


def _basis(ctx: ImplContext) -> str:
    """What the count of fixes without gain depends on: design, harness version and models."""
    parts = [harness_version(), *_design(ctx)]
    parts += [
        ctx.picker.model(role, upgraded)
        for role in (Role.CODER, Role.E2E_WRITER, Role.TEST_WRITER)
        for upgraded in (False, True)
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _checked(ctx: ImplContext, state: _SliceState) -> None:
    """IT and ST ran on the workspace as it is."""
    state.proven = True
    state.checked = snapshot(ctx.workspace, workspace_files(ctx.workspace))


def _start_gain(
    ctx: ImplContext, stats: SystemStats, state: _SliceState, ut_ids: Sequence[str]
) -> None:
    """The state the step starts from; a resume keeps the count unless its basis changed."""
    _checked(ctx, state)
    now, basis = _passing(ctx, stats, ut_ids), _basis(ctx)
    if basis != stats.basis or now > stats.best:
        stats.no_gain = 0
        if basis != stats.basis:
            stats.tried = {}
    stats.basis, stats.best = basis, now
    state.best = state.checked if state.compiles else None


def _count_gain(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    ut_ids: Sequence[str],
    counted: bool,
) -> None:
    """Section 6.3: keep the best state, and count a tested fix that brought no more cases."""
    if not state.tested:
        return
    now = _passing(ctx, stats, ut_ids)
    if state.proven and now >= stats.best and state.compiles:
        state.best = state.checked
    started = any(result != "not run" for result in stats.results.values())
    if now > stats.best:
        stats.best, stats.no_gain = now, 0
    elif counted and started:
        stats.no_gain += 1


def _unit_red(ctx: ImplContext, ut_ids: Sequence[str]) -> list[str]:
    """The unit cases that do not pass in the latest results (spec 44 10.13)."""
    return [tc for tc in ut_ids if ctx.results.get(tc, {}).get("result") != "passed"]


def _stop_if_asked(ctx: ImplContext, where: str) -> None:
    """A safe point of the system step: stop here when a person asked (spec 55 section 5)."""
    requested = take_stop(ctx.team.store, where)
    if requested:
        raise _Stop(requested)


def run_system(ctx: ImplContext, stats: SystemStats) -> list[str]:
    """Write the ST tests, run IT and ST, and let the coder fix failures; escalations or []."""
    team = ctx.team
    it_ids = level_ids(ctx, Level.IT)
    st_ids = level_ids(ctx, Level.ST) if ctx.frontend else []
    if not it_ids and not st_ids:
        return []
    ctx.ledger.at("system")
    ctx.ledger.cause = ""
    stats.questions = 0  # spec 44 10.12: the quota is per resume, not for the whole run
    ut_ids = sorted(
        tc
        for s in ctx.architecture.plan.slices
        for tc in s.test_ids
        if tc in ctx.cases and ctx.cases[tc].level is Level.UT
    )
    e2e_task = team.add_task("system tests (ST)", "e2e-writer") if st_ids else None
    run_task = team.add_task("integration and system tests", "coder")
    team.begin_round()
    state = _SliceState(before=snapshot(ctx.workspace, workspace_files(ctx.workspace)))
    untested = None if ctx.leftover else _untested(ctx)
    try:
        _stop_if_asked(ctx, "at the start of the system step")
        if e2e_task is not None:
            team.set_status(e2e_task, TaskStatus.IN_PROGRESS)
            _take_left_cases(ctx, st_ids)
            use_base_test(ctx)  # a suite written before support/base.ts existed is fixed here
            use_buffer_uploads(ctx)  # spec 44 10.38
            gap = provisioning_gap(
                route_table(ctx.workspace, ctx.profile, workspace_files(ctx.workspace)),
                account_names(ctx.workspace, workspace_files(ctx.workspace)),
            )
            if gap:  # spec 44 10.44: a design gap, settled by a DR before any test is written
                raise _Stop(f"system: design gap: {gap}")
            if _unnamed(ctx, [SMOKE_ID]) == []:  # the smoke case of the first path runs on
                st_ids = [*st_ids, SMOKE_ID]
            kept = _e2e_files(ctx)
            stale = _existing_route_problems(ctx)  # spec 44 10.44: the whole suite is checked
            if (
                kept
                and not stale
                and not _unnamed(ctx, st_ids)
                and not _holds_secret_token(ctx, kept)
            ):
                state.test_files = kept  # spec 44 10.13: a valid suite is not rewritten
            else:
                missing = [tc for tc in st_ids if _unnamed(ctx, [tc])]
                whole = stale or len(missing) in (0, len(st_ids)) or _holds_secret_token(ctx, kept)
                # early runs wrote the others: the writer gets only what is missing
                make = partial(early_e2e_brief, ctx, missing, _owners(ctx, missing))
                state.test_files = _write_e2e(ctx, stats, st_ids, stale, None if whole else make)
                st_ids = [tc for tc in st_ids if is_automatic(ctx, tc)]
            team.set_status(e2e_task, TaskStatus.DONE)
        write_missing_it(ctx, state, it_ids)
        state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
        team.set_status(run_task, TaskStatus.IN_PROGRESS)
        start = run_step(ctx, SandboxStep.TYPECHECK)
        broken = not start.passed and start.result_error is None
        state.compiles = not broken
        if ut_ids and not ctx.results:  # a DR that only adds ST cases built no slice (44 10.1)
            run_step(ctx, SandboxStep.TEST_UNIT)
        failing, feedback = _run(ctx, stats, it_ids, st_ids)
        _start_gain(ctx, stats, state, ut_ids)
        if broken:  # spec 44 10.26: the first feedback is the compile error
            feedback = [failure_text(start), *feedback]
        failing = [*_unit_red(ctx, ut_ids), *failing]
        feedback = [*_contract_problems(ctx), *feedback]  # spec 44 10.38
        if ctx.leftover:  # section 6.10: a killed run left more than its last answer
            untested = _leftover_change(ctx)
        if untested is not None and state.compiles:  # sections 6.8 and 6.10
            team.emit(f"{team.run_id} system: the change of the last stop is tested first")
            _leftover_tests(ctx, state)
            state.proven = state.tested = False
            failing, feedback = _prove(
                ctx,
                stats,
                state,
                untested,
                [],
                _Target("the change of the last stop", ()),
                failing,
                "",
                ut_ids,
                it_ids,
                st_ids,
            )
            _count_gain(ctx, stats, state, ut_ids, counted=False)
        (ctx.team.run_dir / LEFTOVER).unlink(missing_ok=True)  # tried
        attempt = 0
        reviews = _open_reviews(ctx, stats)
        rounds, sweeps = reviews.step, reviews.sweep
        owed = (
            not state.proven
        )  # spec 44 10.33: a fix that ended before IT and ST ran is asked again
        while True:
            while failing or owed:
                _stop_if_asked(ctx, f"in the system step, before fix {attempt + 1}")
                refusal = setup_refusal(stats.failures, st_ids)
                if refusal:  # spec 44 10.48: one refusal behind most ST failures
                    raise _Stop(f"system: design gap: {refusal}")
                if failing and stats.no_gain >= NO_GAIN_LIMIT:
                    total = len(ut_ids) + len(it_ids) + len(st_ids)
                    raise _Stop(
                        f"system: {stats.no_gain} fixes in a row without more passing cases "
                        f"({stats.best} of {total} pass); still failing: "
                        f"{', '.join(failing[:10])}"
                    )
                extra = 0 if state.compiles else COMPILE_EXTRA
                if attempt == ctx.max_attempts + extra:
                    raise _Stop(
                        f"system: {', '.join(failing[:10])} still fail after {attempt} attempts "
                        "of the coder"
                    )
                attempt += 1
                stats.fix_attempts = attempt
                counted = bool(failing)
                failing, feedback = _fix(
                    ctx, stats, state, failing, feedback, ut_ids, it_ids, st_ids
                )
                ctx.ledger.cause = ""
                owed = not state.proven
                _count_gain(ctx, stats, state, ut_ids, counted)
                if failing or owed:
                    ctx.ledger.refused(Role.CODER.value)
            left = [line for r in (rounds, sweeps) for line in _left_open(ctx, r)]
            if left:  # section 6.12: before a test or another review is paid for (6.13)
                failing, feedback = _fix(ctx, stats, state, [], left, ut_ids, it_ids, st_ids)
                ctx.ledger.cause = ""
                owed = not state.proven
            rounds.open, sweeps.open = [], []  # a stop in the call above keeps them
            if left:
                continue
            if reviews.access:  # spec 44 10.36: the fixed behaviour gets its IT tests
                lines, reviews.access = reviews.access, []
                if _access_tests(ctx, stats, state, lines):
                    failing, feedback = _run(ctx, stats, it_ids, st_ids)
                    _checked(ctx, state)
                    continue
            _write_owed_tests(ctx, stats, state)
            contract = _contract_problems(ctx)
            if contract:  # spec 44 10.38: no token claim the token does not carry, in any file
                failing, feedback, owed = [], contract, True
                continue
            if state.compiles:
                state.good = snapshot(ctx.workspace, workspace_files(ctx.workspace))
            _stop_if_asked(ctx, "in the system step, before its review")
            blockers = _review_system(ctx, stats, state, rounds)
            if not blockers:  # spec 44 10.31: the access code of finished slices is read too
                blockers = _review_system(ctx, stats, state, sweeps, sweep=True)
            if not blockers:
                break
            about = [line for line in blockers[1:] if _about_access(line)]
            reviews.access = about or reviews.access
            failing, feedback = _fix(ctx, stats, state, [], blockers, ut_ids, it_ids, st_ids)
            ctx.ledger.cause = ""
            owed = not state.proven
    except _Stop as stop:
        for line in cause_lines(stats.failures, limit=8):
            team.log("system-cause", line)
        return [str(stop) + _restored(ctx, state)]
    except SandboxUnavailableError as error:
        _restored(ctx, state)
        return [f"system: the sandbox was lost: {error}"]
    except Exception:
        _put_back(ctx, state.before)  # spec 44 10.35: a bug does not leave a half change
        raise
    team.set_status(run_task, TaskStatus.DONE)
    team.post(
        "coder",
        "team",
        MessageType.DONE,
        None,
        f"system: {len(it_ids)} IT and {len(st_ids)} ST case(s) pass after "
        f"{stats.fix_attempts} fix(es)",
    )
    team.emit(f"{team.run_id} system: IT and ST green")
    return []


OWED_ROUNDS = 2


def _write_owed_tests(ctx: ImplContext, stats: SystemStats, state: _SliceState) -> None:
    """The test writer writes the unit tests the kept fixes still need (spec 47 section 6.9)."""
    if not stats.uncovered:
        return
    for attempt in range(OWED_ROUNDS + 1):
        problems = _owed_problems(ctx, stats)
        if not problems:
            stats.uncovered = []
            _checked(ctx, state)
            if state.compiles:
                state.best = state.checked
            return
        if attempt == OWED_ROUNDS:
            break
        state.proven = False  # a stop takes these tests back until they pass
        plan = ctx.architecture.plan.slices
        asked: dict[str, list[str]] = {}
        for path in stats.uncovered:
            owner = next((s for s in plan if path in _traced(ctx, s)), plan[0])
            asked.setdefault(owner.id, []).append(path)
        for item in plan:
            if item.id not in asked:
                continue
            question = CoderQuestion(
                test_id=item.test_ids[0],
                question=(
                    f"These files of a fix have too few unit tests: {', '.join(asked[item.id])}. "
                    "Add unit tests for the uncovered paths of the code as it is, named after "
                    "the cases they belong to, and keep the existing tests.\n"
                    + cut("\n".join(problems), 3000)
                ),
            )
            files = list(hashes(ctx.workspace, _test_layer(ctx)))
            owner_state = _SliceState(before=state.before, test_files=files)
            try:
                _slice_answer(ctx, item, SliceStats(), owner_state, [question], counted=False)
            except _Stop:
                _keep_written_tests(ctx, stats, state, _owed_problems(ctx, stats))
                raise
        state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    _keep_written_tests(ctx, stats, state, problems)
    raise _Stop(f"system: unit tests are missing for {', '.join(stats.uncovered)}: {problems[0]}")


def _keep_written_tests(
    ctx: ImplContext, stats: SystemStats, state: _SliceState, problems: Sequence[str]
) -> None:
    """A stop keeps the unit tests written so far when they pass; the rest stays owed."""
    if problems and not _only_coverage(problems):
        return
    stats.uncovered = [p.split(": line coverage ")[0] for p in problems]
    _checked(ctx, state)
    if state.compiles:
        state.best = state.checked


def _owed_problems(ctx: ImplContext, stats: SystemStats) -> list[str]:
    for step in (SandboxStep.TYPECHECK, SandboxStep.LINT):
        result = run_step(ctx, step)
        if not result.passed:
            return [failure_text(result)]
    result = run_step(ctx, SandboxStep.COVERAGE)
    return check_coverage(ctx.profile, result, stats.uncovered, failure_text(result)).problems


def _contract_problems(ctx: ImplContext) -> list[str]:
    """Spec 44 10.38: the auth contract gate over every file of the workspace."""
    return check_auth_contract(ctx.workspace, ctx.profile, workspace_files(ctx.workspace)).problems


_AFTER_A_STOP = ("system-cause", "system-restore")


def _untested(ctx: ImplContext) -> CodeChanges | None:
    """The coder's last change when a stop took it back before a test judged it (section 6.8)."""
    folder = ctx.team.transcripts_dir
    paths = sorted(folder.iterdir(), key=lambda p: int(p.name.split("-")[0]), reverse=True)
    for path in paths:
        if path.stem.endswith(_AFTER_A_STOP):
            continue
        if not path.stem.endswith("-coder-files"):
            return None
        text = path.read_text(encoding="utf-8")
        if SECRET_TOKEN.search(text):
            return None
        try:
            return CodeChanges.model_validate_json(text)
        except ValueError:
            return None
    return None


def _leftover_change(ctx: ImplContext) -> CodeChanges:
    """The production files a killed run left, as one change (section 6.10)."""
    code = {p: t for p, t in ctx.leftover.items() if layer_of(ctx.profile, p) is not Layer.TEST}
    return CodeChanges(
        files=[FileWrite(path=p, content=t) for p, t in code.items() if t is not None],
        delete=[p for p, t in code.items() if t is None],
        note="Left by a run that was killed.",
    )


def _take_left_cases(ctx: ImplContext, st_ids: Sequence[str]) -> None:
    """Put in the end-to-end tests a killed run wrote for cases without a committed test, before
    the writer is asked for them again (section 6.20); the other files wait for `_prove`."""
    left = {
        p: t for p, t in ctx.leftover.items() if t and _under(ctx.profile.workspace.e2e_root, p)
    }
    missing = {tc for tc in st_ids if _unnamed(ctx, [tc])}
    held = [p for p, t in left.items() if missing & set(tc_ids_in(t))]
    if not held:
        return
    new = [p for p in left if not (ctx.workspace / p).is_file()]  # helpers they may import
    paths = sorted({*held, *new})
    _put_tests_back(ctx, left, paths)
    ctx.leftover = {p: t for p, t in ctx.leftover.items() if p not in paths}
    ctx.team.log("e2e-tests-found", "\n".join(paths))


def _leftover_tests(ctx: ImplContext, state: _SliceState) -> None:
    """Put in the test files a killed run left; `_prove` takes back those that lose a case."""
    left = {p: t for p, t in ctx.leftover.items() if layer_of(ctx.profile, p) is Layer.TEST}
    _put_tests_back(ctx, {p: t for p, t in left.items() if t is not None}, list(left))
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))


def _write_down(ctx: ImplContext, best: dict[str, str]) -> None:
    """Keep the production change a stop takes back, for `_untested` of the next resume."""
    now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    paths = [p for p in (*best, *now) if layer_of(ctx.profile, p) is not Layer.TEST]
    files = [
        FileWrite(path=p, content=now[p])
        for p in dict.fromkeys(paths)
        if p in now and now[p] != best.get(p)
    ]
    delete = [p for p in dict.fromkeys(paths) if p not in now]
    if files or delete:
        change = CodeChanges(files=files, delete=delete, note="Stopped before a test judged it.")
        ctx.team.log("coder-files", change.model_dump_json(indent=2))


def _put_back(ctx: ImplContext, files: dict[str, str]) -> None:
    """Make the workspace hold exactly these files (spec 44 10.34)."""
    for rel in workspace_files(ctx.workspace):
        if rel not in files:
            (ctx.workspace / rel).unlink()
    for rel, text in files.items():
        path = ctx.workspace / rel
        if not path.is_file() or path.read_text(encoding="utf-8", errors="replace") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")


def _restored(ctx: ImplContext, state: _SliceState) -> str:
    """A stop leaves the best state that IT and ST ran on (spec 47 section 6.3), and code that
    compiles (spec 44 10.34); returns a note for the stop reason."""
    if state.best is not None:
        if not state.proven:
            if not state.tested:
                _write_down(ctx, state.best)
            _put_back(ctx, state.best)
            ctx.team.log("system-restore", "the last change was not proven; the best state is back")
        return ""
    if state.good is None:
        return ""
    try:
        if run_step(ctx, SandboxStep.TYPECHECK).passed:
            return ""
    except SandboxUnavailableError:
        return ""
    _put_back(ctx, state.good)
    ctx.team.log("system-restore", "the workspace did not compile; the last green copy is back")
    return " (the workspace did not compile, so the last green copy was put back)"


_ACCESS_NAME = re.compile(r"auth|guard|role|permission|access", re.IGNORECASE)


def access_files(ctx: ImplContext) -> list[str]:
    """Spec 44 10.31: the production files that decide who may do what."""
    return [
        p
        for p in workspace_files(ctx.workspace)
        if layer_of(ctx.profile, p) is not Layer.TEST
        and (layer_of(ctx.profile, p) is Layer.INTERFACE or _ACCESS_NAME.search(p))
        and not _under(ctx.profile.workspace.frontend_root, p)
        and not is_junk(p)
    ]


# Characters of the difference a review of the system step reads (spec 47 section 6.12).
SYSTEM_DIFF_CHARS = 120_000


def _hashed(ctx: ImplContext) -> dict[str, str]:
    return hashes(ctx.workspace, workspace_files(ctx.workspace))


def _left_open(ctx: ImplContext, rounds: _Rounds) -> list[str]:
    """The blockers nobody answered: the file is as it was and nothing disputes them. Once."""
    disputed = {(d.checklist_id, d.path) for d in ctx.disputes}
    now = _hashed(ctx) if rounds.open else {}
    lines = [
        line
        for (check, path), line in rounds.open
        if path is not None
        and (check, path) not in disputed
        and now.get(path) == rounds.seen.get(path)
    ]
    if not lines:
        return []
    return [
        "These blocking findings of the reviewer are still open: the file did not change and you "
        "did not dispute them. Fix each one, ask about the test that stands in the way, or list "
        "it in `disputes` with the file and line that show it is wrong (also when you fixed it in "
        "another file):",
        *lines,
    ]


def _step_diff(
    ctx: ImplContext, before: dict[str, str], now: dict[str, str]
) -> tuple[str, list[str]]:
    """What the step changed, production files first (spec 47 section 6.11)."""

    def part(files: dict[str, str], tests: bool) -> dict[str, str]:
        return {p: t for p, t in files.items() if (layer_of(ctx.profile, p) is Layer.TEST) is tests}

    code, paths = diff_text(part(before, False), part(now, False), SYSTEM_DIFF_CHARS)
    room = max(SYSTEM_DIFF_CHARS - len(code), 0)
    tests, test_paths = diff_text(part(before, True), part(now, True), room)
    return code + tests, [*paths, *test_paths]


def _review_system(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    rounds: _Rounds,
    sweep: bool = False,
) -> list[str]:
    """Review what the system step changed (or sweep the access code); blockers, [] when clean."""
    team = ctx.team
    now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    base = {} if sweep else (ctx.review_base or state.before)
    held = {path for _, path in rounds.previous}
    again = bool(rounds.seen) and None not in held  # a finding without a file: all is read again
    seen = _hashed(ctx)
    changed = {p for p in {*base, *now} if seen.get(p) != rounds.seen.get(p)}
    if sweep:
        keep = set(access_files(ctx))
        if again:  # with every finding's file changed, the review of the step has read them
            keep = keep & (held | changed) if keep & (held - changed) else set()
        shown = {p: t for p, t in now.items() if p in keep}
    else:
        shown = now
        if again:  # section 6.12: what was read and did not change is not read again
            keep = {p for p in {*base, *now} if p in changed or p in held}
            base = {p: t for p, t in base.items() if p in keep}
            shown = {p: t for p, t in now.items() if p in keep}
    diff, paths = _step_diff(ctx, base, shown)
    if not any(layer_of(ctx.profile, p) is not Layer.TEST for p in paths):
        return []
    if again:
        diff += "(the other changed files were reviewed before and are the same since)\n"
    round_no = len(rounds.counts) + 1
    plan = ctx.architecture.plan.slices
    pseudo = Slice(
        id="SL-99",
        title="Access sweep" if sweep else "System step (IT and ST fixes)",
        design_refs=list(dict.fromkeys(ref for s in plan for ref in s.design_refs)),
    )
    system = reviewer_system(ctx.checklists, ctx.language)
    review = _review(ctx, pseudo, system, diff, [])
    team.log("system-review", review.model_dump_json(indent=2))
    issues, notes = normalise(review, ctx.checklists, ctx.profile, paths)
    if sweep:  # the first sweep keeps every blocker (section 6.13), a later one what is security
        first = not rounds.seen
        other = [i for i in issues if not _security(i)]
        kept = [i for i in other if first and i.severity == "blocking"]
        if not first:
            stats.advise([issue_line(i) for i in other if i.severity == "blocking"])
        notes += [f"[{i.checklist_id}] dropped (access sweep)" for i in other if i not in kept]
        issues = [i for i in issues if _security(i) or i in kept]
    settled = settle(
        issues, ctx.checklists, first=round_no == 1, previous=rounds.previous, changed=changed
    )
    for note in [*notes, *settled.notes]:
        team.log("review-note", note)
    stats.advise([issue_line(i) for i in settled.advisories])
    rounds.seen = seen
    rounds.open = [(key_of(i), issue_line(i)) for i in settled.blockers]
    if not settled.blockers:
        rounds.previous = frozenset()
        team.post("reviewer", "team", MessageType.DONE, None, "system: no blockers")
        return []
    lines = [issue_line(i) for i in settled.blockers]
    rounds.counts.append(len(lines))
    reason = stalled(rounds.counts, round_no > 1 and settled.keys == rounds.previous)
    if reason is None and round_no == MAX_REVIEW_ROUNDS:
        reason = f"blockers remain after {MAX_REVIEW_ROUNDS} reviews"
    if reason is not None:
        raise _Stop(f"system: {reason}: " + "; ".join(lines[:5]))
    rounds.previous = settled.keys
    team.post("reviewer", "coder", MessageType.FEEDBACK, None, cut("; ".join(lines), 2000))
    note = ""
    if any(_about_access(line) for line in lines):
        note = (
            " For each change of who may do what, ask the test writer (a coder question) for an "
            "IT case that shows it, for example that the forbidden role gets 403."
        )
    return ["The reviewer found these blocking issues; change the code:" + note, *lines]


_ABOUT_ACCESS = re.compile(
    r"role|permission|access|guard|authori[sz]|authenticat|privilege|admin|forbid|"
    r"権限|ロール|認可|認証|役割",
    re.IGNORECASE,
)


def _about_access(line: str) -> bool:
    """True when the text of a finding is about rights; its path (`src/access/`) says nothing."""
    return _ABOUT_ACCESS.search(line.partition(": ")[2]) is not None


def _access_tests(
    ctx: ImplContext, stats: SystemStats, state: _SliceState, lines: Sequence[str]
) -> bool:
    """Spec 44 10.36: the test writer adds IT tests for the access behaviour just fixed."""
    held: dict[str, str] = {}
    for path in sorted(_test_layer(ctx)):
        text = (ctx.workspace / path).read_text(encoding="utf-8", errors="replace")
        for tc in tc_ids_in(text):
            held.setdefault(tc, path)
    candidates = [tc for tc in level_ids(ctx, Level.IT) if tc in held]
    if not candidates:
        return False

    def about(tc: str) -> int:
        case = ctx.cases[tc]
        return len(_ABOUT_ACCESS.findall(" ".join([case.input, case.expected, *case.steps])))

    chosen = max(candidates, key=lambda tc: (about(tc), -candidates.index(tc)))
    question = CoderQuestion(
        test_id=chosen,
        question=(
            "The reviewer found these blocking issues about who may do what, and the code was "
            "changed to fix them:\n"
            + cut("\n".join(f"- {line}" for line in lines), 2500)
            + "\nExtend the IT tests of this case with tests, each named after it, that show "
            "every fixed behaviour with a real request: the forbidden role gets 403, the allowed "
            "role succeeds, a role the design does not name gets 403. Do not change what the "
            "case already checks."
        ),
    )
    owners = _owners(ctx, [chosen])
    if not owners:
        return False
    before = dict(state.test_hashes)
    owner = _SliceState(before=state.before, test_files=list(before))
    _slice_answer(ctx, owners[0], SliceStats(), owner, [question], counted=False)
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    return state.test_hashes != before


def _security(issue: Any) -> bool:
    """A security check, or a blocker whose text is about who may do what (spec 44 10.33)."""
    if str(issue.checklist_id).startswith("SEC-"):
        return True
    text = f"{issue.message} {issue.action_required or ''}"
    return issue.severity == "blocking" and _ABOUT_ACCESS.search(text) is not None


def _refuse_same_failure(ctx: ImplContext, state: _SliceState, result: SandboxResult) -> None:
    """Stop when the test writer already answered this very failure (spec 47 section 6.10)."""
    text = re.sub(r"\d+", "#", f"{result.stdout}\n{result.stderr}")
    if text in state.asked_fixes:
        named = ", ".join(sorted(_failing_files(ctx, f"{result.stdout}\n{result.stderr}")))
        raise _Stop(
            f"system: the test writer did not reach a passing {result.step.value} of {named}; "
            "its correction left the same failure"
        )
    state.asked_fixes.add(text)


def _fix_test_types(
    ctx: ImplContext, stats: SystemStats, state: _SliceState, result: SandboxResult
) -> bool:
    """Ask the test writer to correct the test files a type check or lint names (10.15)."""
    named = _failing_files(ctx, f"{result.stdout}\n{result.stderr}")
    for item in ctx.architecture.plan.slices:
        for path in sorted(named):
            text = (ctx.workspace / path).read_text(encoding="utf-8", errors="replace")
            ids = [tc for tc in item.test_ids if tc in set(tc_ids_in(text))]
            if not ids:
                continue
            asked = CoderQuestion(
                test_id=ids[0],
                question=(
                    f"The {result.step.value} step fails inside the test files, not in the "
                    "code. Correct them so they compile and lint against the code as it is "
                    f"(do not change what they check):\n{cut(failure_text(result), 3000)}"
                ),
            )
            before = dict(state.test_hashes)
            owner = _SliceState(before=state.before, test_files=list(before))
            _slice_answer(ctx, item, SliceStats(), owner, [asked], counted=False)
            state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
            return state.test_hashes != before
    return False


def _failure_key(
    stats: SystemStats, state: _SliceState, failing: Sequence[str], feedback: Sequence[str]
) -> tuple[Any, ...]:
    """What the coder is asked to fix now (spec 72 section 3): the build error, the failing cases
    with the causes of their messages, or the review's findings; values replaced."""
    if not state.compiles:
        return ("build", frozenset(normalised(line) for line in feedback))
    if failing:
        messages = {tc: stats.failures.get(tc, NO_MESSAGE) for tc in failing}
        causes = frozenset(c.signature for c in group_causes(messages))
        return ("cases", frozenset(failing), causes)
    return ("review", frozenset(normalised(line) for line in feedback))


def _fix(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    failing: list[str],
    feedback: list[str],
    ut_ids: Sequence[str],
    it_ids: Sequence[str],
    st_ids: Sequence[str],
) -> tuple[list[str], list[str]]:
    """One attempt of the coder; returns the cases still failing and the next feedback."""
    team = ctx.team
    state.coder_failures.append(_failure_key(stats, state, failing, feedback))
    upgraded = upgrade_due(
        stats.fix_attempts,
        state.coder_failures,
        on_change=ctx.upgrade_on_change,
        upgraded="coder" in stats.upgraded,
    )
    if upgraded and "coder" not in stats.upgraded:
        stats.upgraded.append("coder")
        team.emit(f"{team.run_id} system: coder moved to the strong tier")
    elif not upgraded and ctx.upgrade_on_change and stats.fix_attempts > UPGRADE_AFTER:
        team.log("coder-stays", f"system: fix {stats.fix_attempts} after the same failure twice")
    state.proven = state.tested = False
    feedback = _remember(state, feedback)
    red_before = set(_unit_red(ctx, ut_ids))
    unit_output = (
        cut(failure_text(run_step(ctx, SandboxStep.TEST_UNIT)), 3000) if red_before else ""
    )
    target = _target(ctx, stats, failing)
    ctx.ledger.cause = target.key if state.compiles else "the code does not compile"
    if not state.compiles:  # spec 44 10.27: the build first, with the files the errors name
        make = partial(compile_brief, ctx, feedback)
    else:
        reported = ""
        stats.tried[target.key] = stats.tried.get(target.key, 0) + 1
        if ctx.frontend:
            old = snapshot(ctx.workspace, _e2e_files(ctx))
            broke = ""
            for last in (False, True):  # a correction that broke a passing case comes back once
                had = _passed(stats)
                args = (ctx, stats, state, target, st_ids, feedback, broke)
                reported = _review_e2e(*args)
                if snapshot(ctx.workspace, _e2e_files(ctx)) == old:
                    break
                still, texts, broke = _try_tests(ctx, stats, state, old, ut_ids, it_ids, st_ids)
                if broke:
                    ctx.ledger.refused(Role.E2E_WRITER.value)
                    if last:
                        reported += " (its change broke a passing case and was undone)"
                    continue
                named = [tc for tc in still if tc in tc_ids_in(reported)]
                failing = [*_unit_red(ctx, ut_ids), *still]
                if not still or (_passed(stats) > had and not named):
                    state.proven = state.tested = True
                    return failing, texts
                state.proven = False  # what the coder changes now has not run yet
                feedback = texts or feedback
                target = (
                    _Target(f"app: {', '.join(named[:3])}", tuple(named[:REPORTED_CASES]))
                    if named
                    else _target(ctx, stats, failing)
                )
                break
        if reported:  # spec 44 10.38: the writer's diagnosis of the app is read by the coder
            feedback = [f"The e2e writer reports about the app: {reported}", *feedback]
        digest = stats.digest(target.shown)
        if target.cases and not digest:
            digest = ["(the report holds no message for these cases)"]
        if target.cause:  # the digest has the messages; the end of the output is enough
            feedback = [cut(f, FEEDBACK_CHARS) for f in feedback]
        make = partial(system_brief, ctx, target, unit_output, feedback, digest)
    history = history_block(ctx, state.before)

    def ask(llm: LLM, brief: str) -> LLMResult[CodeChanges]:
        text = f"{brief}\n\n{history}" if history else brief
        return write_code_with(ctx, tuple(feedback), llm, text)

    pick = None
    if state.compiles:  # a build error names its files itself
        errors = [*feedback[1:], *digest, *feedback[:1]]  # the end is kept: the report
        pick = partial(pick_brief, ctx, "a fix of the system step", target.shown, errors)
    changes, problems = _call_with_files(ctx, Role.CODER, upgraded, make, ask, pick=pick)
    if changes is None:
        return failing, [unread(ctx, Role.CODER)]
    team.log("coder-files", changes.model_dump_json(indent=2))
    return _prove(
        ctx, stats, state, changes, problems, target, failing, unit_output, ut_ids, it_ids, st_ids
    )


def _prove(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    changes: CodeChanges,
    problems: list[str],
    target: _Target,
    failing: list[str],
    unit_output: str,
    ut_ids: Sequence[str],
    it_ids: Sequence[str],
    st_ids: Sequence[str],
) -> tuple[list[str], list[str]]:
    """Apply the coder's change and judge it: type check, lint, unit tests, gates, IT and ST."""
    team = ctx.team
    prior, prior_failures = dict(stats.results), dict(stats.failures)
    red_before = set(_unit_red(ctx, ut_ids))
    before = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    refused = answer_problems(ctx, changes)
    problems = problems or refused
    if not problems:
        _, problems = _apply(ctx, CODER, changes)
    ctx.disputes += changes.disputes
    answer = ""
    if changes.questions:
        units = [] if failing else ut_ids  # nothing fails: the coder works on a review
        tests = dict(state.test_hashes)
        try:
            answer = _answer(ctx, stats, state, changes.questions, st_ids, [*it_ids, *units])
            if state.test_hashes != tests:  # a corrected case is red until the code follows
                red_before |= {q.test_id for q in changes.questions if q.test_id in units}
        except (_Stop, LLMError) as error:  # section 6.8: the change is paid for, test it first
            answer = f"Your questions could not be asked: {error}"
    extra = [answer] if answer else []
    if problems:
        team.post("sandbox", "coder", MessageType.FEEDBACK, None, "system: " + "; ".join(problems))
        return failing, [*problems, *extra]
    red_now: list[str] = []
    for step in GREEN_STEPS:
        result = run_step(ctx, step)
        if (
            not result.passed
            and step in (SandboxStep.TYPECHECK, SandboxStep.LINT)
            and state.test_fixes < MAX_TEST_FIXES
            and _only_in_tests(ctx, result)
        ):
            _refuse_same_failure(ctx, state, result)
            state.test_fixes += 1  # spec 44 10.15: the test writer corrects its own files
            try:
                corrected = _fix_test_types(ctx, stats, state, result)
            except (_Stop, LLMError):  # the next call of a model stops the step
                corrected = False
            if corrected:
                result = run_step(ctx, step)
        if step is SandboxStep.TEST_UNIT:
            by_tc = result.results_by_tc()
            red_now = [tc for tc in ut_ids if by_tc.get(tc) is not TestResult.PASSED]
            worse = [tc for tc in red_now if tc not in red_before]
            if (not result.passed and not red_now) or worse:
                # spec 44 10.12: a fix that breaks a unit test that passed is not kept
                team.log("green-run", failure_text(result))
                notes = [failure_text(result)] if not worse else []
                notes += [f"{tc} did not pass ({by_tc.get(tc) or 'not run'})" for tc in worse]
                state.undone = _production_diff(ctx, before, UNDONE_CHARS)
                if _undo(ctx, before):
                    notes.append(
                        "Your change was undone because it broke unit tests; make it again "
                        "without breaking them."
                    )
                return failing, [*notes, *extra]
            continue
        if step is SandboxStep.TYPECHECK and result.passed:
            state.compiles = True
        if not result.passed:
            team.log("green-run", failure_text(result))
            notes = [failure_text(result)]
            if (
                step is SandboxStep.TYPECHECK
                and state.compiles
                and not _only_in_tests(ctx, result)
                and _undo_noting(ctx, state, before)
            ):
                # spec 44 10.26: the workspace stays compilable between attempts
                notes.append(
                    "Your change was undone because the code no longer compiles; make it "
                    "again so that it compiles."
                )
            return failing, [*notes, *extra]
    owed: list[str] = []
    if not red_now:  # the coverage gate needs a passing unit run (10.13)
        gates = _gates(ctx, state)
        if not gates.passed:
            stats.gate_failures += 1
            team.log("code-gates", "\n".join(gates.problems))
        if _only_coverage(gates.problems):  # section 6.9: IT and ST judge the change all the same
            owed = [p.split(": line coverage ")[0] for p in gates.problems]
        elif not gates.passed:
            return failing, [
                "The unit tests pass, but the code gates failed:",
                *gates.problems,
                *extra,
            ]
        stats.advise(gates.advisories)
    state.tested = True
    unhelped = _first_cases(ctx, target, it_ids, st_ids)
    if unhelped is not None:
        return failing, [unhelped, *extra]
    still, texts = _run(ctx, stats, it_ids, st_ids)
    state.proven = True
    regressed = [
        tc
        for tc in (*it_ids, *st_ids)
        if prior.get(tc) == "passed" and stats.results.get(tc) != "passed"
    ]
    if regressed:  # spec 44 10.29: a fix may not break an IT or ST case that passed
        team.log("system-regression", ", ".join(regressed))
        # what the first cases did not show may come from an earlier fix: back to the last full run
        base = state.checked or before
        held = _undo_tests(ctx, state, base, regressed)
        if _undo_noting(ctx, state, base) or held:
            stats.results.update({tc: prior[tc] for tc in (*it_ids, *st_ids) if tc in prior})
            stats.failures = prior_failures
            return failing, [
                f"Your change was undone because {', '.join(regressed)} passed before it and "
                "fail with it; make it again without breaking them.",
                *extra,
            ]
    _checked(ctx, state)
    stats.uncovered = sorted({*stats.uncovered, *owed})
    still = [*red_now, *still]
    if not texts and red_now:  # spec 44 10.35: IT and ST are green, the unit tests are not
        texts = [
            unit_output or "The unit tests still fail: " + ", ".join(red_now),
        ]
    if still:
        team.post("sandbox", "coder", MessageType.FEEDBACK, None, f"system: {cut(texts[0], 500)}")
    return still, [*texts, *extra]


def _undo_tests(
    ctx: ImplContext, state: _SliceState, base: dict[str, str], lost: Sequence[str]
) -> bool:
    """Put back the changed test files that hold a case which passed before (section 6.7)."""
    paths = [
        p
        for p in _test_layer(ctx)
        if p in base and _text(ctx, p) != base[p] and set(tc_ids_in(_text(ctx, p))) & set(lost)
    ]
    _put_tests_back(ctx, base, paths)
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    return bool(paths)


def _undo_noting(ctx: ImplContext, state: _SliceState, before: dict[str, str]) -> bool:
    state.undone = _production_diff(ctx, before, UNDONE_CHARS)
    return _undo(ctx, before)


def _undo(ctx: ImplContext, before: dict[str, str]) -> bool:
    """Put the production files back as they were before the coder's change (spec 44 10.12).

    Test files stay as they are: the test writer's answer of the same attempt is kept.
    """
    restored = False
    for rel in workspace_files(ctx.workspace):
        if rel not in before and layer_of(ctx.profile, rel) is not Layer.TEST:
            (ctx.workspace / rel).unlink()
            restored = True
    for rel, text in before.items():
        if layer_of(ctx.profile, rel) is Layer.TEST:
            continue
        path = ctx.workspace / rel
        if not path.is_file() or path.read_text(encoding="utf-8", errors="replace") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            restored = True
    return restored


def system_stats_from(data: dict[str, Any] | None) -> SystemStats:
    """The stats of a checkpoint; a field of an older harness is left out."""
    known = {f.name for f in fields(SystemStats)} - {"reviews"}
    stats = SystemStats(**{k: v for k, v in (data or {}).items() if k in known})
    stats.reviews = _Reviews.from_dict((data or {}).get("reviews", {}))
    return stats


__all__ = [
    "_owners",
    "SystemStats",
    "e2e_brief",
    "level_ids",
    "run_system",
    "system_brief",
    "system_stats_from",
]
