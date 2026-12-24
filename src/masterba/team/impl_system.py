"""The system step of the implementation team, after the last slice (spec 44 section 4.6).

Every slice is green. The end-to-end writer writes Playwright tests for the ST cases, then the
sandbox runs the integration tests (IT) against a throwaway PostgreSQL and the system tests (ST)
against the started system. Failures go to the coder, whose fixes must keep the unit tests green
and pass the code gates before IT and ST run again.
"""

import hashlib
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from functools import partial
from pathlib import PurePosixPath
from typing import Any

from masterba.impl.agents import (
    CoderQuestion,
    FileChanges,
    answer_questions,
    write_code,
    write_e2e_tests,
)
from masterba.impl.causes import Cause, cause_lines, group_causes, signature
from masterba.impl.code_gates import check_auth_contract, hashes, snapshot
from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.e2e_routes import app_routes, route_problems, route_table
from masterba.impl.paths import is_junk, layer_of
from masterba.impl.review import (
    MAX_REVIEW_ROUNDS,
    diff_text,
    issue_line,
    normalise,
    reviewer_system,
    settle,
    stalled,
)
from masterba.impl.sandbox import SandboxResult, SandboxStep, cut, tc_ids_in
from masterba.impl.test_accounts import account_names, provisioning_gap, setup_refusal
from masterba.impl.tiers import UPGRADE_AFTER, Role
from masterba.impl.version import harness_version
from masterba.impl.workspace import (
    CODER,
    SECRET_TOKEN,
    change_problems,
    files_view,
    workspace_files,
)
from masterba.impl.workspace import Role as WriteRole
from masterba.models import Layer, Slice
from masterba.models.enums import Level, TestResult
from masterba.team.impl_loop import (
    GREEN_STEPS,
    MAX_ADVISORIES,
    MAX_QUESTIONS,
    MAX_TEST_FIXES,
    ImplContext,
    SliceStats,
    _apply,
    _call,
    _case_line,
    _context_files,
    _contexts_of,
    _failing_files,
    _gates,
    _only_in_tests,
    _review,
    _SliceState,
    _Stop,
    _test_layer,
    dangling_deletes,
    decision_lines,
    failure_text,
    named_files,
    review_rules,
    run_step,
    shrunk_rewrites,
)
from masterba.team.impl_loop import (
    _answer as _slice_answer,
)
from masterba.team.models import MessageType, TaskStatus

E2E_WRITER = WriteRole("e2e-writer", tests_only=True)
BASIC_PREFIX = "DOC-BASIC_DESIGN-"
E2E_SUFFIX = ".e2e.ts"
# Slices whose failing cases one fix attempt names (spec 44 10.13).
SYSTEM_FOCUS = 2
# Attempts beyond the limit while the code does not compile (spec 44 10.27).
COMPILE_EXTRA = 2
# Production characters one context may take of the system brief (spec 44 10.16).
CONTEXT_BUDGET = 40_000
# Production characters one of the other contexts may take (spec 44 10.18).
OTHER_BUDGET = 15_000
# The head of a failing case's message that the digest keeps (spec 44 10.37).
CASE_DIGEST_CHARS = 700
# The names an end-to-end test may read from the environment: `process.env.NAME`.
_ENV_READ = re.compile(
    r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)|process\.env\[['\"]([^'\"]+)['\"]\]"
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
    # The UTC time the last IT or ST step's clock started at, when it was moved (spec 45 s. 6).
    clock: str | None = None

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
            "results": dict(self.results),
            "advisories": list(self.advisories),
            "clock": self.clock,
        }

    def digest(self, ids: Sequence[str]) -> list[str]:
        """One line per failed case of `ids`: its id and the head of the runner's message."""
        return [f"{tc}: {self.failures[tc]}" for tc in ids if tc in self.failures]

    def advise(self, lines: Sequence[str]) -> None:
        for line in lines:
            if line not in self.advisories and len(self.advisories) < MAX_ADVISORIES:
                self.advisories.append(line)


def level_ids(ctx: ImplContext, level: Level) -> list[str]:
    return sorted(tc for tc, case in ctx.cases.items() if case.level is level)


def _under(root: str, path: str) -> bool:
    return path.startswith(root.rstrip("/") + "/")


def _e2e_files(ctx: ImplContext) -> list[str]:
    root = ctx.profile.workspace.e2e_root
    return [p for p in workspace_files(ctx.workspace) if _under(root, p)]


def _frontend_files(ctx: ImplContext) -> list[str]:
    root = ctx.profile.workspace.frontend_root
    return [
        p
        for p in workspace_files(ctx.workspace)
        if _under(root, p) and layer_of(ctx.profile, p) is not Layer.TEST
    ]


API_COUNTERPARTS = 6
_REQUEST_PATH = re.compile(r"""["'`](/[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-:]+)*)""")
_CLIENT_NAME = re.compile(r"api|client|auth|login", re.IGNORECASE)


def _quoted(text: str, word: str) -> bool:
    return f"'{word}" in text or f'"{word}' in text


def api_counterparts(ctx: ImplContext, feedback: Sequence[str]) -> list[str]:
    """Spec 44 10.30: backend files that serve the requests the screen code makes."""
    front = _frontend_files(ctx)
    named = set(named_files(ctx, feedback))
    paths: list[tuple[str, str]] = []
    for rel in front:
        if rel not in named and not _CLIENT_NAME.search(rel):
            continue
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        for hit in _REQUEST_PATH.findall(text):
            parts = [x for x in hit.split("/") if x and not x.startswith(":")]
            if parts:
                paths.append((parts[0], parts[-1]))
    if not paths:
        return []
    found: list[str] = []
    for rel in workspace_files(ctx.workspace):
        if rel in front or layer_of(ctx.profile, rel) is not Layer.INTERFACE:
            continue
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        if any(_quoted(text, first) and _quoted(text, last) for first, last in paths):
            found.append(rel)
    return found[:API_COUNTERPARTS]


def _screens(ctx: ImplContext) -> list[str]:
    return [line for ref, line in ctx.design_lines.items() if ref.startswith(BASIC_PREFIX)]


def _view(ctx: ImplContext, title: str, cases: Sequence[str], design: Sequence[str]) -> list[str]:
    lines = [title, "", "<test_cases>"]
    lines += [_case_line(ctx.cases[tc]) for tc in cases if tc in ctx.cases]
    lines += ["</test_cases>", "", "<design>", *design, "</design>", ""]
    lines += decision_lines(ctx)
    lines += ["## Stack conventions", "", ctx.conventions, ""]
    lines += ["## Workspace files", "", *workspace_files(ctx.workspace), ""]
    return lines


def e2e_brief(ctx: ImplContext, extra: Sequence[str] = ()) -> str:
    """What the end-to-end writer sees: the ST cases, the screens and the frontend."""
    lines = _view(ctx, "## System test cases (ST)", level_ids(ctx, Level.ST), _screens(ctx))
    routes = route_table(ctx.workspace, ctx.profile, workspace_files(ctx.workspace))
    if routes:  # spec 44 10.43: the routes and roles the test may call, from the code itself
        lines += [
            "## Routes of the application",
            "",
            "A test calls only these routes and signs in with an account whose role the route "
            "names.",
            "",
            *routes,
            "",
        ]
        keys = account_names(ctx.workspace, workspace_files(ctx.workspace))
        if keys:  # spec 44 10.44: accounts of other roles, read from the environment
            lines += [
                "Accounts of other roles are read from the environment: "
                f"{', '.join(keys)} (generated for each run; the application seeds them).",
                "",
            ]
    config = [
        p for p in workspace_files(ctx.workspace) if p.startswith("e2e/") and "/" not in p[4:]
    ]
    shown = [*_e2e_files(ctx), *config, *extra, *_frontend_files(ctx)]
    lines += ["## File contents", "", files_view(ctx.workspace, shown)]
    return "\n".join(lines)


def _reached(ctx: ImplContext, verified: set[str]) -> set[str]:
    """The design items that realize or refine what a case verifies, up to three links away."""
    found = set(verified)
    for _ in range(3):
        more = {item for item, refs in ctx.links.items() if set(refs) & found} - found
        if not more:
            break
        found |= more
    return found


def _owners(ctx: ImplContext, failing: Sequence[str]) -> list[Slice]:
    """The slices of the failing cases: by test id, else through the trace links (10.18)."""
    verified = {v for tc in failing if tc in ctx.cases for v in ctx.cases[tc].verifies}
    reached = _reached(ctx, verified)
    out: list[Slice] = []
    for s in ctx.architecture.plan.slices:
        if set(s.test_ids) & set(failing) or reached & set(s.design_refs):
            out.append(s)
            continue
        texts = [ctx.design_lines.get(ref, "") for ref in s.design_refs]
        if any(v in t for v in verified for t in texts):
            out.append(s)
    return out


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


# Cases of one cause that a brief shows in full (spec 47 section 6.1); the rest by id.
SHOWN_CASES = 3
# Cases of a cause that run before the whole of IT and ST (section 6.2).
FIRST_CASES = 2
# Fixes in a row without more passing cases that end the step (section 6.3).
NO_GAIN_LIMIT = 2


@dataclass(frozen=True)
class _Target:
    """What one fix is about: a cause and the cases it explains, or cases with no message."""

    key: str
    cases: tuple[str, ...]
    cause: Cause | None = None

    @property
    def shown(self) -> tuple[str, ...]:
        return self.cases[:SHOWN_CASES] if self.cause else self.cases

    def note(self) -> str:
        if self.cause is None:
            return ""
        rest = self.cases[SHOWN_CASES:]
        text = f"One cause explains {len(self.cases)} failing case(s): {self.cause.example}"
        if self.cause.signature.step == "setup":
            text += "\nIt fails while the test prepares its data, before the case itself."
        if rest:
            text += f"\nThe same cause fails these cases, not shown here: {', '.join(rest)}"
        return text


def _target(ctx: ImplContext, stats: SystemStats, failing: Sequence[str]) -> _Target:
    """The cause tried the fewest times, then the one with the most cases (section 6.1)."""
    known = {tc: stats.failures[tc] for tc in failing if tc in stats.failures}
    targets = [_Target(c.key, c.cases, c) for c in group_causes(known)]
    for group in _groups(ctx, [tc for tc in failing if tc not in known]):
        targets.append(_Target(f"cases {', '.join(group[:3])}", tuple(group)))
    if not targets:
        return _Target("review", ())
    return min(targets, key=lambda t: stats.tried.get(t.key, 0))  # a tie keeps the order


def _ranked_owners(ctx: ImplContext, cases: Sequence[str]) -> list[Slice]:
    """The slices that own most of the cases first; a tie keeps the plan order."""
    plan = ctx.architecture.plan.slices
    score = {s.id: 0 for s in plan}
    for tc in cases:
        for s in _owners(ctx, [tc]):
            score[s.id] += 1
    return sorted((s for s in plan if score[s.id]), key=lambda s: -score[s.id])


HISTORY_CHARS = 4000


def history_block(ctx: ImplContext, before: dict[str, str]) -> str:
    """Spec 44 10.28: what the system step has changed so far in production files."""
    now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    keep = {
        p
        for p in set(before) | set(now)
        if before.get(p) != now.get(p) and layer_of(ctx.profile, p) is not Layer.TEST
    }
    if not keep:
        return ""
    diff, _ = diff_text(
        {p: before[p] for p in keep if p in before},
        {p: now[p] for p in keep if p in now},
        HISTORY_CHARS,
    )
    return "\n".join(
        [
            "## What this step has changed so far",
            "",
            "Do not undo these changes unless they are the cause of the failure.",
            "",
            cut(diff, HISTORY_CHARS),
        ]
    )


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


def compile_brief(ctx: ImplContext, feedback: Sequence[str]) -> str:
    """Spec 44 10.27: what the coder sees while the code does not compile."""
    lines = [
        "## System step: the code does not compile",
        "",
        "Fix the compile errors below and nothing else. Do not rewrite a file that is not named;",
        "call the functions and exports of the other files as they are.",
        "",
        *feedback,
        "",
        "## Stack conventions",
        "",
        ctx.conventions,
        "",
        "## Workspace files",
        "",
        *workspace_files(ctx.workspace),
        "",
        "## File contents",
        "",
    ]
    shown = named_files(ctx, feedback) or _budgeted(
        ctx,
        [n for s in ctx.architecture.plan.slices for n in _contexts_of(ctx.architecture.model, s)],
    )
    return "\n".join([*lines, files_view(ctx.workspace, list(dict.fromkeys(shown)))])


def system_brief(
    ctx: ImplContext,
    target: _Target,
    unit_output: str = "",
    feedback: Sequence[str] = (),
    digest: Sequence[str] = (),
) -> str:
    """What the coder sees to fix failing IT or ST cases: their slices, tests and screens."""
    named = target.shown
    focus = _ranked_owners(ctx, target.cases)[:SYSTEM_FOCUS]
    design = [ctx.design_lines.get(ref, ref) for s in focus for ref in s.design_refs]
    if any(tc.startswith("TC-ST-") for tc in named):
        design += _screens(ctx)
    title = (
        "## System step\n\nEvery slice is green, but these integration (IT) or system (ST) "
        "cases fail against the running system. Change the production code until they pass; "
        "the unit tests must stay green. If the test of a failing case itself breaks the design "
        "or an access rule (for example a token without a claim the design requires), do not "
        "loosen the production code: ask the test writer through a question that names the test id."
    )
    if target.note():
        title += f"\n\n{target.note()}"
    if unit_output:
        title += f"\n\nUnit cases that already fail, with the runner output:\n{unit_output}"
    lines = _view(ctx, title, named, list(dict.fromkeys(design)))
    if digest:  # spec 44 10.37: the message of every case of this group, from the report
        lines += ["## What each of these cases reported", "", *digest, ""]
    tests = [
        p
        for p in _test_layer(ctx)
        if set(tc_ids_in((ctx.workspace / p).read_text(encoding="utf-8", errors="replace")))
        & set(named)
    ]
    names = list(dict.fromkeys(n for s in focus for n in _contexts_of(ctx.architecture.model, s)))
    production = _budgeted(ctx, names)
    others = [
        n
        for s in ctx.architecture.plan.slices
        for n in _contexts_of(ctx.architecture.model, s)
        if n not in names
    ]
    rest = _budgeted(ctx, list(dict.fromkeys(others)), OTHER_BUDGET)
    counterparts = (
        api_counterparts(ctx, feedback) if any(tc.startswith("TC-ST-") for tc in named) else []
    )
    shown = [
        *named_files(ctx, feedback),
        *counterparts,
        *production,
        *tests,
        *rest,
        *_frontend_files(ctx),
    ]
    lines += ["## File contents", "", files_view(ctx.workspace, list(dict.fromkeys(shown)))]
    return "\n".join(lines)


_LAYER_ORDER = (Layer.INTERFACE, Layer.INFRASTRUCTURE, Layer.APPLICATION, Layer.DOMAIN)


def _layer_rank(ctx: ImplContext, path: str) -> int:
    """Spec 44 10.17: interface and infrastructure first, where system failures live."""
    layer = layer_of(ctx.profile, path)
    return _LAYER_ORDER.index(layer) if layer in _LAYER_ORDER else len(_LAYER_ORDER)


def _budgeted(ctx: ImplContext, names: Sequence[str], budget: int = CONTEXT_BUDGET) -> list[str]:
    """Production files of each context in turn, each within CONTEXT_BUDGET (spec 44 10.16)."""
    taken: dict[str, None] = {}
    for name in names:
        used = 0
        files = sorted(_context_files(ctx, [name], tests=False), key=lambda p: _layer_rank(ctx, p))
        for path in files:
            if path in taken or is_junk(path) or PurePosixPath(path).name.startswith("."):
                continue
            size = len((ctx.workspace / path).read_text(encoding="utf-8", errors="replace"))
            if used + size > budget:
                continue
            used += size
            taken[path] = None
    return list(taken)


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
        account_names(ctx.workspace, workspace_files(ctx.workspace))  # spec 44 10.44
    )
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


def _write_e2e(
    ctx: ImplContext, stats: SystemStats, st_ids: Sequence[str], first: Sequence[str] = ()
) -> list[str]:
    """Run the end-to-end writer until every ST case has a Playwright test."""
    team = ctx.team
    feedback: list[str] = list(first)
    written: list[str] = []
    for attempt in range(1, ctx.max_attempts + 1):
        stats.e2e_attempts = attempt
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "e2e-writer" not in stats.upgraded:
            stats.upgraded.append("e2e-writer")
            team.emit(f"{team.run_id} system: e2e writer moved to the strong tier")
        changes = _call(
            ctx,
            Role.E2E_WRITER,
            upgraded,
            partial(write_e2e_tests, brief=e2e_brief(ctx), feedback=tuple(feedback)),
        )
        if changes is None:
            feedback = ["your answer could not be read; call the tool with files and paths"]
            continue
        team.log("e2e-writer-files", changes.model_dump_json(indent=2))
        problems = _e2e_problems(ctx, changes)
        if not problems:
            touched, problems = _apply_e2e(ctx, changes)
            written = list(dict.fromkeys([*written, *touched]))
            problems += _unnamed(ctx, st_ids)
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


def _answer(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    questions: Sequence[CoderQuestion],
    st_ids: Sequence[str],
    it_ids: Sequence[str] = (),
    extra: Sequence[str] = (),
) -> str:
    """ST questions go to the e2e writer, IT questions to the test writer (10.8); UT are fixed."""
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
    answer = _call(
        ctx,
        Role.E2E_WRITER,
        False,
        partial(
            answer_questions,
            brief=e2e_brief(ctx, extra),
            questions=tuple(asked),
            prompt="impl-e2e-writer.md",
        ),
    )
    if answer is None:
        return " ".join([*notes, "The e2e writer could not answer; make the tests pass."])
    team.log("e2e-writer-answer", answer.model_dump_json(indent=2))
    note = answer.note.strip() or "(no explanation)"
    problems = _e2e_problems(ctx, answer)
    if not problems:
        saved = snapshot(ctx.workspace, _e2e_files(ctx))
        touched, problems = _apply_e2e(ctx, answer)
        problems += _unnamed(ctx, st_ids)
        if problems:  # put the tests back: every ST case keeps its test
            for rel in touched:
                path = ctx.workspace / rel
                if rel in saved:
                    path.write_text(saved[rel], encoding="utf-8")
                else:
                    path.unlink(missing_ok=True)
    if problems:
        team.post("sandbox", "e2e-writer", MessageType.FEEDBACK, None, "; ".join(problems))
        return " ".join(
            [*notes, f"Answer of the e2e writer: {note} (its change of the tests was refused)"]
        )
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    team.post("e2e-writer", "coder", MessageType.ANSWER, None, cut(note, 1000))
    return " ".join([*notes, f"Answer of the e2e writer: {note}"])


def _review_e2e(
    ctx: ImplContext,
    stats: SystemStats,
    state: _SliceState,
    target: _Target,
    st_ids: Sequence[str],
    feedback: Sequence[str],
) -> str:
    """Spec 44 10.19: the e2e writer sees the app's code for a failing ST group, first.
    Returns its answer, which the coder reads (spec 44 10.38)."""
    cases = [tc for tc in target.shown if tc in st_ids]
    if not cases:
        return ""
    focus = _ranked_owners(ctx, cases)[:SYSTEM_FOCUS]
    names = list(dict.fromkeys(n for s in focus for n in _contexts_of(ctx.architecture.model, s)))
    seen = "\n".join(stats.digest(cases[:5])) or cut("\n".join(feedback), 1500)
    if unknown := _existing_route_problems(ctx):  # spec 44 10.42
        seen += "\n" + "\n".join(unknown[:MAX_ROUTE_LINES])
    text = (
        "This system test fails against the running app. When the test and the app disagree "
        "on a title, a format or a value the design does not fix, the app is right: correct "
        "the test to match the app (its code is in the file contents). Keep what the case "
        f"checks.\n{seen}"
    )
    asked = [CoderQuestion(test_id=tc, question=text) for tc in cases[:5]]
    saved = stats.questions
    stats.questions = 0  # not counted in the quota of the coder's questions
    try:
        return cut(_answer(ctx, stats, state, asked, st_ids, extra=_budgeted(ctx, names)), 1200)
    finally:
        stats.questions = saved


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
        head = " ".join(case.message.split())[:CASE_DIGEST_CHARS] or "(no message in the report)"
        for tc in case.tc_ids:
            if tc in wanted and tc not in out:
                out[tc] = head
    return out


def _run(
    ctx: ImplContext, stats: SystemStats, it_ids: Sequence[str], st_ids: Sequence[str]
) -> tuple[list[str], list[str]]:
    """Run IT and ST; returns the cases that did not pass and the output for the coder."""
    failing: list[str] = []
    texts: list[str] = []
    for step, wanted in ((SandboxStep.TEST_IT, it_ids), (SandboxStep.TEST_ST, st_ids)):
        if not wanted:
            continue
        result = run_step(ctx, step)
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
        # Spec 45 section 6: a skipped case is reported, it is not a failure for the coder.
        missing = [
            tc for tc in wanted if by_tc.get(tc) not in (TestResult.PASSED, TestResult.SKIPPED)
        ]
        if result.passed and not missing:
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


def _basis(ctx: ImplContext) -> str:
    """What the count of fixes without gain depends on: design, harness version and models."""
    parts = [harness_version(), *ctx.decisions]
    parts += [f"{ref} {text}" for ref, text in sorted(ctx.design_lines.items())]
    parts += [_case_line(case) for _, case in sorted(ctx.cases.items())]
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
    try:
        if e2e_task is not None:
            team.set_status(e2e_task, TaskStatus.IN_PROGRESS)
            use_base_test(ctx)  # a suite written before support/base.ts existed is fixed here
            use_buffer_uploads(ctx)  # spec 44 10.38
            gap = provisioning_gap(
                route_table(ctx.workspace, ctx.profile, workspace_files(ctx.workspace)),
                account_names(ctx.workspace, workspace_files(ctx.workspace)),
            )
            if gap:  # spec 44 10.44: a design gap, settled by a DR before any test is written
                raise _Stop(f"system: design gap: {gap}")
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
                state.test_files = _write_e2e(ctx, stats, st_ids, stale)
            team.set_status(e2e_task, TaskStatus.DONE)
        state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
        team.set_status(run_task, TaskStatus.IN_PROGRESS)
        start = run_step(ctx, SandboxStep.TYPECHECK)
        broken = not start.passed and start.result_error is None
        state.compiles = not broken
        failing, feedback = _run(ctx, stats, it_ids, st_ids)
        _start_gain(ctx, stats, state, ut_ids)
        if broken:  # spec 44 10.26: the first feedback is the compile error
            feedback = [failure_text(start), *feedback]
        failing = [*_unit_red(ctx, ut_ids), *failing]
        feedback = [*_contract_problems(ctx), *feedback]  # spec 44 10.38
        attempt = 0
        rounds = _Rounds()
        sweeps = _Rounds()
        owed = False  # spec 44 10.33: a fix that ended before IT and ST ran is asked again
        access_lines: list[str] = []
        while True:
            while failing or owed:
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
            if access_lines:  # spec 44 10.36: the fixed behaviour gets its IT tests
                lines, access_lines = access_lines, []
                if _access_tests(ctx, stats, state, lines):
                    failing, feedback = _run(ctx, stats, it_ids, st_ids)
                    _checked(ctx, state)
                    continue
            contract = _contract_problems(ctx)
            if contract:  # spec 44 10.38: no token claim the token does not carry, in any file
                failing, feedback, owed = [], contract, True
                continue
            if state.compiles:
                state.good = snapshot(ctx.workspace, workspace_files(ctx.workspace))
            blockers = _review_system(ctx, stats, state, rounds)
            if not blockers:  # spec 44 10.31: the access code of finished slices is read too
                blockers = _review_system(ctx, stats, state, sweeps, sweep=True)
            if not blockers:
                break
            if any(_ABOUT_ACCESS.search(line) for line in blockers):
                access_lines = [line for line in blockers if _ABOUT_ACCESS.search(line)]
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


def _contract_problems(ctx: ImplContext) -> list[str]:
    """Spec 44 10.38: the auth contract gate over every file of the workspace."""
    return check_auth_contract(ctx.workspace, ctx.profile, workspace_files(ctx.workspace)).problems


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


@dataclass
class _Rounds:
    """The reviews of the system step so far (spec 44 10.26)."""

    counts: list[int] = field(default_factory=list)
    previous: frozenset[tuple[str, str | None]] = frozenset()
    seen: dict[str, str] = field(default_factory=dict)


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
    if sweep:
        keep = set(access_files(ctx))
        diff, paths = diff_text({}, {p: t for p, t in now.items() if p in keep})
        if not paths:
            return []
    else:
        diff, paths = diff_text(state.before, now)
        if not any(layer_of(ctx.profile, p) is not Layer.TEST for p in paths):
            return []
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
    if sweep:  # the code was reviewed when its slice closed; only the security checks count
        notes += [f"[{i.checklist_id}] dropped (access sweep)" for i in issues if not _security(i)]
        issues = [i for i in issues if _security(i)]
    changed = [p for p in paths if round_no == 1 or rounds.seen.get(p) != now.get(p)]
    settled = settle(
        issues, ctx.checklists, first=round_no == 1, previous=rounds.previous, changed=changed
    )
    for note in [*notes, *settled.notes]:
        team.log("review-note", note)
    stats.advise([issue_line(i) for i in settled.advisories])
    if not settled.blockers:
        team.post("reviewer", "team", MessageType.DONE, None, "system: no blockers")
        return []
    lines = [issue_line(i) for i in settled.blockers]
    rounds.counts.append(len(lines))
    reason = stalled(rounds.counts, round_no > 1 and settled.keys == rounds.previous)
    if reason is None and round_no == MAX_REVIEW_ROUNDS:
        reason = f"blockers remain after {MAX_REVIEW_ROUNDS} reviews"
    if reason is not None:
        raise _Stop(f"system: {reason}: " + "; ".join(lines[:5]))
    rounds.previous, rounds.seen = settled.keys, now
    team.post("reviewer", "coder", MessageType.FEEDBACK, None, cut("; ".join(lines), 2000))
    note = ""
    if any(_ABOUT_ACCESS.search(line) for line in lines):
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
    upgraded = stats.fix_attempts > UPGRADE_AFTER
    if upgraded and "coder" not in stats.upgraded:
        stats.upgraded.append("coder")
        team.emit(f"{team.run_id} system: coder moved to the strong tier")
    prior, prior_failures = dict(stats.results), dict(stats.failures)
    state.proven = state.tested = False
    feedback = _remember(state, feedback)
    red_before = set(_unit_red(ctx, ut_ids))
    unit_output = (
        cut(failure_text(run_step(ctx, SandboxStep.TEST_UNIT)), 3000) if red_before else ""
    )
    target = _target(ctx, stats, failing)
    ctx.ledger.cause = target.key if state.compiles else "the code does not compile"
    if not state.compiles:  # spec 44 10.27: the build first, with the files the errors name
        brief = compile_brief(ctx, feedback)
        history = history_block(ctx, state.before)
        if history:
            brief += "\n\n" + history
    else:
        reported = _review_e2e(ctx, stats, state, target, st_ids, feedback) if ctx.frontend else ""
        if reported:  # spec 44 10.38: the writer's diagnosis of the app is read by the coder
            feedback = [f"The e2e writer reports about the app: {reported}", *feedback]
        digest = stats.digest(target.shown)
        if target.cases and not digest:
            digest = ["(the report holds no message for these cases)"]
        brief = system_brief(ctx, target, unit_output, feedback, digest)
        history = history_block(ctx, state.before)
        if history:
            brief += "\n\n" + history
        stats.tried[target.key] = stats.tried.get(target.key, 0) + 1
    changes = _call(
        ctx,
        Role.CODER,
        upgraded,
        partial(write_code, brief=brief, feedback=tuple(feedback), rules=review_rules(ctx)),
    )
    if changes is None:
        return failing, ["your answer could not be read; call the tool with files and paths"]
    team.log("coder-files", changes.model_dump_json(indent=2))
    before = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    problems = [*dangling_deletes(ctx, changes), *shrunk_rewrites(ctx, changes)]
    if not problems:
        _, problems = _apply(ctx, CODER, changes)
    answer = (
        _answer(ctx, stats, state, changes.questions, st_ids, it_ids) if changes.questions else ""
    )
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
            state.test_fixes += 1  # spec 44 10.15: the test writer corrects its own files
            if _fix_test_types(ctx, stats, state, result):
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
    if not red_now:  # the coverage gate needs a passing unit run (10.13)
        gates = _gates(ctx, state)
        if not gates.passed:
            stats.gate_failures += 1
            team.log("code-gates", "\n".join(gates.problems))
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
    regressed = [tc for tc in still if tc in (*it_ids, *st_ids) and prior.get(tc) == "passed"]
    if regressed:  # spec 44 10.29: a fix may not break an IT or ST case that passed
        team.log("system-regression", ", ".join(regressed))
        # what the first cases did not show may come from an earlier fix: back to the last full run
        if _undo_noting(ctx, state, state.checked or before):
            stats.results.update({tc: prior[tc] for tc in (*it_ids, *st_ids) if tc in prior})
            stats.failures = prior_failures
            return failing, [
                f"Your change was undone because {', '.join(regressed)} passed before it and "
                "fail with it; make it again without breaking them.",
                *extra,
            ]
    _checked(ctx, state)
    still = [*red_now, *still]
    if not texts and red_now:  # spec 44 10.35: IT and ST are green, the unit tests are not
        texts = [
            unit_output or "The unit tests still fail: " + ", ".join(red_now),
        ]
    if still:
        team.post("sandbox", "coder", MessageType.FEEDBACK, None, f"system: {cut(texts[0], 500)}")
    return still, [*texts, *extra]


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
    known = {f.name for f in fields(SystemStats)}
    return SystemStats(**{k: v for k, v in (data or {}).items() if k in known})


__all__ = [
    "SystemStats",
    "e2e_brief",
    "level_ids",
    "run_system",
    "system_brief",
    "system_stats_from",
]
