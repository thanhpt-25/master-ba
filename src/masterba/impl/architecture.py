"""The architect's answer to ids, its deterministic gate and its Markdown view (spec 44 4.1).

The model names elements by key and slices by position; code turns them into `BC-##`,
`<BC>#<kind>.<n>` and `SL-##` ids, then checks the result before any code is written.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from pydantic import ValidationError

from masterba.impl.agents import ArchitectDraft, LeftOut, SliceSplit
from masterba.models import (
    BasicDesignItem,
    BoundedContext,
    DetailDesignItem,
    DomainElement,
    DomainKind,
    DomainModel,
    Slice,
    SlicePlan,
    TestCaseItem,
)
from masterba.models.enums import BasicDesignKind, DetailDesignKind, ItemStatus, Level

# Detail design items that need code of their own: each is in exactly one slice.
CODE_KINDS = frozenset(
    {DetailDesignKind.MODULE, DetailDesignKind.PROCESSING_STEP, DetailDesignKind.API}
)
SLICE_LEVELS = frozenset({Level.UT, Level.IT})


@dataclass(frozen=True)
class Architecture:
    model: DomainModel
    plan: SlicePlan
    left_out: tuple[LeftOut, ...] = ()


def _draft_problems(draft: ArchitectDraft) -> list[str]:
    errors: list[str] = []
    names = Counter(c.name for c in draft.contexts)
    errors += [f"context {n!r} appears {k} times" for n, k in names.items() if k > 1]
    keys: dict[str, tuple[str, DomainKind]] = {}
    for context in draft.contexts:
        for element in context.elements:
            if element.key in keys:
                errors.append(f"element key {element.key!r} is used twice")
            keys[element.key] = (context.name, element.kind)
    for context in draft.contexts:
        for element in context.elements:
            if element.kind is DomainKind.REPOSITORY:
                target = keys.get(element.aggregate or "")
                if target is None:
                    errors.append(f"repository {element.key!r} names no known aggregate key")
                elif target[1] is not DomainKind.AGGREGATE:
                    errors.append(
                        f"repository {element.key!r} stores {element.aggregate!r}, which is a "
                        f"{target[1].value}, not an aggregate root"
                    )
                elif target[0] != context.name:
                    errors.append(f"repository {element.key!r} is not in its aggregate's context")
            elif element.aggregate is not None and element.aggregate not in keys:
                errors.append(f"element {element.key!r} names an unknown aggregate key")
    for number, item in enumerate(draft.slices, start=1):
        unknown = [k for k in item.elements if k not in keys]
        if unknown:
            errors.append(f"slice {number} names unknown element keys {unknown}")
        later = [d for d in item.depends_on if not 1 <= d < number]
        if later:
            errors.append(f"slice {number} depends on positions {later}, not earlier slices")
    return errors


def assign_architecture(draft: ArchitectDraft) -> tuple[Architecture | None, list[str]]:
    """Ids by position; problems that make ids impossible come back as errors."""
    errors = _draft_problems(draft)
    if errors:
        return None, errors
    refs: dict[str, str] = {}
    contexts: list[BoundedContext] = []
    for number, context in enumerate(draft.contexts, start=1):
        bc_id = f"BC-{number:02d}"
        counters: dict[DomainKind, int] = defaultdict(int)
        for element in context.elements:
            counters[element.kind] += 1
            refs[element.key] = f"{bc_id}#{element.kind.value}.{counters[element.kind]}"
    try:
        for number, context in enumerate(draft.contexts, start=1):
            contexts.append(
                BoundedContext(
                    id=f"BC-{number:02d}",
                    name=context.name,
                    description=context.description,
                    elements=[
                        DomainElement(
                            ref=refs[e.key],
                            kind=e.kind,
                            name=e.name,
                            description=e.description,
                            invariants=e.invariants,
                            aggregate=refs[e.aggregate] if e.aggregate else None,
                            design_refs=list(dict.fromkeys(e.design_refs)),
                        )
                        for e in context.elements
                    ],
                )
            )
        slices = [
            Slice(
                id=f"SL-{number:02d}",
                title=item.title,
                domain_refs=[refs[k] for k in dict.fromkeys(item.elements)],
                design_refs=list(dict.fromkeys(item.design_refs)),
                test_ids=list(dict.fromkeys(item.test_ids)),
                depends_on=[f"SL-{d:02d}" for d in dict.fromkeys(item.depends_on)],
            )
            for number, item in enumerate(draft.slices, start=1)
        ]
        architecture = Architecture(
            model=DomainModel(contexts=contexts),
            plan=SlicePlan(slices=slices),
            left_out=tuple(draft.left_out),
        )
    except ValidationError as error:
        return None, [f"invalid answer: {e['msg']}" for e in error.errors()]
    return architecture, []


def path_first(
    architecture: Architecture, first_path: Sequence[int], screens: Collection[str]
) -> Architecture:
    """The plan with its first path in front (spec 47 section 5.1), ids by the new positions.

    `first_path` holds positions the architect named; unknown ones do not count. The path has a
    screen: without one the first slice that has a screen joins it. No screen at all: no path.
    """
    slices = architecture.plan.slices
    on_screen = [s.id for s in slices if set(s.design_refs) & set(screens)]
    if not on_screen:
        return architecture
    by_id = {s.id: s for s in slices}
    chosen = [slices[n - 1].id for n in first_path if 1 <= n <= len(slices)]

    def closed(ids: Sequence[str]) -> set[str]:
        found: set[str] = set()
        todo = list(ids)
        while todo:
            current = todo.pop()
            if current not in found:
                found.add(current)
                todo += by_id[current].depends_on
        return found

    path = closed(chosen)
    if not path & set(on_screen):
        path |= closed(on_screen[:1])
    order = [s for s in slices if s.id in path] + [s for s in slices if s.id not in path]
    new = {s.id: f"SL-{number:02d}" for number, s in enumerate(order, start=1)}
    moved = [
        s.model_copy(update={"id": new[s.id], "depends_on": [new[d] for d in s.depends_on]})
        for s in order
    ]
    plan = SlicePlan(slices=moved, first_path=[new[s.id] for s in order[: len(path)]])
    return replace(architecture, plan=plan)


def with_first_path(plan: SlicePlan, screens: Collection[str]) -> SlicePlan:
    """A plan made before spec 47 section 5 gets its first path; ids and order stay."""
    if plan.first_path:
        return plan
    start = next((s.id for s in plan.slices if set(s.design_refs) & set(screens)), None)
    if start is None:
        return plan
    path = {start}
    for item in reversed(plan.slices):  # a slice depends only on earlier ones
        if item.id in path:
            path |= set(item.depends_on)
    return plan.model_copy(update={"first_path": [s.id for s in plan.slices if s.id in path]})


def check_architecture(
    architecture: Architecture,
    *,
    detail_items: Sequence[DetailDesignItem],
    test_cases: Sequence[TestCaseItem],
    known_refs: Collection[str],
    reserved_contexts: Collection[str] = (),
    basic_items: Sequence[BasicDesignItem] = (),
    frontend: bool = False,
) -> list[str]:
    """The gate of spec 44 section 4.1; an empty list means the plan may run."""
    errors: list[str] = []
    model, plan = architecture.model, architecture.plan
    errors += [
        f"context {c.name!r} already exists in the scaffold; use another name"
        for c in model.contexts
        if c.name in reserved_contexts
    ]
    for element in model.elements():
        errors += [
            f"{element.ref} ({element.name}) cites {ref}, which is not an approved design item"
            for ref in element.design_refs
            if ref not in known_refs
        ]
    stored = {e.aggregate for e in model.elements() if e.kind is DomainKind.REPOSITORY}
    errors += [
        f"aggregate {e.ref} ({e.name}) has no repository"
        for e in model.elements()
        if e.kind is DomainKind.AGGREGATE and e.ref not in stored
    ]
    in_slices: dict[str, list[str]] = defaultdict(list)
    for item in plan.slices:
        for ref in item.design_refs:
            if ref not in known_refs:
                errors.append(f"{item.id} cites {ref}, which is not an approved design item")
            in_slices[ref].append(item.id)
    left = Counter(o.ref for o in architecture.left_out)
    active = [i for i in detail_items if i.status is ItemStatus.ACTIVE]
    # spec 44 10.9: with a frontend, every Basic Design screen is built by exactly one slice
    screens = [
        i for i in basic_items if i.status is ItemStatus.ACTIVE and i.kind is BasicDesignKind.SCREEN
    ]
    detail_refs = {i.item_id for i in active} | {i.item_id for i in screens}
    errors += [
        f"left_out names {ref}, which is not a detail design item or a screen of the basic design"
        for ref in left
        if ref not in detail_refs
    ]
    if not frontend:
        screens = []
    covered = [(d.item_id, d.name) for d in active if d.kind in CODE_KINDS]
    covered += [(i.item_id, i.name) for i in screens]
    for item_id, name in covered:
        slices, excluded = in_slices.get(item_id, []), left[item_id]
        where = f"{item_id} ({name})"
        if slices and excluded:
            errors.append(f"{where} is both in {slices} and left out")
        elif len(slices) > 1:
            errors.append(f"{where} is in {len(slices)} slices {slices}; it must be in exactly one")
        elif not slices and not excluded:
            errors.append(f"{where} is in no slice and not left out")
    levels = {c.test_id: c.level for c in test_cases if c.status is ItemStatus.ACTIVE}
    placed: dict[str, list[str]] = defaultdict(list)
    for item in plan.slices:
        for tc in item.test_ids:
            placed[tc].append(item.id)
            level = levels.get(tc)
            if level is None:
                errors.append(f"{item.id} names {tc}, which is not an active test case")
            elif level not in SLICE_LEVELS:
                errors.append(f"{item.id} names {tc}, a {level.value} case; it runs end to end")
    for tc, level in levels.items():
        if level not in SLICE_LEVELS:
            continue
        if not placed.get(tc):
            errors.append(f"{tc} is in no slice")
        elif len(placed[tc]) > 1:
            errors.append(f"{tc} is in {len(placed[tc])} slices {placed[tc]}; it must be in one")
    return errors


def apply_split(
    plan: SlicePlan, slice_id: str, split: SliceSplit
) -> tuple[SlicePlan | None, list[str]]:
    """Put the parts of a stalled slice in its place (spec 45 section 4.1); errors or the plan.

    The parts hold exactly the slice's test cases (each once) and every one of its design items
    (an item may be in several parts), use only its domain elements, and depend on its own
    dependencies or on earlier parts. They get new ids after the highest; a later slice that
    depended on the slice depends on every part.
    """
    found = [s for s in plan.slices if s.id == slice_id]
    if not found:
        return None, [f"{slice_id} is not in the slice plan"]
    old = found[0]
    errors: list[str] = []
    placed = Counter(tc for part in split.parts for tc in part.test_ids)
    errors += [f"{tc} is in no part" for tc in old.test_ids if not placed[tc]]
    errors += [f"{tc} is in {n} parts; it must be in one" for tc, n in placed.items() if n > 1]
    errors += [f"{tc} is not a test case of {slice_id}" for tc in placed if tc not in old.test_ids]
    refs = {r for part in split.parts for r in part.design_refs}
    errors += [f"{r} is in no part" for r in old.design_refs if r not in refs]
    errors += [f"{r} is not a design item of {slice_id}" for r in refs if r not in old.design_refs]
    elements = {e for part in split.parts for e in part.elements}
    errors += [
        f"{e} is not a domain element of {slice_id}" for e in elements if e not in old.domain_refs
    ]
    for number, part in enumerate(split.parts, start=1):
        later = [d for d in part.depends_on if not 1 <= d < number]
        if later:
            errors.append(f"part {number} depends on positions {later}, not earlier parts")
    if errors:
        return None, errors
    top = max(int(s.id.split("-")[1]) for s in plan.slices)
    ids = [f"SL-{top + n:02d}" for n in range(1, len(split.parts) + 1)]
    parts = [
        Slice(
            id=ids[n],
            title=part.title,
            domain_refs=list(dict.fromkeys(part.elements)),
            design_refs=list(dict.fromkeys(part.design_refs)),
            test_ids=list(dict.fromkeys(part.test_ids)),
            depends_on=[*old.depends_on, *(ids[d - 1] for d in dict.fromkeys(part.depends_on))],
        )
        for n, part in enumerate(split.parts)
    ]
    slices: list[Slice] = []
    for item in plan.slices:
        if item.id == slice_id:
            slices += parts
        elif slice_id in item.depends_on:
            depends = [d for d in item.depends_on if d != slice_id]
            slices.append(item.model_copy(update={"depends_on": [*depends, *ids]}))
        else:
            slices.append(item)
    try:
        path = [i for s in plan.first_path for i in (ids if s == slice_id else [s])]
        return SlicePlan(slices=slices, first_path=path), []
    except ValidationError as error:
        return None, [f"invalid split: {e['msg']}" for e in error.errors()]


def _mermaid_name(element: DomainElement) -> str:
    return element.ref.replace("#", "_").replace(".", "_").replace("-", "_")


def domain_model_markdown(model: DomainModel, plan: SlicePlan) -> str:
    """`code/domain-model.md`: contexts as Mermaid class diagrams, then the slice plan."""
    lines = ["# ドメインモデル", ""]
    for context in model.contexts:
        lines += [f"## {context.id} {context.name}", ""]
        if context.description:
            lines += [context.description, ""]
        if context.elements:
            lines += ["```mermaid", "classDiagram"]
            for element in context.elements:
                name = _mermaid_name(element)
                label = element.name.replace('"', "'")
                lines.append(f'  class {name}["{label}"]')
                lines.append(f"  <<{element.kind.value}>> {name}")
            for element in context.elements:
                if element.aggregate is not None:
                    target = next(e for e in model.elements() if e.ref == element.aggregate)
                    lines.append(f"  {_mermaid_name(element)} --> {_mermaid_name(target)}")
            lines += ["```", ""]
        for element in context.elements:
            refs = ", ".join(element.design_refs)
            lines.append(f"- `{element.ref}` {element.name} ({element.kind.value}): {refs}")
            lines += [f"  - 不変条件: {rule}" for rule in element.invariants]
        lines.append("")
    lines += [
        "## スライス計画",
        "",
        "| スライス | 内容 | 設計 | テストケース | 依存 |",
        "|---|---|---|---|---|",
    ]
    for item in plan.slices:
        lines.append(
            f"| {item.id} | {item.title} | {', '.join(item.design_refs)} | "
            f"{', '.join(item.test_ids) or '-'} | {', '.join(item.depends_on) or '-'} |"
        )
    return "\n".join(lines) + "\n"
