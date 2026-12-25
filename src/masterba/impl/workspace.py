"""The generated repository under `projects/<id>/code/workspace/` (spec 44 sections 2.1, 4.2).

The scaffold is copied, not written by a model; code then adds one package per bounded
context. Agents change files only through `apply_changes`, which enforces who may write what.
"""

import hashlib
import re
import shutil
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from masterba.impl.agents import FileChanges
from masterba.impl.index import ScannedFile
from masterba.impl.paths import (
    MAX_FILE_CHARS,
    glob_match,
    is_junk,
    layer_of,
    path_problem,
    protected,
)
from masterba.impl.sandbox import tc_ids_in
from masterba.impl.stack import StackProfile
from masterba.models import CodeKind, DomainModel, Layer
from masterba.models.ids import DOMAIN_REF_PATTERN, ITEM_REF_PATTERN

LAYER_FOLDERS = ("domain", "application", "infrastructure", "interface")
SOURCE_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".mjs", ".py"})
_TRACE = re.compile(r"@trace\b(.*)")
_ITEM_REF = re.compile(ITEM_REF_PATTERN.strip("^$"))
_DOMAIN_REF = re.compile(DOMAIN_REF_PATTERN.strip("^$"))
HEADER_LINES = 5


class ChangeRefused(ValueError):
    """An agent tried to write a file its role may not write."""


def code_dir(project_path: Path) -> Path:
    return project_path / "code"


def workspace_dir(project_path: Path) -> Path:
    return code_dir(project_path) / "workspace"


def _ignore(folder: str, names: list[str]) -> set[str]:
    return {n for n in names if is_junk(n)}


def copy_scaffold(stack_dir: Path, workspace: Path) -> None:
    """Replace `workspace` with a fresh copy of the stack's scaffold."""
    if workspace.exists():
        shutil.rmtree(workspace)
    shutil.copytree(stack_dir / "scaffold", workspace, ignore=_ignore)


LINT_CONFIG = "*/eslint.config.*"


def refresh_lint_configs(stack_dir: Path, workspace: Path) -> list[str]:
    """Make the workspace's ESLint configs the scaffold's (spec 44 section 10.2).

    Every `*/eslint.config.*` file of the workspace is removed and the scaffold's are copied
    in; returns the paths whose content changed or that were removed or added.
    """
    changed: list[str] = []
    scaffold = stack_dir / "scaffold"
    wanted = {
        p.relative_to(scaffold).as_posix(): p
        for p in scaffold.rglob("eslint.config.*")
        if glob_match(p.relative_to(scaffold).as_posix(), LINT_CONFIG)
    }
    for path in sorted(workspace.rglob("eslint.config.*")):
        rel = path.relative_to(workspace).as_posix()
        if "node_modules" in path.parts or not glob_match(rel, LINT_CONFIG):
            continue
        if rel not in wanted:
            path.unlink()
            changed.append(rel)
    for rel, source in sorted(wanted.items()):
        target = workspace / rel
        if not target.exists() or target.read_bytes() != source.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            changed.append(rel)
    return changed


def refresh_scaffold_files(stack_dir: Path, workspace: Path, paths: Iterable[str]) -> list[str]:
    """Copy the scaffold's version of the listed files into the workspace (spec 44 10.12).

    Returns the paths whose content changed or that were added.
    """
    changed: list[str] = []
    scaffold = stack_dir / "scaffold"
    for rel in paths:
        source = scaffold / rel
        target = workspace / rel
        if source.is_file() and (not target.exists() or target.read_bytes() != source.read_bytes()):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            changed.append(rel)
    return changed


def add_context_folders(workspace: Path, profile: StackProfile, model: DomainModel) -> list[str]:
    """One package per context and layer, and its unit test folder; returns the files made."""
    rules = profile.workspace
    marker = rules.package_marker or ".gitkeep"
    made: list[str] = []
    for context in model.contexts:
        name = rules.folder(context.name)
        root = rules.context_root.format(context=name)
        tests = rules.unit_test_root.format(context=name)
        folders = [root, *(f"{root}/{layer}" for layer in LAYER_FOLDERS), tests]
        for folder in folders:
            path = workspace / folder / marker
            if folder == root and not rules.package_marker:
                continue  # a `.gitkeep` only where a folder would otherwise be empty
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
                made.append(f"{folder}/{marker}")
    return made


@dataclass(frozen=True)
class Role:
    """What one agent may write: test files only, or anything but test files."""

    name: str
    tests_only: bool


TEST_WRITER = Role("test-writer", tests_only=True)
CODER = Role("coder", tests_only=False)


# The placeholder of a secret hidden from the model (spec 30 and spec 44 10.14).
SECRET_TOKEN = re.compile(r"⟦SECRET-\d+⟧")


_GUARD_OVERRIDE = re.compile(r"\.?overrideGuard\s*\(|overrideProvider\s*\(\s*APP_GUARD")


def is_it_file(path: str) -> bool:
    """True for a file the integration step runs."""
    return ".it-spec." in path or "/it/" in path


def project_folders(profile: StackProfile) -> list[str]:
    """The top folders of the stack (`backend/`, `e2e/`, `frontend/`)."""
    rules = profile.workspace
    roots = (
        rules.context_root,
        rules.unit_test_root,
        rules.it_test_root,
        rules.frontend_root,
        rules.e2e_root,
    )
    return sorted({root.split("/", 1)[0] + "/" for root in roots})


def outside_project(profile: StackProfile, path: str) -> bool:
    """A source file beside the project folders, such as `src/App.ts` (spec 47 section 6.4)."""
    source = path.endswith((".ts", ".tsx", ".py", ".css"))
    return source and not path.startswith(tuple(project_folders(profile)))


def change_problems(profile: StackProfile, role: Role, changes: FileChanges) -> list[str]:
    problems: list[str] = []
    written = [f.path for f in changes.files]
    paths = written + list(changes.delete)
    if len(paths) != len(set(paths)):
        problems.append("a path is written or deleted twice")
    for path in paths:
        problem = path_problem(path)
        if problem:
            problems.append(problem)
            continue
        if path in written and outside_project(profile, path):
            problems.append(
                f"{path} is outside the project folders ({', '.join(project_folders(profile))}); "
                "write every path from the workspace root"
            )
        if protected(profile, path):
            problems.append(f"{path} is protected (manifests and lockfiles are fixed)")
        is_test = layer_of(profile, path) is Layer.TEST
        if role.tests_only and not is_test:
            problems.append(f"{path} is not in a test folder; the test writer writes tests only")
        if not role.tests_only and is_test:
            problems.append(f"{path} is a test file; the coder may not change tests")
    if role.name == TEST_WRITER.name:  # spec 44 10.40: end-to-end tests are the e2e writer's
        e2e = profile.workspace.e2e_root.rstrip("/") + "/"
        problems += [
            f"{path} is an end-to-end test; the test writer keeps every IT case in the IT folder "
            "and leaves e2e files to the e2e writer"
            for path in paths
            if path.startswith(e2e)
        ]
    problems += [
        f"{f.path} replaces a guard of the application ({match.group().strip()}): sign in "
        "through the real login and send the token, so the test meets the guard as a user does"
        for f in changes.files
        if role.tests_only and is_it_file(f.path) and (match := _GUARD_OVERRIDE.search(f.content))
    ]
    problems += [
        f"{f.path} is longer than {MAX_FILE_CHARS} characters"
        for f in changes.files
        if len(f.content) > MAX_FILE_CHARS
    ]
    problems += [
        f"{f.path} contains {match.group()}: that placeholder stands for a secret you cannot see; "
        "do not write it. Use a value of your own, or process.env.<NAME> for a real secret"
        for f in changes.files
        if (match := SECRET_TOKEN.search(f.content))
    ]
    return problems


def apply_changes(
    workspace: Path, profile: StackProfile, role: Role, changes: FileChanges
) -> list[str]:
    """Write and delete the files of an accepted answer; returns the paths touched."""
    problems = change_problems(profile, role, changes)
    if problems:
        raise ChangeRefused("; ".join(problems))
    root = workspace.resolve()
    touched: list[str] = []
    for item in changes.files:
        target = (workspace / item.path).resolve()
        if not target.is_relative_to(root):
            raise ChangeRefused(f"{item.path} leaves the workspace")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item.content, encoding="utf-8")
        touched.append(item.path)
    for path in changes.delete:
        target = (workspace / path).resolve()
        if target.is_relative_to(root) and target.is_file():
            target.unlink()
            touched.append(path)
    return touched


def workspace_files(workspace: Path) -> list[str]:
    """Every source file of the workspace, relative and sorted, without generated folders."""
    out: list[str] = []
    for path in workspace.rglob("*"):
        rel = path.relative_to(workspace).as_posix()
        if path.is_file() and not path.is_symlink() and not is_junk(rel):
            out.append(rel)
    return sorted(out)


def files_view(
    workspace: Path, paths: Iterable[str], limit: int | None = 120_000, skip: Collection[str] = ()
) -> str:
    """The files' contents in tagged blocks, until `limit` characters are used (None: all)."""
    blocks: list[str] = []
    used = 0
    left: list[str] = []
    for rel in paths:
        if rel in skip:
            continue
        path = workspace / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        block = f'<file path="{rel}">\n{text}\n</file>'
        if limit is not None and used + len(block) > limit:
            left.append(rel)
            continue
        used += len(block)
        blocks.append(block)
    if left:
        blocks.append(f"(not shown, over the size limit: {', '.join(left)})")
    return "\n".join(blocks)


def _header_refs(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    design: list[str] = []
    domain: list[str] = []
    for line in text.splitlines()[:HEADER_LINES]:
        found = _TRACE.search(line)
        if found:
            design += _ITEM_REF.findall(found[1])
            domain += _DOMAIN_REF.findall(found[1])
    return tuple(dict.fromkeys(design)), tuple(dict.fromkeys(domain))


def scan_workspace(workspace: Path, profile: StackProfile) -> list[ScannedFile]:
    """What code reads from each file: layer, kind, trace header and test case ids."""
    scanned: list[ScannedFile] = []
    for rel in workspace_files(workspace):
        data = (workspace / rel).read_bytes()
        text = data.decode("utf-8", errors="replace")
        layer = layer_of(profile, rel)
        if layer is Layer.TEST:
            kind = CodeKind.TEST
        elif Path(rel).suffix in SOURCE_SUFFIXES:
            kind = CodeKind.SOURCE
        else:
            kind = CodeKind.CONFIG
        design, domain = _header_refs(text) if kind is CodeKind.SOURCE else ((), ())
        scanned.append(
            ScannedFile(
                path=rel,
                sha256=hashlib.sha256(data).hexdigest(),
                kind=kind,
                layer=layer,
                design_refs=design,
                test_ids=tc_ids_in(text) if kind is CodeKind.TEST else (),
                domain_refs=domain,
            )
        )
    return scanned


def without_it_test(workspace: Path, cases: Iterable[str], files: Sequence[str]) -> list[str]:
    """The cases (IT) no integration test file is named after (spec 47 section 5.5)."""
    named = tests_naming(workspace, [p for p in files if is_it_file(p)])
    return [tc for tc in cases if tc not in named]


def tests_naming(workspace: Path, paths: Sequence[str]) -> set[str]:
    """The test case ids named in the given files."""
    found: set[str] = set()
    for rel in paths:
        path = workspace / rel
        if path.is_file():
            found.update(tc_ids_in(path.read_text(encoding="utf-8", errors="replace")))
    return found
