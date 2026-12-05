"""What QA is shown from the second review of an artifact on (spec 35 section 3).

A view is the text a `*_view` function prints: one block per item, starting with a line that
begins with the item's reference, followed by the lines of its facets. From the second review QA
sees the blocks that changed since the previous review (and those of open blocking issues) in
full, and every other block as one index line.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass

_ITEM = re.compile(r"^(\S+#item\.\d+)\b")
_INDEX_WIDTH = 80
_NOTE = (
    "Only the items shown in full changed since your previous review, or still have an open "
    "blocking issue. Review those against the checklist and do not report the items shown as "
    "one `(unchanged)` line. An issue you reported before and that no longer holds is fixed: "
    "do not report it again."
)


@dataclass(frozen=True)
class Shown:
    text: str
    note: str  # for the run mailbox: how much was shown in full; empty for a full review


def _blocks(view: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Lines before the first item, and (ref, block text) per item."""
    head: list[str] = []
    blocks: list[tuple[str, list[str]]] = []
    for line in view.split("\n"):
        found = _ITEM.match(line)
        if found:
            blocks.append((found[1], [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            head.append(line)
    return head, [(ref, "\n".join(lines)) for ref, lines in blocks]


def item_lines(view: str) -> dict[str, str]:
    """Reference to block text, for the next comparison."""
    return dict(_blocks(view)[1])


def _index(ref: str, block: str) -> str:
    first = block.split("\n", 1)[0][len(ref) :].strip()
    return f"{ref} (unchanged) {first[:_INDEX_WIDTH]}"


def delta_view(
    view: str, previous: dict[str, str] | None, open_refs: Collection[str] = ()
) -> Shown:
    """The view for a review; the whole view when there is no previous one or most changed."""
    if previous is None:
        return Shown(view, "")
    head, blocks = _blocks(view)
    if not blocks:
        return Shown(view, "")
    changed = {ref for ref, block in blocks if previous.get(ref) != block}
    if len(changed) * 2 > len(blocks):
        return Shown(view, f"review in full: {len(changed)} of {len(blocks)} items changed")
    full = changed | set(open_refs)
    lines = [_NOTE, *head]
    lines.extend(block if ref in full else _index(ref, block) for ref, block in blocks)
    shown = sum(1 for ref, _ in blocks if ref in full)
    return Shown("\n".join(lines), f"delta review: {shown} of {len(blocks)} items shown in full")
