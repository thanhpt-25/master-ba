"""The `ui` code gate (spec 46 section 10): generated screens use the stack's design kit.

It acts only on a workspace that has the kit, and only on touched frontend files outside the
kit folder, so a backend slice or a stack without a kit is never blocked.
"""

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from masterba.impl.code_gates import GateReport, is_test_file
from masterba.impl.stack import StackProfile

KIT_FOLDER = "ui"
KIT_STYLES = ("tokens.css", "base.css")
SCREEN_SUFFIXES = ("Page.tsx", "Screen.tsx", "View.tsx")
_STYLE_ATTR = re.compile(r"\bstyle\s*=\s*[{\"']")
_RAW = re.compile(r"<(table|button|input|select|textarea)\b([^>]*)")
_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(")
_FETCH = re.compile(r"\bfetch\(|\bapi\.|\buseEffect\(|\buseQuery\(")
# A column of a `Table`: its key, its header and, when it has one, how it shows a row.
_COLUMN = re.compile(
    r"\bkey:\s*['\"](\w+(?:Code|Id))['\"]\s*,\s*header:\s*['\"]([^'\"]*)['\"]"
    r"(?:\s*,\s*render:\s*\([^)]*\)\s*=>\s*([^,}\n]+))?"
)
_SAYS_CODE = re.compile(r"コード|番号|ID|ＩＤ|No\b|№|\bcode\b|\bid\b", re.IGNORECASE)
_FEEDBACK = ("Spinner", "Notice", "EmptyState", "Table")


def _kit_imports(text: str) -> bool:
    return bool(re.search(r"from\s+['\"][^'\"]*\bui(?:/[^'\"]*)?['\"]", text))


def _uses_kit_name(text: str, names: Iterable[str]) -> bool:
    return any(re.search(rf"<{n}\b", text) for n in names)


def _screens(profile: StackProfile, paths: Iterable[str]) -> list[str]:
    root = profile.workspace.frontend_root.rstrip("/") + "/"
    kit = f"{root}{KIT_FOLDER}/"
    return [
        p for p in paths if p.startswith(root) and not p.startswith(kit) and not is_test_file(p)
    ]


def _check_tsx(path: str, text: str, report: GateReport) -> None:
    has_field = bool(re.search(r"\bField\b", text))
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{path}:{number}"
        if _STYLE_ATTR.search(line):
            report.problems.append(
                f"{where}: inline style; use the kit parts and the classes of base.css"
            )
        for match in _RAW.finditer(line):
            tag, rest = match.group(1), match.group(2)
            if tag == "table":
                report.problems.append(f"{where}: a raw <table>; use the kit's Table")
            elif tag == "button":
                report.problems.append(f"{where}: a raw <button>; use the kit's Button")
            elif tag == "input" and "hidden" not in rest:
                report.problems.append(f"{where}: a raw <input>; use the kit's Field")
            elif tag in ("select", "textarea") and not has_field:
                report.problems.append(
                    f"{where}: a raw <{tag}>; give it to the kit's Field as its control"
                )
        if _COLOUR.search(line):
            report.problems.append(f"{where}: a colour literal; use a token (var(--color-*))")
    for match in _COLUMN.finditer(text):
        key, header, shown = match.groups()
        raw = shown is None or re.fullmatch(rf"\w+\.{key}(\s*\?\?.*)?", shown.strip())
        if raw and not _SAYS_CODE.search(header):
            number = text.count("\n", 0, match.start()) + 1
            report.advisories.append(
                f"{path}:{number}: the column {header} shows `{key}` as it is; show the name, "
                "unless the design asks for the code (UI-07)"
            )
    if path.endswith(SCREEN_SUFFIXES):
        if not _kit_imports(text):
            report.advisories.append(f"{path}: a screen that uses no part of the design kit")
        elif _FETCH.search(text) and not _uses_kit_name(text, _FEEDBACK):
            report.advisories.append(
                f"{path}: loads data but shows no Spinner, Notice or EmptyState (loading, "
                "error and empty states)"
            )


def _check_css(path: str, text: str, report: GateReport) -> None:
    for number, line in enumerate(text.splitlines(), 1):
        if _COLOUR.search(line):
            report.problems.append(
                f"{path}:{number}: a colour literal; use a token (var(--color-*))"
            )


def check_ui(workspace: Path, profile: StackProfile, paths: Iterable[str]) -> GateReport:
    """Spec 46 section 10: the blocking rules of the kit and the advisories on screens."""
    report = GateReport()
    root = profile.workspace.frontend_root.rstrip("/")
    if not (workspace / root / KIT_FOLDER / "index.ts").is_file():
        return report
    touched = _screens(profile, paths)
    if not touched:
        return report
    main = workspace / root / "main.tsx"
    if main.is_file():
        text = main.read_text(encoding="utf-8", errors="replace")
        missing = [s for s in KIT_STYLES if f"{KIT_FOLDER}/{s}" not in text]
        if missing:
            report.problems.append(
                f"{root}/main.tsx: import the kit stylesheets "
                f"({', '.join(f'./{KIT_FOLDER}/{s}' for s in missing)})"
            )
    for path in touched:
        file = workspace / path
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        suffix = PurePosixPath(path).suffix
        if suffix == ".tsx":
            _check_tsx(path, text, report)
        elif suffix == ".css":
            _check_css(path, text, report)
    return report


__all__ = ["check_ui"]
