"""Edits of part of a file in place of the whole file (spec 72 section 2); no model is asked.

The coder may answer with `edits` (`path`, `old`, `new`). Code turns them into whole files
before anything is checked or written, so the gates, the workspace rules and the review see
what they saw before. An answer with an edit that cannot be applied writes nothing.
"""

from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from masterba.impl.agents import CodeChanges, CodeEdits, FileEdit, FileWrite

SEND_WHOLE = "nothing of this answer was written; send {path} whole in `files`"


def _inside(workspace: Path, path: str) -> Path | None:
    root = workspace.resolve()
    target = (workspace / path).resolve()
    return target if target.is_relative_to(root) and target != root else None


def _edited(path: str, text: str, edits: list[FileEdit]) -> tuple[str, list[str]]:
    """The file after its edits in order, or the problems of the edits that do not apply."""
    problems: list[str] = []
    for number, edit in enumerate(edits, 1):
        found = text.count(edit.old)
        if found == 1:
            text = text.replace(edit.old, edit.new, 1)
            continue
        where = "is not in the file" if found == 0 else f"occurs {found} times in the file"
        problems.append(
            f"edit {number} of {path}: its old text {where}; " + SEND_WHOLE.format(path=path)
        )
        break  # the later edits were written against the text this one should have left
    return text, problems


def resolve_edits(
    workspace: Path, changes: CodeChanges, secrets: Callable[[str], str] = lambda t: t
) -> tuple[CodeChanges, list[str], int]:
    """The answer with its edits as whole files, the problems, and the number of edited files.

    `secrets` masks the secrets of a file's text as the model saw them (the answer still has
    them as tokens); the written text gets them back where they already were (spec 44 10.41).
    With a problem, the answer is returned without its edits, for the loop to refuse.
    """
    if not isinstance(changes, CodeEdits) or not changes.edits:
        return changes, [], 0
    whole = {f.path for f in changes.files}
    by_path: dict[str, list[FileEdit]] = defaultdict(list)
    for edit in changes.edits:
        by_path[edit.path].append(edit)
    problems: list[str] = []
    written: list[FileWrite] = []
    for path, edits in by_path.items():
        target = _inside(workspace, path)
        if path in whole:
            problems.append(f"{path} is both in `files` and in `edits`; send it once")
        elif target is None or not target.is_file():
            problems.append(f"{path} does not exist: a new file goes whole in `files`")
        else:
            source = target.read_text(encoding="utf-8", errors="replace")
            text, wrong = _edited(path, secrets(source), edits)
            problems += wrong
            if not wrong:
                written.append(FileWrite(path=path, content=text))
    if problems:
        return changes.model_copy(update={"edits": []}), problems, 0
    update = {"files": [*changes.files, *written], "edits": []}
    return changes.model_copy(update=update), [], len(written)


__all__ = ["SEND_WHOLE", "resolve_edits"]
