"""Content a patch drops: every deletion must be declared (spec 07 section 4.2)."""

import re
from difflib import SequenceMatcher
from typing import Any

from masterba.change.patch import ChangedItem, RevisionPatch

MIN_CHARS = 6
COVERED = 0.7
# References to other nodes and short names (title, name) are not text a reader would miss.
REFERENCE_FIELDS = frozenset(
    {"requirement_id", "derives_from", "realizes", "refines", "verifies", "title", "name"}
)
_BREAK = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+|\n+")


def _norm(text: str) -> str:
    return " ".join(text.split())


def sentences(value: Any) -> list[str]:
    """The sentences of a text value or of each string in a list value."""
    if isinstance(value, str):
        parts = _BREAK.split(value)
    elif isinstance(value, list):
        parts = [p for v in value if isinstance(v, str) for p in _BREAK.split(v)]
    else:
        return []
    return [s for s in (_norm(p) for p in parts) if len(s) >= MIN_CHARS]


def coverage(old: str, new: str) -> float:
    """Share of `old`'s characters that `new` keeps in order (difflib matching blocks)."""
    kept = sum(
        b.size for b in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    )
    return kept / len(old) if old else 1.0


def dropped_sentences(old: Any, new: Any) -> list[str]:
    """Sentences of `old` that neither occur in `new` nor survive there in edited form."""
    after = sentences(new)
    whole = "\n".join(after)
    return [
        s
        for s in sentences(old)
        if s not in whole and not any(coverage(s, n) >= COVERED for n in after)
    ]


def _declared(sentence: str, drops: list[str]) -> bool:
    marks = [m for m in (_norm(d) for d in drops) if len(m) >= MIN_CHARS]
    return any(m in sentence or sentence in m for m in marks)


def _update_errors(label: str, change: ChangedItem, drops: list[str]) -> list[str]:
    assert change.before is not None and change.after is not None
    old, new = change.before.model_dump(mode="json"), change.after.model_dump(mode="json")
    errors = []
    for field in sorted(k for k in new if k not in REFERENCE_FIELDS and new[k] != old.get(k)):
        for sentence in dropped_sentences(old.get(field), new[field]):
            if not _declared(sentence, drops):
                errors.append(
                    f"{label}: {change.item_id} {field} drops text the patch does not declare: "
                    f"「{sentence}」; keep it and change only what the DR or an upstream "
                    "change requires, or, if the DR requires the deletion, quote it in this "
                    "operation's drops"
                )
    return errors


def undeclared_drops(patch: RevisionPatch, changes: tuple[ChangedItem, ...]) -> list[str]:
    """Gate errors for every deletion the patch's `drops` do not declare."""
    by_item = {c.item_id: c for c in changes}
    by_section = {c.item_id.rsplit("#", 1)[1]: c for c in changes if c.op == "section"}
    errors: list[str] = []
    for n, op in enumerate(patch.operations, start=1):
        if op.op == "section":
            change = by_section.get(op.section.value if op.section else "")
        else:
            change = by_item.get(op.item_id or "")
        if change is None or op.op == "add":
            continue
        label = f"operation {n} ({op.op})"
        if op.op == "remove":
            if change.item_id not in op.drops:
                errors.append(
                    f"{label}: removing {change.item_id} is not declared; keep the item, or, "
                    f"if the DR requires the removal, put {change.item_id} in this "
                    "operation's drops"
                )
        else:
            errors.extend(_update_errors(label, change, op.drops))
    return errors
