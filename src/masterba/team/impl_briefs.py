"""The briefs of the implementation team: what each agent is shown (spec 47 section 6.4)."""

import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from masterba.impl.causes import Cause
from masterba.impl.code_gates import (
    is_test_file,
    snapshot,
)
from masterba.impl.e2e_routes import route_table
from masterba.impl.paths import is_junk, layer_of
from masterba.impl.review import (
    diff_text,
)
from masterba.impl.sandbox import cut, tc_ids_in
from masterba.impl.test_accounts import account_names
from masterba.impl.workspace import (
    files_view,
    workspace_files,
)
from masterba.models import DomainModel, Layer, Slice, TestCaseItem
from masterba.models.enums import Level
from masterba.team.impl_context import ImplContext

# Spec 44 10.16: the decisions block of a brief is cut here (characters).
DECISION_LIMIT = 30_000  # questions of the coder to the test writer per slice


def decision_lines(ctx: ImplContext) -> list[str]:
    """The block of decisions in force for a brief (spec 44 10.16); empty without any."""
    if not ctx.decisions:
        return []
    out = [
        "## Decisions in force",
        "",
        "A decision wins over the Basic Design when the two differ. Keep what it says.",
        "",
    ]
    used = 0
    for line in ctx.decisions:
        if used + len(line) > DECISION_LIMIT:
            break
        used += len(line)
        out.append(f"- {line}")
    return [*out, ""]


def _contexts_of(model: DomainModel, item: Slice) -> list[str]:
    names = [
        c.name for c in model.contexts if any(r.startswith(f"{c.id}#") for r in item.domain_refs)
    ]
    return names or [c.name for c in model.contexts]


def _relevant_files(ctx: ImplContext, item: Slice) -> list[str]:
    return _context_files(ctx, _contexts_of(ctx.architecture.model, item), tests=True)


def _context_files(ctx: ImplContext, names: Sequence[str], *, tests: bool) -> list[str]:
    rules = ctx.profile.workspace
    prefixes: list[str] = []
    for name in names:
        folder = rules.folder(name)
        prefixes.append(rules.context_root.format(context=folder) + "/")
        if tests:
            prefixes.append(rules.unit_test_root.format(context=folder) + "/")
    shared = [rules.context_root.format(context=rules.folder("shared")) + "/"]
    roots = [rules.context_root.split("{context}", 1)[0]]
    if ctx.frontend:
        prefixes += [rules.frontend_folder(n) + "/" for n in names]
        shared += [f"{rules.frontend_root}/{folder}/" for folder in rules.frontend_shared]
        roots.append(rules.frontend_root + "/")
    return [
        p
        for p in workspace_files(ctx.workspace)
        if any(p.startswith(x) for x in [*prefixes, *shared])
        or any(p.startswith(root) and "/" not in p[len(root) :] for root in roots)
        or _is_kit_source(ctx, p)
    ]


def _is_kit_source(ctx: ImplContext, path: str) -> bool:
    """Spec 46 section 11: the signatures of the kit parts are always in a screen's brief."""
    if not ctx.frontend:
        return False
    rules = ctx.profile.workspace
    folder = f"{rules.frontend_root}/{rules.frontend_kit}/"
    return (
        path.startswith(folder)
        and path.endswith((".ts", ".tsx"))
        and not path.endswith(".d.ts")
        and not is_test_file(path)
    )


def _show_rank(ctx: ImplContext, path: str, extra_files: Sequence[str]) -> int:
    """Spec 44 10.10: what the size limit of the brief drops last comes first."""
    if path in extra_files:
        return 0
    rules = ctx.profile.workspace
    if _is_kit_source(ctx, path):
        return 1
    if ctx.frontend:
        root = rules.frontend_root + "/"
        shared = [f"{root}{folder}/" for folder in rules.frontend_shared]
        if (path.startswith(root) and "/" not in path[len(root) :]) or path.startswith(
            tuple(shared)
        ):
            return 1
    return 3 if layer_of(ctx.profile, path) is Layer.TEST else 2


def _dependency_files(ctx: ImplContext, item: Slice) -> list[str]:
    """Production files of the slices `item` builds on, transitively (spec 44 10.5)."""
    slices = {s.id: s for s in ctx.architecture.plan.slices}
    seen: dict[str, Slice] = {}
    todo = list(item.depends_on)
    while todo:
        dep = slices.get(todo.pop())
        if dep is not None and dep.id not in seen and dep.id != item.id:
            seen[dep.id] = dep
            todo += dep.depends_on
    names = list(
        dict.fromkeys(n for dep in seen.values() for n in _contexts_of(ctx.architecture.model, dep))
    )
    return _context_files(ctx, names, tests=False)


def _case_line(case: TestCaseItem) -> str:
    steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
    return (
        f"{case.test_id} [{case.level.value}] verifies {', '.join(case.verifies)} | "
        f"precondition: {case.precondition} | input: {case.input} | steps: {steps} | "
        f"expected: {case.expected}"
    )


def slice_brief(ctx: ImplContext, item: Slice, extra_files: Sequence[str] = ()) -> str:
    """What the test writer and the coder see of one slice."""
    model = ctx.architecture.model
    elements = {e.ref: e for e in model.elements()}
    lines = [f"## Slice {item.id}: {item.title}", ""]
    if item.depends_on:
        lines += [f"Builds on: {', '.join(item.depends_on)} (already green)", ""]
    lines += ["## Domain elements", ""]
    for ref in item.domain_refs:
        element = elements[ref]
        context = next(c for c in model.contexts if ref.startswith(f"{c.id}#"))
        rules = "; ".join(element.invariants)
        lines.append(
            f"- {ref} {element.kind.value} {element.name} (context {context.name}): "
            f"{element.description}{f' Invariants: {rules}' if rules else ''}"
        )
    lines += ["", "<design>"]
    lines += [ctx.design_lines.get(ref, ref) for ref in item.design_refs]
    lines += ["</design>", ""]
    lines += _screen_lines(ctx, item)
    lines += ["<test_cases>"]
    lines += [_case_line(ctx.cases[tc]) for tc in item.test_ids if tc in ctx.cases]
    lines += ["</test_cases>", ""]
    lines += _change_lines(ctx, item)
    lines += decision_lines(ctx)
    lines += ["## Stack conventions", "", ctx.conventions, ""]
    lines += ["## Workspace files", "", *workspace_files(ctx.workspace), ""]
    shown = list(dict.fromkeys([*extra_files, *_relevant_files(ctx, item)]))
    shown += [f for f in _dependency_files(ctx, item) if f not in shown]
    shown.sort(key=lambda f: _show_rank(ctx, f, extra_files))
    if item.depends_on:
        lines += [
            "## File contents",
            "",
            "The files of the slices this one builds on are included. They exist already: call",
            "them by the names they export and do not invent another signature.",
            "",
        ]
    else:
        lines += ["## File contents", ""]
    lines += [files_view(ctx.workspace, shown)]
    return "\n".join(lines)


SCOPE_RULE = (
    "SCOPE (gate): add no HTTP route and no role code that the Detail Design, a test case or "
    "a decision in force does not name, and never widen who may call a route to make a test pass"
)


def review_rules(ctx: ImplContext) -> str:
    """The blocking checks of the review, shown to the coder before its first answer (10.6)."""
    rules = [
        f"- {c.id}: {c.text}"
        for checklist in ctx.checklists
        for c in checklist.checks
        if c.severity == "blocking"
    ]
    # Spec 45 section 5: a gate, not a review check, but the coder must know it first.
    rules.append(f"- {SCOPE_RULE}")
    return "\n".join(rules)


def _screen_lines(ctx: ImplContext, item: Slice) -> list[str]:
    """What to build for the screens of the slice's design items (spec 44 10.9)."""
    refs = [r for r in item.design_refs if " [screen] " in ctx.design_lines.get(r, "")]
    if not ctx.frontend or not refs:
        return []
    return [
        "## Screens to build",
        "",
        f"The design items {', '.join(refs)} are screens. Build each as a React component in "
        "the frontend folder of its context, register it in `App`, add the API client method it "
        "needs, and write its unit test in red like any other test. Use the Japanese labels "
        "of the design.",
        "",
    ]


def _is_redo(ctx: ImplContext, item: Slice) -> bool:
    """True when this slice was built before and the DR makes it run again (spec 44 10.3)."""
    return ctx.change is not None and item.id in ctx.change.redo


def _change_lines(ctx: ImplContext, item: Slice) -> list[str]:
    """The "what changed" block of a slice in a DR run; empty otherwise."""
    if not _is_redo(ctx, item):
        return []
    assert ctx.change is not None
    refs = [*item.design_refs, *(ctx.cases[t].item_id for t in item.test_ids if t in ctx.cases)]
    lines = [f"- {ref}: {note}" for ref in refs for note in ctx.change.notes.get(ref, [])]
    tests = sorted(set(item.test_ids) & ctx.change.changed_tests)
    out = ["## What changed", "", "The approved documents changed after this slice was built."]
    out.append("Change the code and tests to match; keep everything that did not change.")
    if tests:
        out.append(f"Test cases to update or add: {', '.join(tests)}")
    return [*out, *lines, ""]


def _test_layer(ctx: ImplContext) -> list[str]:
    return [p for p in workspace_files(ctx.workspace) if layer_of(ctx.profile, p) is Layer.TEST]


_PATH_TOKEN = re.compile(r"[\w@./\-]+\.(?:tsx?|py)")


def _failing_files(ctx: ImplContext, output: str) -> set[str]:
    """The workspace files a type check or lint output names."""
    files = workspace_files(ctx.workspace)
    found: set[str] = set()
    for token in set(_PATH_TOKEN.findall(output)):
        name = token.lstrip("./")
        hits = [f for f in files if f == name or f.endswith("/" + name) or name.endswith("/" + f)]
        if len(hits) == 1:
            found.add(hits[0])
    return found


_IMPORT_SPEC = re.compile(r"""(?:from|import)\s+['"](\.[^'"]*)['"]|from\s+(\.[\w.]*)\s+import""")
NEIGHBOURS = 8  # spec 44 10.21: files next to a named file that are shown with it
DECLARED = 6  # spec 44 10.23: files declaring a class the feedback names
_TYPE_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]{5,}\b")
_DECLARATION = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?"
    r"(?:class|interface|type|enum)\s+([A-Z]\w+)",
    re.MULTILINE,
)


def _resolve(files: set[str], base: str, spec: str) -> str | None:
    """The workspace file a relative import of `base` names, when there is one."""
    if spec.startswith("./") or spec.startswith("../"):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(base), spec))
    else:  # a Python relative import such as `.module` or `..pkg.module`
        dots = len(spec) - len(spec.lstrip("."))
        parts = [p for p in spec.lstrip(".").split(".") if p]
        target = posixpath.normpath(
            posixpath.join(posixpath.dirname(base), *([".."] * (dots - 1)), *parts)
        )
    for tail in ("", ".ts", ".tsx", ".py", "/index.ts", "/index.tsx", "/__init__.py"):
        if target + tail in files:
            return target + tail
    return None


def named_files(ctx: ImplContext, texts: Sequence[str]) -> list[str]:
    """Spec 44 10.21: the files an error or a review names, then the ones that import them
    and the ones they import, so the coder sees the code it has to change."""
    output = "\n".join(texts)
    named = sorted(_failing_files(ctx, output))
    files = set(workspace_files(ctx.workspace))
    wanted = set(_TYPE_NAME.findall(output))
    declared: list[str] = []
    for rel in sorted(files):
        if rel in named or layer_of(ctx.profile, rel) is Layer.TEST or len(declared) >= DECLARED:
            continue
        if wanted & set(_DECLARATION.findall((ctx.workspace / rel).read_text(errors="replace"))):
            declared.append(rel)
    shown = [*named, *declared]
    near = _neighbours(ctx, files, named, shown)
    near += [n for n in _neighbours(ctx, files, declared, shown) if n not in near]
    return [*shown, *near[:NEIGHBOURS]]


def _neighbours(
    ctx: ImplContext, files: set[str], roots: Sequence[str], skip: Sequence[str]
) -> list[str]:
    """Production files that import one of `roots`, then the files the roots import."""
    near: list[str] = []
    for rel in sorted(files):
        if rel in skip or layer_of(ctx.profile, rel) is Layer.TEST:
            continue
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        imports = {
            _resolve(files, rel, m.group(1) or m.group(2)) for m in _IMPORT_SPEC.finditer(text)
        }
        if imports & set(roots):
            near.append(rel)
    for rel in roots:
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        for m in _IMPORT_SPEC.finditer(text):
            target = _resolve(files, rel, m.group(1) or m.group(2))
            if target and target not in skip and target not in near:
                near.append(target)
    return near


def review_brief(ctx: ImplContext, item: Slice) -> str:
    """The slice as the reviewer sees it: no file contents (the diff carries the code)."""
    brief = slice_brief(ctx, item)
    return brief.split("\n## Workspace files\n", 1)[0]


BASIC_PREFIX = "DOC-BASIC_DESIGN-"
# Slices whose failing cases one fix attempt names (spec 44 10.13).
SYSTEM_FOCUS = 2
# Production characters one context may take of the system brief (spec 44 10.16).
CONTEXT_BUDGET = 40_000
# Production characters one of the other contexts may take (spec 44 10.18).
OTHER_BUDGET = 15_000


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


# Cases of one cause that a brief shows in full (spec 47 section 6.1); the rest by id.
SHOWN_CASES = 3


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
