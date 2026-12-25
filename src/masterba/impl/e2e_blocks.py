"""The tests inside a Playwright file, one by one (spec 47 section 6.7); no model is asked."""

import re
from collections.abc import Collection

from masterba.impl.sandbox import tc_ids_in

_OPEN = re.compile(r"^([ \t]*)test(?:\.\w+)*\(", re.MULTILINE)
_TITLE_LINES = 3
_OFF = re.compile(r"\btest(?:\.describe)?\.(skip|fixme|fail|only)\b")


def blocks_of(text: str) -> dict[tuple[str, ...], tuple[int, int]]:
    """Case ids -> where their test starts and ends. A test whose end is not clear, or whose ids
    another test names too, is left out."""
    found: dict[tuple[str, ...], tuple[int, int]] = {}
    twice: set[tuple[str, ...]] = set()
    for match in _OPEN.finditer(text):
        first = text.find("\n", match.start())
        close = re.compile(rf"^{match[1]}\}}(?:, *[\w.]+)?\);?[ \t]*$", re.MULTILINE)
        one_line = text[match.start() : first if first >= 0 else len(text)]
        if re.search(r"\}\);?\s*$", one_line):
            end = match.start() + len(one_line)
        else:
            closing = close.search(text, match.end())
            following = _OPEN.search(text, match.end())
            if closing is None or (following and following.start() < closing.start()):
                continue
            end = closing.end()
        head = "\n".join(text[match.start() : end].split("\n")[:_TITLE_LINES])
        ids = tc_ids_in(head)
        if not ids:
            continue
        if ids in found:
            twice.add(ids)
        found[ids] = (match.start(), end)
    return {ids: span for ids, span in found.items() if ids not in twice}


def keep_tests(old: str, new: str, passing: Collection[str]) -> tuple[str, list[str]]:
    """`new` with the old body of every test whose cases all pass, and the ids put back."""
    before, after = blocks_of(old), blocks_of(new)
    kept: list[str] = []
    for ids, (start, end) in sorted(after.items(), key=lambda b: -b[1][0]):
        if ids not in before or not set(ids) <= set(passing):
            continue
        body = old[slice(*before[ids])]
        if body != new[start:end]:
            new = new[:start] + body + new[end:]
            kept += ids
    return new, sorted(kept)


def weakened(path: str, old: str, new: str) -> list[str]:
    """Why a corrected file checks less than before: a test switched off or without a check."""
    problems: list[str] = []
    if len(_OFF.findall(new)) > len(_OFF.findall(old)):
        problems.append(
            f"{path}: do not switch a test off (skip, fixme, fail, only); correct it, or name "
            "the fault of the app in `note`"
        )
    before, after = blocks_of(old), blocks_of(new)
    for ids in before.keys() & after.keys():
        if "expect" in old[slice(*before[ids])] and "expect" not in new[slice(*after[ids])]:
            problems.append(f"{path}: {', '.join(ids)} checks nothing any more; keep its check")
    return sorted(problems)


__all__ = ["keep_tests", "blocks_of", "weakened"]
