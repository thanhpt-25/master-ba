"""The briefs of the implementation team: what each agent is shown (spec 47 section 6.4)."""

import posixpath
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from masterba.impl.agents import FileChanges
from masterba.impl.carry import carry_lines
from masterba.impl.causes import Cause
from masterba.impl.code_gates import (
    is_test_file,
    snapshot,
)
from masterba.impl.e2e_routes import route_table
from masterba.impl.env_names import settings_read
from masterba.impl.paths import glob_match, is_junk, layer_of
from masterba.impl.review import (
    diff_text,
)
from masterba.impl.sandbox import cut, tc_ids_in
from masterba.impl.surface import surface
from masterba.impl.test_accounts import account_names, person_names
from masterba.impl.workspace import files_view, scan_workspace, tests_naming, workspace_files
from masterba.llm.base import STABLE_END
from masterba.models import DomainModel, Layer, Slice, TestCaseItem
from masterba.models.enums import Level
from masterba.team.impl_context import ImplContext

# Spec 44 10.16: the decisions block of a brief is cut here (characters).
DECISION_LIMIT = 30_000
# The same for a brief about some slices, the closest decisions first (spec 47 section 6.4).
NEAR_DECISIONS = 6_000


def _distances(ctx: ImplContext, refs: Collection[str]) -> dict[str, int]:
    """The items a decision may name to concern these, by the trace links between them."""
    found = dict.fromkeys(refs, 0)
    todo = list(found)
    for ref in todo:  # grows while it is read: nearest first
        for up in ctx.links.get(ref, ()):
            if up not in found:
                found[up] = found[ref] + 1
                todo.append(up)
    return found


def decision_lines(
    ctx: ImplContext, items: Sequence[Slice] = (), cases: Sequence[str] = ()
) -> list[str]:
    """The block of decisions in force for a brief (spec 44 10.16); empty without any.

    For some slices the closest decisions come first, and what concerns only other parts of
    the design or has no room is counted, not shown.
    """
    if not ctx.decisions:
        return []
    lines = list(ctx.decisions)
    limit = DECISION_LIMIT
    if items:
        refs = {r for s in items for r in (*s.design_refs, *s.domain_refs, *s.test_ids)}
        near = _distances(ctx, refs | set(cases))
        far = len(near) + 1  # a decision that names no item comes after every named one
        rank: dict[str, int] = {}
        for line in lines:
            about = ctx.decision_items.get(line.split(":", 1)[0], ())
            hits = [near[ref] for ref in about if ref in near]
            if hits or not about:
                rank[line] = min(hits, default=far)
        lines = sorted(rank, key=lambda line: rank[line])  # stable: the newest stays first
        limit = NEAR_DECISIONS
    shown: list[str] = []
    used = 0
    for line in lines:
        used += len(line)
        if used > limit:
            break
        shown.append(f"- {line}")
    left = len(ctx.decisions) - len(shown)
    if left:
        shown.append(f"- ({left} more decision(s), about other or more distant items)")
    return [
        "## Decisions in force",
        "",
        "A decision wins over the Basic Design when the two differ, and a decision with a higher",
        "number over one with a lower number. Keep what it says. It also wins over a test case",
        "that still follows the older design: the test checks what the decision leaves of the",
        "case, and the code gets nothing the decision left out.",
        "",
        *shown,
        "",
    ]


def _contexts_of(model: DomainModel, item: Slice) -> list[str]:
    names = [
        c.name for c in model.contexts if any(r.startswith(f"{c.id}#") for r in item.domain_refs)
    ]
    return names or [c.name for c in model.contexts]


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


def case_line(case: TestCaseItem) -> str:
    steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
    return (
        f"{case.test_id} [{case.level.value}] verifies {', '.join(case.verifies)} | "
        f"precondition: {case.precondition} | input: {case.input} | steps: {steps} | "
        f"expected: {case.expected}"
    )


# Characters of the files a brief shows in full and of the public surfaces around them (spec 47
# section 6.4); a retry has half of each.
FULL_BUDGET = 40_000
SURFACE_BUDGET = 20_000
# Characters of the files that go before the budget (spec 47 section 6.14).
MUST_LIMIT = 120_000
# Characters of the files one question may ask for.
NEEDS_BUDGET = 60_000


@dataclass(frozen=True)
class Brief:
    """The text of a brief and the files it shows in full, which are the ones to change."""

    text: str
    full: frozenset[str] = frozenset()


def _source(ctx: ImplContext, path: str) -> str:
    return (ctx.workspace / path).read_text(encoding="utf-8", errors="replace")


def file_list(ctx: ImplContext) -> list[str]:
    """The workspace files, one line per folder."""
    folders: dict[str, list[str]] = {}
    for path in workspace_files(ctx.workspace):
        folder, _, name = path.rpartition("/")
        if name != ".gitkeep":
            folders.setdefault(folder, []).append(name)
    return [f"{folder or '.'}/: {', '.join(names)}" for folder, names in sorted(folders.items())]


def shown_files(
    ctx: ImplContext,
    must: Sequence[str],
    full: Sequence[str],
    around: Sequence[str],
    budget: int = FULL_BUDGET,
    room: int = SURFACE_BUDGET,
) -> tuple[list[str], frozenset[str]]:
    """The file part of a brief: `must` and what fits of `full` in full, `around` as surface.

    `must` goes before the budget up to `MUST_LIMIT`, but it takes from the same budget as
    `full`. The files returned are exactly those whose text is in the brief.
    """
    files = set(workspace_files(ctx.workspace))
    chosen: list[str] = []
    named: list[str] = []  # known to matter, but over the budget
    used = 0
    for path in dict.fromkeys(must):
        if path not in files:
            continue
        size = len(_source(ctx, path))
        if used + size > MUST_LIMIT:
            named.append(path)
            continue
        used += size
        chosen.append(path)
    for path in dict.fromkeys(full):
        if path not in files or path in chosen or path in named:
            continue
        size = len(_source(ctx, path))
        if used + size > budget:
            named.append(path)
            continue
        used += size
        chosen.append(path)
    blocks: list[str] = []
    # what had no room in full is worth its surface before the rest
    for path in dict.fromkeys([*named, *around]):
        if path not in files or path in chosen:
            continue
        text = surface(path, _source(ctx, path))
        if text is None:  # not readable as a surface: the file itself, never a guess
            text = _source(ctx, path)
        if not text.strip():
            continue
        block = f'<surface path="{path}">\n{text}\n</surface>'
        if len(block) > room:
            continue
        room -= len(block)
        blocks.append(block)
    lines = [
        "## File contents",
        "",
        "These files are shown in full. You may change them.",
        "",
        files_view(ctx.workspace, chosen, limit=None),
        "",
    ]
    if blocks:
        lines += [
            "## Public surface of other files",
            "",
            "These files exist already and are shown without their bodies. Call them by the names",
            "they export and do not invent another signature. To change one, or to see how it",
            "works, ask for it in `needs`.",
            "",
            *blocks,
            "",
        ]
    left = [p for p in named if f'<surface path="{p}">' not in "\n".join(blocks)]
    if left:
        lines += [f"Not shown for their size; ask for them in `needs`: {', '.join(left)}", ""]
    return lines, frozenset(chosen)


def imports_of(ctx: ImplContext, paths: Sequence[str]) -> list[str]:
    """The workspace files these files import."""
    files = set(workspace_files(ctx.workspace))
    found: dict[str, None] = {}
    for path in paths:
        if path not in files:
            continue
        for m in _IMPORT_SPEC.finditer(_source(ctx, path)):
            target = _resolve(files, path, m.group(1) or m.group(2))
            if target and target not in paths:
                found[target] = None
        for m in _ABSOLUTE_IMPORT.finditer(_source(ctx, path)):
            target = _resolve_absolute(ctx, files, m.group(1))
            if target and target not in paths:
                found[target] = None
    return list(found)


_NAMED_IMPORT = re.compile(
    r"""import\s+(?:type\s+)?([^'";]*?)\s+from\s+['"](\.[^'"]*)['"]|"""
    r"""^\s*from\s+([\w.]+)\s+import\s+(\([^)]*\)|[^\n#]+)""",
    re.MULTILINE,
)


def files_to_create(
    ctx: ImplContext, tests: Sequence[str], written: Collection[str] = ()
) -> dict[str, list[str]]:
    """The production files these tests import and nobody wrote yet, with the names they need."""
    files = {*workspace_files(ctx.workspace), *written}
    out: dict[str, list[str]] = {}
    for test in tests:
        if not (ctx.workspace / test).is_file():
            continue
        for m in _NAMED_IMPORT.finditer(_source(ctx, test)):
            if m.group(2):
                spec, names = m.group(2), m.group(1)
                if _resolve(files, test, spec):
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(test), spec))
                if posixpath.splitext(target)[1] not in (".ts", ".tsx"):
                    if posixpath.splitext(target)[1] in (".css", ".json", ".svg"):
                        continue
                    screen = target.startswith(ctx.profile.workspace.frontend_root + "/")
                    target += ".tsx" if screen and test.endswith(".tsx") else ".ts"
            else:
                module, names = m.group(3), m.group(4)
                root, _, rest = module.partition(".")
                base = ctx.profile.workspace.import_roots.get(root)
                if base is None or not rest or _resolve_absolute(ctx, files, module):
                    continue
                target = "/".join([base, *rest.split(".")]) + ".py"
                if any(f.startswith(target.removesuffix(".py") + "/") for f in files):
                    continue  # a package without `__init__.py`
            if layer_of(ctx.profile, target) is Layer.TEST:
                continue
            words = [w.split(" as ")[0].strip() for w in re.split(r"[{}(),\s]*[{},()]\s*", names)]
            known = out.setdefault(target, [])
            known += [w for w in words if w and w not in known]
    return out


def _create_lines(ctx: ImplContext, tests: Sequence[str]) -> list[str]:
    todo = files_to_create(ctx, tests)
    if not todo:
        return []
    return [
        "## Files to create",
        "",
        "The tests import these files and they do not exist yet. Create each at exactly this path:",
        "",
        *(f"- `{path}` exports {', '.join(names) or 'a default'}" for path, names in todo.items()),
        "",
    ]


_ABSOLUTE_IMPORT = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", re.MULTILINE)


def _resolve_absolute(ctx: ImplContext, files: set[str], name: str) -> str | None:
    """The file of an absolute import such as `app.identity.domain.user` (Python stacks)."""
    root, _, rest = name.partition(".")
    base = ctx.profile.workspace.import_roots.get(root)
    if base is None:
        return None
    target = "/".join([base, *(p for p in rest.split(".") if p)])
    return next((t for t in (f"{target}.py", f"{target}/__init__.py") if t in files), None)


def _wiring(ctx: ImplContext, item: Slice, screens: bool) -> list[str]:
    """The files nearly every slice has to extend: modules, the app, the API client."""
    rules = ctx.profile.workspace
    own = [rules.context_root.format(context=rules.folder(n)) + "/" for n in _names(ctx, item)]
    head = rules.context_root.split("{context}", 1)[0]
    out: list[str] = []
    for path in workspace_files(ctx.workspace):
        if not any(glob_match(path, g) for g in rules.wiring):
            continue
        if path.startswith(rules.frontend_root + "/"):
            if screens and ctx.frontend:
                out.append(path)
        elif not (path.startswith(head) and "/" in path[len(head) :]) or path.startswith(
            tuple(own)
        ):
            out.append(path)
    return out


def _names(ctx: ImplContext, item: Slice) -> list[str]:
    return _contexts_of(ctx.architecture.model, item)


def _traced(ctx: ImplContext, item: Slice) -> list[str]:
    """Production files whose trace header names the slice's design items or domain elements."""
    design, domain = set(item.design_refs), set(item.domain_refs)
    return [
        f.path
        for f in scan_workspace(ctx.workspace, ctx.profile)
        if f.layer is not Layer.TEST
        and (design & set(f.design_refs) or domain & set(f.domain_refs))
    ]


def _production_of(ctx: ImplContext, paths: Sequence[str]) -> list[str]:
    return [p for p in paths if layer_of(ctx.profile, p) is not Layer.TEST]


def _around(ctx: ImplContext, item: Slice) -> list[str]:
    """The files a slice may call: its contexts, then the slices it builds on directly."""
    plan = {s.id: s for s in ctx.architecture.plan.slices}
    own = _context_files(ctx, _names(ctx, item), tests=True)
    names = [n for dep in item.depends_on if dep in plan for n in _names(ctx, plan[dep])]
    others = _context_files(ctx, list(dict.fromkeys(names)), tests=False)
    kit = [p for p in own if _is_kit_source(ctx, p)]
    wiring = _wiring(ctx, item, True)
    return [p for p in [*wiring, *kit, *own, *others] if not is_test_file(p)]


def _beside(ctx: ImplContext, paths: Sequence[str]) -> list[str]:
    """The production files of the contexts these files belong to, the scaffold's included."""
    head = ctx.profile.workspace.context_root.split("{context}", 1)[0]
    folders = {head + p[len(head) :].split("/", 1)[0] + "/" for p in paths if p.startswith(head)}
    files = workspace_files(ctx.workspace)
    return [
        p
        for p in files
        if p.startswith(tuple(folders)) and layer_of(ctx.profile, p) is not Layer.TEST
    ]


def slice_brief(
    ctx: ImplContext,
    item: Slice,
    *,
    must: Sequence[str] = (),
    tests: Sequence[str] = (),
    changed: Sequence[str] = (),
    coder: bool = True,
    retry: bool = False,
) -> Brief:
    """What the test writer and the coder see of one slice (spec 47 section 6.4).

    `must`: files an error names or the role asked for; `tests`: the slice's test files;
    `changed`: production files the slice wrote; `retry`: the role saw this slice before.
    """
    lines = slice_view(ctx, item)
    lines += carry_lines(ctx.carried, item.id, ctx.carry_limit)  # spec 67 section 3
    lines += [STABLE_END, "", "## Workspace files", "", *file_list(ctx), ""]
    full = list(tests)
    if coder:
        full += [
            *changed,
            *_production_of(ctx, imports_of(ctx, tests)),
            *_wiring(ctx, item, bool(_screen_lines(ctx, item))),
            *_traced(ctx, item),
        ]
    near = imports_of(ctx, list(dict.fromkeys([*must, *full])))
    if coder:
        near += _beside(ctx, [*imports_of(ctx, tests), *files_to_create(ctx, tests)])
    around = near if retry and near else [*near, *_around(ctx, item)]
    part = 2 if retry else 1
    shown, names = shown_files(ctx, must, full, around, FULL_BUDGET // part, SURFACE_BUDGET // part)
    create = _create_lines(ctx, tests) if coder else []
    return Brief("\n".join([*lines, *shown, *create]), names)


def slice_view(ctx: ImplContext, item: Slice) -> list[str]:
    """The slice, its design and its test cases: the same in every attempt."""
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
    lines += [case_line(ctx.cases[tc]) for tc in item.test_ids if tc in ctx.cases]
    lines += ["</test_cases>", ""]
    lines += _change_lines(ctx, item)
    lines += _handed_lines(ctx, item)
    return [*lines, *decision_lines(ctx, [item])]


def _handed_lines(ctx: ImplContext, item: Slice) -> list[str]:
    """What earlier reviews left for this slice, or for one that was split (section 5.6)."""
    plan = {s.id for s in ctx.architecture.plan.slices}
    found = [x for key, v in ctx.handed.items() if key == item.id or key not in plan for x in v]
    if not found:
        return []
    return [
        "## Left for this slice by earlier reviews",
        "",
        "The earlier slice could not do this because the code it concerns did not exist. It is "
        "part of this slice as far as this slice builds that code.",
        "",
        *(f"- {line}" for line in dict.fromkeys(found)),
        "",
    ]


def only_asks(changes: FileChanges) -> bool:
    """An answer that asks for files and gives nothing else."""
    return bool(changes.needs) and not (
        changes.files
        or changes.delete
        or getattr(changes, "questions", None)
        or changes.note.lstrip().upper().startswith("KEEP")
    )


MAX_PICKS = 12
PICK_ERROR_CHARS = 6_000
PICK_FOR_TESTS = (
    "The developer writes the **tests** of this work, before its code. The signatures of the "
    "production files are in its brief already. Name first the existing tests it extends or "
    "follows: those of the same screens and services, an integration test that sends the same "
    "kind of request, the test that fixes the clock when a case depends on the time, and the "
    "helpers they share (fakes, in-memory repositories, the reset of the database). After them "
    "name at most 4 production files."
)


def pick_brief(
    ctx: ImplContext,
    title: str,
    cases: Sequence[str],
    feedback: Sequence[str],
    shown: Collection[str],
    changed: Sequence[str] = (),
    tests: bool = False,
) -> str:
    """What the file scout reads (spec 47 section 6.5): the work, the error, the file names.

    `tests`: the files are for the test writer (section 6.19)."""
    lines = [f"## The work: {title}", ""]
    lines += [PICK_FOR_TESTS, ""] if tests else []
    lines += ["<test_cases>"]
    lines += [case_line(ctx.cases[tc]) for tc in cases if tc in ctx.cases]
    lines += ["</test_cases>", "", *changed]
    if feedback:
        lines += ["## The error", "", cut("\n".join(feedback), PICK_ERROR_CHARS), ""]
    lines += ["## Shown to the developer already", "", *(f"- {p}" for p in sorted(shown)), ""]
    return "\n".join([*lines, "## Workspace files", "", *file_list(ctx)])


def within_budget(ctx: ImplContext, wanted: Sequence[str]) -> tuple[list[str], list[str]]:
    """The asked files that fit in `NEEDS_BUDGET`, and the rest."""
    given: list[str] = []
    left: list[str] = []
    used = 0
    for path in wanted:
        size = len(_source(ctx, path))
        fits = used + size <= NEEDS_BUDGET
        (given if fits else left).append(path)
        used += size if fits else 0
    return given, left


def answer_now(left: Sequence[str]) -> str:
    """What closes the brief of a role that has asked for its files."""
    more = f" These did not fit and are not shown: {', '.join(left)}." if left else ""
    return (
        "\n\n## Write your answer now\n\n"
        f"You asked for files; they are shown above in full.{more} There is no other round of "
        "questions: `needs` is not read any more. Return the files you write. Do not rewrite a "
        "file you have not seen in full; use it as its surface or its name shows it."
    )


def wanted_files(ctx: ImplContext, changes: FileChanges, full: Collection[str]) -> list[str]:
    """The files an answer asks for, or rewrites without having seen them in full."""
    files = set(workspace_files(ctx.workspace))
    blind = [f.path for f in changes.files if f.path in files and f.path not in full]
    blind = [p for p in blind if _source(ctx, p).strip()]
    asked = [p for p in changes.needs if p in files and p not in full]
    if changes.files and not blind:
        return []  # the answer stands; what it also asked for is not needed
    return list(dict.fromkeys([*blind, *asked]))


def unseen(wanted: Sequence[str]) -> list[str]:
    return [
        f"{path} exists and was not shown to you in full, so your version of it was not applied; "
        "it is shown now"
        for path in wanted
    ]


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


# Spec 47 section 6.22: the scout and the test writer read it.
SAME_REQUEST = (
    "When the change makes a request invalid that was accepted before (such as a new required "
    "input), the existing unit and integration tests and helpers that send the old request fail "
    "too, also those of other functions: the test writer corrects them in the same answer. "
    "End-to-end tests have their own writer."
)


def _design_changed(ctx: ImplContext, item: Slice) -> bool:
    """False when a slice runs again only because of its test cases (spec 47 section 6.22)."""
    return ctx.change is None or any(ref in ctx.change.notes for ref in item.design_refs)


def stores_of(ctx: ImplContext, shown: Collection[str]) -> list[str]:
    """The infrastructure files that import a shown infrastructure file (section 6.22)."""
    files = [
        p
        for p in workspace_files(ctx.workspace)
        if layer_of(ctx.profile, p) is Layer.INFRASTRUCTURE
    ]
    roots = set(shown) & set(files)
    rest = [p for p in files if p not in roots]
    return [p for p in rest if roots & set(imports_of(ctx, [p]))][:NEIGHBOURS]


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
        out.append(SAME_REQUEST)
        held = [p for p in _test_layer(ctx) if set(tests) & tests_naming(ctx.workspace, [p])]
        if held:
            out.append(
                "These files already test them; correct the tests there and do not write a second "
                f"test of the same case: {', '.join(held)}"
            )
    return [*out, *lines, ""]


def _test_layer(ctx: ImplContext) -> list[str]:
    return [p for p in workspace_files(ctx.workspace) if layer_of(ctx.profile, p) is Layer.TEST]


_PATH_TOKEN = re.compile(r"[\w@./\-]+\.(?:tsx?|py)")
# A test file that jest (`PASS unit test/a.spec.ts`) or vitest (`✓ src/a.test.tsx (3 tests)`)
# lists as passed: no part of the failure (spec 47 section 6.14).
_PASSED_FILE = re.compile(r"^\s*(?:PASS|✓)\s.*$", re.MULTILINE)


def _failing_files(ctx: ImplContext, output: str) -> set[str]:
    """The workspace files the output of a failed step names, without those that passed."""
    output = _PASSED_FILE.sub("", output)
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


def _error_files(ctx: ImplContext, texts: Sequence[str]) -> tuple[list[str], list[str]]:
    output = "\n".join(texts)
    named = sorted(_failing_files(ctx, output))
    wanted = set(_TYPE_NAME.findall(output))
    declared: list[str] = []
    for rel in workspace_files(ctx.workspace):
        if rel in named or layer_of(ctx.profile, rel) is Layer.TEST or len(declared) >= DECLARED:
            continue
        if wanted & set(_DECLARATION.findall(_source(ctx, rel))):
            declared.append(rel)
    return named, declared


def error_files(ctx: ImplContext, texts: Sequence[str]) -> list[str]:
    """The files an error or a review names, then those that declare a type it names."""
    named, declared = _error_files(ctx, texts)
    return [*named, *declared]


def neighbours(ctx: ImplContext, texts: Sequence[str]) -> list[str]:
    """Spec 44 10.21: the files that import the files of an error, and those they import."""
    named, declared = _error_files(ctx, texts)
    shown = [*named, *declared]
    files = set(workspace_files(ctx.workspace))
    near = _neighbours(ctx, files, named, shown)
    near += [n for n in _neighbours(ctx, files, declared, shown) if n not in near]
    return near[:NEIGHBOURS]


def named_files(ctx: ImplContext, texts: Sequence[str]) -> list[str]:
    """The files of an error with their neighbours."""
    return [*error_files(ctx, texts), *neighbours(ctx, texts)]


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


LATER_REVIEW_TEXT = """## Slices that are not built yet

These parts of the plan do not exist in the workspace. When an issue asks for code only one of them
can write, such as the call of a service from an operation it builds, name that slice in `later`."""


def review_brief(ctx: ImplContext, item: Slice, later: Sequence[Slice] = ()) -> str:
    """The slice as the reviewer sees it: no file contents (the diff carries the code)."""
    lines = slice_view(ctx, item)
    if later:
        lines += [LATER_REVIEW_TEXT, ""]
        lines += [f"- {s.id} {s.title} ({', '.join(s.design_refs)})" for s in later]
        lines.append("")
    return "\n".join([*lines, "## Stack conventions", "", ctx.conventions])


BASIC_PREFIX = "DOC-BASIC_DESIGN-"
# Slices whose failing cases one fix attempt names (spec 44 10.13).
SYSTEM_FOCUS = 2
# Characters of production files and failing tests in full in a system brief (spec 47 6.4).
SYSTEM_BUDGET = 40_000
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


def _view(
    ctx: ImplContext,
    title: str,
    cases: Sequence[str],
    design: Sequence[str],
    items: Sequence[Slice] = (),
) -> list[str]:
    """The cases, the design and the decisions of a system brief."""
    lines = [title, "", "<test_cases>"]
    lines += [case_line(ctx.cases[tc]) for tc in cases if tc in ctx.cases]
    lines += ["</test_cases>", "", "<design>", *design, "</design>", ""]
    return [*lines, *decision_lines(ctx, items, cases)]


def _route_lines(ctx: ImplContext) -> list[str]:
    """Spec 44 10.43: the routes and roles a test may call, from the code itself."""
    routes = route_table(ctx.workspace, ctx.profile, workspace_files(ctx.workspace))
    if not routes:
        return []
    lines = [
        "## Routes of the application",
        "",
        "A test calls only these routes and signs in with an account whose role the route names.",
        "",
        *routes,
        "",
    ]
    keys = account_keys(ctx)
    if keys:  # spec 44 10.44: accounts of other roles, read from the environment
        lines += [
            "Accounts of other roles are read from the environment: "
            f"{', '.join(keys)} (generated for each run; the application seeds them).",
            "",
        ]
    if api_keys := api_key_names(ctx):
        lines += [
            "API keys the application reads, which a test may read from the environment too: "
            f"{', '.join(api_keys)}.",
            "",
        ]
    return lines


def account_keys(ctx: ImplContext) -> list[str]:
    """The settings of sign-in accounts a test may read: id, password and what completes them."""
    files = workspace_files(ctx.workspace)
    accounts = account_names(ctx.workspace, files)
    settings = settings_read(ctx.workspace, _production_of(ctx, files))
    return [*accounts, *person_names(accounts, [n for n, needed in settings.items() if needed])]


_API_KEY_READ = re.compile(
    r"""(?:env\.|env\[['"]|environ\[['"]|getenv\(['"]|get(?:OrThrow)?(?:<\w+>)?\(['"])"""
    r"([A-Z][A-Z0-9_]*_KEY)\b"
)


def api_key_names(ctx: ImplContext) -> list[str]:
    """The API keys the application reads from its environment; the sandbox gives the tests the
    same values (spec 47 section 6.6)."""
    files = _production_of(ctx, workspace_files(ctx.workspace))
    return sorted({n for p in files for n in _API_KEY_READ.findall(_source(ctx, p))})


def _account_files(ctx: ImplContext) -> list[str]:
    """The files that read an account from the environment, and what they import: its login id
    and role can be in either."""
    files = _production_of(ctx, workspace_files(ctx.workspace))
    seeds = [p for p in files if account_names(ctx.workspace, [p])]
    return [*seeds, *_production_of(ctx, imports_of(ctx, seeds))]


def _e2e_config(ctx: ImplContext) -> list[str]:
    return [p for p in workspace_files(ctx.workspace) if p.startswith("e2e/") and "/" not in p[4:]]


def e2e_brief(ctx: ImplContext, extra: Sequence[str] = ()) -> str:
    """What the end-to-end writer sees: the ST cases, the screens and the frontend."""
    lines = _view(ctx, "## System test cases (ST)", level_ids(ctx, Level.ST), _screens(ctx))
    lines += [STABLE_END, "", "## Workspace files", "", *file_list(ctx), ""]
    lines += _route_lines(ctx)
    shown = [*_e2e_files(ctx), *_e2e_config(ctx), *extra, *_frontend_files(ctx)]
    lines += ["## File contents", "", files_view(ctx.workspace, shown)]
    return "\n".join(lines)


# Characters of the files in full of a judging brief (section 6.6).
JUDGE_BUDGET = 80_000


def judge_brief(
    ctx: ImplContext, cases: Sequence[str], digest: Sequence[str], needs: Sequence[str] = ()
) -> Brief:
    """What the end-to-end writer sees to judge failing ST cases: their tests, what each case
    reported, the screens and the routes (spec 47 section 6.6)."""
    focus = _ranked_owners(ctx, cases)
    lines = _view(ctx, "## Failing system test cases (ST)", cases, _screens(ctx), focus)
    lines += [STABLE_END, "", "## Workspace files", "", *file_list(ctx), "", *_route_lines(ctx)]
    if digest:
        lines += ["## What each of these cases reported", "", *digest, ""]
    e2e = _e2e_files(ctx)
    holding = [p for p in e2e if set(tc_ids_in(_source(ctx, p))) & set(cases)]
    helpers = [p for p in e2e if not p.endswith(".e2e.ts")]
    front = _frontend_files(ctx)
    screens = [p for s in focus for p in [*_traced(ctx, s), *_wiring(ctx, s, True)] if p in front]
    near = [n for s in focus[:SYSTEM_FOCUS] for n in _contexts_of(ctx.architecture.model, s)]
    around = [*front, *_budgeted(ctx, list(dict.fromkeys(near)))]
    must = [*needs, *holding, *helpers]
    shown, full = shown_files(ctx, must, screens, around, JUDGE_BUDGET)
    return Brief("\n".join([*lines, *shown]), full)


# The smoke case of the first path (spec 47 section 5.3): an id no test specification uses.
SMOKE_ID = "TC-ST-0000"
SMOKE_TEXT = f"""## Smoke case

Write one test named `{SMOKE_ID} ...` in a file of its own. It proves that the system can be used
at all, and every later test builds on it:

1. Sign in through the login screen with every account the environment gives, one per role.
2. Create the start data the later system tests need (such as the first master data and the
   first account of each role), as far as the routes below can do it already, each with an
   account whose role the route names. Do not test what does not exist yet.

Put the sign-in and the creation of data in helper functions of a shared file whose name does not
end in `.e2e.ts`; the tests written later import them. When such a helper exists already, correct
it there instead of writing a second one: a helper that calls a route with an account whose role
the route does not name is refused by the application, whatever the test expects."""


LATER_TEXT = """## Slices that are not built yet

A case whose precondition or steps need data or a function that only one of these slices builds
is not tested now. Return it in `later` (case id: id of the last slice it needs) and write no test
for it, neither one that fails on purpose nor one that is skipped. It comes back to you when that
slice is built. A fault of a slice that is built is no reason to put a case off."""


def early_e2e_brief(
    ctx: ImplContext, cases: Sequence[str], items: Sequence[Slice], needs: Sequence[str] = ()
) -> Brief:
    """The end-to-end writer's brief for some cases and the slices they belong to (section 5).

    `needs`: files it asked for or the scout picked (section 6.18)."""
    refs = {r for s in items for r in s.design_refs}
    refs |= {up for r in refs for up in ctx.links.get(r, ())}
    design = [line for ref, line in ctx.design_lines.items() if ref in refs]
    lines = _view(ctx, "## System test cases (ST) to write now", cases, design, items)
    if SMOKE_ID in cases:
        lines += [SMOKE_TEXT, ""]
    elif ctx.unbuilt:
        lines += [LATER_TEXT, "", *(f"- {s.id} {s.title}" for s in ctx.unbuilt), ""]
    lines += [STABLE_END, "", "## Workspace files", "", *file_list(ctx), "", *_route_lines(ctx)]
    e2e = _e2e_files(ctx)
    holding = [p for p in e2e if set(tc_ids_in(_source(ctx, p))) & {*cases, SMOKE_ID}]
    helpers = [p for p in e2e if not p.endswith(".e2e.ts")]
    base = [p for p in workspace_files(ctx.workspace) if p.startswith("e2e/support/")]
    front = set(_frontend_files(ctx))
    near = [p for s in items for p in [*_traced(ctx, s), *_wiring(ctx, s, True)] if p in front]
    seeds = _account_files(ctx) if SMOKE_ID in cases else []
    must = [*needs, *helpers, *holding, *base, *_e2e_config(ctx), *seeds, *near]
    shown, full = shown_files(ctx, must, (), ())
    return Brief("\n".join([*lines, *shown]), full)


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


def compile_brief(ctx: ImplContext, feedback: Sequence[str], needs: Sequence[str] = ()) -> Brief:
    """Spec 44 10.27: what the coder sees while the code does not compile."""
    lines = [
        STABLE_END,
        "## System step: the code does not compile",
        "",
        "Fix the compile errors below and nothing else. Do not rewrite a file that is not named;",
        "call the functions and exports of the other files as they are.",
        "",
        "## Workspace files",
        "",
        *file_list(ctx),
        "",
    ]
    named = [*needs, *error_files(ctx, feedback)]
    production = (
        []
        if named
        else _budgeted(
            ctx,
            [
                n
                for s in ctx.architecture.plan.slices
                for n in _contexts_of(ctx.architecture.model, s)
            ],
        )
    )
    shown, full = shown_files(ctx, named, production, neighbours(ctx, feedback))
    return Brief("\n".join([*lines, *shown]), full)


def system_brief(
    ctx: ImplContext,
    target: _Target,
    unit_output: str = "",
    feedback: Sequence[str] = (),
    digest: Sequence[str] = (),
    needs: Sequence[str] = (),
) -> Brief:
    """What the coder sees to fix failing IT or ST cases: their slices, tests and screens."""
    named = target.shown
    st = any(tc.startswith("TC-ST-") for tc in named)
    focus = _ranked_owners(ctx, target.cases)[:SYSTEM_FOCUS]
    design = [ctx.design_lines.get(ref, ref) for s in focus for ref in s.design_refs]
    if st:
        design += _screens(ctx)
    title = (
        "## System step\n\nEvery slice is green, but these integration (IT) or system (ST) "
        "cases fail against the running system. Change the production code until they pass; "
        "the unit tests must stay green. If the test of a failing case itself breaks the design "
        "or an access rule (for example a token without a claim the design requires), do not "
        "loosen the production code: ask the test writer through a question that names the test "
        "id. Do the same for a test that relies on an id the database assigns, or that creates "
        "data under a name the start data already uses."
    )
    if target.note():
        title += f"\n\n{target.note()}"
    if unit_output:
        title += f"\n\nUnit cases that already fail, with the runner output:\n{unit_output}"
    lines = [STABLE_END, *_view(ctx, title, named, list(dict.fromkeys(design)), focus)]
    lines += ["## Workspace files", "", *file_list(ctx), ""]
    if digest:  # spec 44 10.37: the message of every case of this group, from the report
        lines += ["## What each of these cases reported", "", *digest, ""]
    tests = [p for p in _test_layer(ctx) if set(tc_ids_in(_source(ctx, p))) & set(named)]
    model, plan = ctx.architecture.model, ctx.architecture.plan.slices
    names = list(dict.fromkeys(n for s in focus for n in _contexts_of(model, s)))
    production = _budgeted(ctx, names)
    others = [n for s in plan for n in _contexts_of(model, s) if n not in names]
    rest = _budgeted(ctx, list(dict.fromkeys(others)), OTHER_BUDGET)
    # a stack line names the end-to-end test; it is not the coder's to change
    e2e = set(_e2e_files(ctx))
    errors = [p for p in error_files(ctx, [*feedback, *digest]) if p not in e2e]
    frontend = _frontend_files(ctx)
    if not named or st:
        counterparts = api_counterparts(ctx, feedback) if st else []
    else:  # an IT case says nothing about the screens
        counterparts = []
        errors, production, rest = (
            [p for p in paths if p not in frontend] for paths in (errors, production, rest)
        )
        frontend = []
    must = [*needs, *errors]
    around = [*counterparts, *neighbours(ctx, [*feedback, *digest]), *rest, *frontend]
    shown, full = shown_files(ctx, must, [*tests, *production], around, SYSTEM_BUDGET)
    return Brief("\n".join([*lines, *shown]), full)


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
