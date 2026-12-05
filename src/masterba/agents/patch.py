"""Revisions as patches (spec 38): apply what a designer or tester changed to the previous draft.

A patch names items by the reference the previous draft's view printed (`DOC-...#item.N`).
Replacements are applied by position, then removals, then additions at the end. A patch that
names an unknown item, or one item twice, cannot be applied: `PatchError` says why, and the
writer function turns it into an unusable answer for the team loop.
"""

from collections.abc import Callable, Sequence
from typing import TypeVar

from pydantic import BaseModel

from masterba.llm import LLMOutputError, LLMResult

I = TypeVar("I")  # noqa: E741
L = TypeVar("L")
M = TypeVar("M", bound=BaseModel)
P = TypeVar("P", bound=BaseModel)

PATCH_INSTRUCTION = (
    "Return a patch, not the whole document: change only what the reasons above name. Put each "
    "changed item in `replace` with its ref as printed above, new items in the `add` lists, and "
    "the refs of items to delete in `remove`. Leave out every item you do not change and never "
    "repeat an unchanged item. Leave `answers`, `sections`, `diagrams`, `exclusions` and "
    "`questions` out (null) to keep them as they are, or give the complete new list."
)


class PatchError(ValueError):
    """The patch names an item the previous draft does not have, or one item twice."""


def _index(ref: str, doc_id: str, count: int) -> int:
    prefix = f"{doc_id}#item."
    if not ref.startswith(prefix) or not ref[len(prefix) :].isdigit():
        raise PatchError(f"{ref} is not an item of {doc_id}")
    number = int(ref[len(prefix) :])
    if not 1 <= number <= count:
        raise PatchError(f"{ref} is not an item of the previous draft")
    return number - 1


def apply_items(
    items: Sequence[I],
    doc_id: str,
    replace: Sequence[tuple[str, I]],
    remove: Sequence[str],
    add: Sequence[I],
) -> list[I]:
    """`items` with the replacements, removals and additions of one document applied."""
    result = list(items)
    touched: set[int] = set()
    for ref, item in replace:
        index = _index(ref, doc_id, len(items))
        if index in touched:
            raise PatchError(f"{ref} is named twice in the patch")
        touched.add(index)
        result[index] = item
    dropped: set[int] = set()
    for ref in remove:
        index = _index(ref, doc_id, len(items))
        if index in touched or index in dropped:
            raise PatchError(f"{ref} is named twice in the patch")
        dropped.add(index)
    return [item for n, item in enumerate(result) if n not in dropped] + list(add)


def route(pairs: Sequence[tuple[str, I]], doc_ids: Sequence[str]) -> dict[str, list[tuple[str, I]]]:
    """Split (ref, value) pairs by the document their ref names."""
    routed: dict[str, list[tuple[str, I]]] = {d: [] for d in doc_ids}
    for ref, value in pairs:
        doc = ref.split("#", 1)[0]
        if doc not in routed:
            raise PatchError(f"{ref} is not an item of {' or '.join(doc_ids)}")
        routed[doc].append((ref, value))
    return routed


def keep(new: list[L] | None, old: list[L]) -> list[L]:
    """A patch's optional list: None keeps the previous one, a list replaces it."""
    return old if new is None else new


def run_patch(call: Callable[[], LLMResult[P]], apply: Callable[[P], M]) -> LLMResult[M]:
    """Run one patch call and apply it; a patch that cannot be applied is an unusable answer."""
    result = call()
    try:
        merged = apply(result.value)
    except PatchError as exc:
        raise LLMOutputError(
            f"the patch could not be applied: {exc}", result.input_tokens, result.output_tokens
        ) from exc
    return LLMResult(merged, result.input_tokens, result.output_tokens)
