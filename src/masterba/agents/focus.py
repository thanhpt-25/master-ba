"""Focused document views for revision requests (spec 43)."""

import re
from collections.abc import Collection, Iterable

from masterba.agents.delta import item_lines

_ITEM = re.compile(r"^(\S+#item\.\d+)\b")
_REF = re.compile(r"(\S+?#item\.\d+)")
_TAIL = (
    "Answers the designer gave",
    "Document sections:",
    "Diagrams:",
    "Items left without a test case:",
    "Questions the tester asked",
)
_INDEX_WIDTH = 80
_SECTION_WIDTH = 120
NOTE = (
    "Only the items shown in full concern this revision. Items shown as one `(unchanged)` line, "
    "and the shortened sections and diagrams, are as before: leave them alone unless a reason "
    "below names them."
)


def refs_in(lines: Iterable[str], doc_id: str) -> set[str]:
    """Item refs of `doc_id` named anywhere in `lines`."""
    prefix = f"{doc_id}#item."
    return {
        found.rstrip(".,;:)]")
        for line in lines
        for found in _REF.findall(line)
        if found.startswith(prefix)
    }


def item_count(view: str) -> int:
    return sum(1 for line in view.split("\n") if _ITEM.match(line))


def worth_focusing(keep: Collection[str], total: int) -> bool:
    return bool(keep) and len(keep) * 2 <= total


def changed_refs(before: str, after: str) -> set[str]:
    """Refs whose block differs between two views of the same document."""
    old, new = item_lines(before), item_lines(after)
    return {ref for ref, block in new.items() if old.get(ref) != block}


def focus_view(view: str, keep: Collection[str]) -> str:
    """`view` with only the items in `keep` in full (spec 43 section 1)."""
    lines = view.split("\n")
    out: list[str] = [NOTE]
    mode = "head"  # head, item (shown), skip (indexed), tail
    tail_kind = ""
    for line in lines:
        found = _ITEM.match(line)
        if found and mode != "tail":
            ref = found[1]
            if ref in keep:
                out.append(line)
                mode = "item"
            else:
                out.append(f"{ref} (unchanged) {line[len(ref) :].strip()[:_INDEX_WIDTH]}")
                mode = "skip"
            continue
        if line.startswith(_TAIL):
            mode, tail_kind = "tail", line
            out.append(line)
            continue
        if mode == "skip":
            continue
        if mode == "tail" and tail_kind.startswith("Document sections:"):
            out.append(line[:_SECTION_WIDTH])
        elif mode == "tail" and tail_kind.startswith("Diagrams:"):
            if not line.startswith("    "):
                out.append(line)
        else:
            out.append(line)
    return "\n".join(out)


def maybe_focus(view: str, keep: Collection[str]) -> str:
    """The focused view when worth it, else the full view."""
    return focus_view(view, keep) if worth_focusing(keep, item_count(view)) else view


def tester_focus(
    feedback: Iterable[str],
    design_before: str,
    design_now: str,
    design_doc_id: str,
    cases: Iterable[tuple[str, Collection[str]]],
    test_doc_ids: Collection[str],
) -> tuple[set[str], set[str]]:
    """(design refs, test refs) a tester revision is about (spec 43 section 3).

    `cases` pairs each case's ref with what it verifies.
    """
    lines = list(feedback)
    design = changed_refs(design_before, design_now) | refs_in(lines, design_doc_id)
    tests = {ref for doc in test_doc_ids for ref in refs_in(lines, doc)}
    pairs = list(cases)
    tests |= {ref for ref, verifies in pairs if design & set(verifies)}
    prefix = f"{design_doc_id}#item."
    shown = design | {
        v for ref, verifies in pairs if ref in tests for v in verifies if v.startswith(prefix)
    }
    return shown, tests
