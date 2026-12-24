"""Spec 44 10.21: the files an error names are shown first, with their neighbours."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from masterba.impl import load_profile
from masterba.impl.agents import FileChanges, FileWrite
from masterba.impl.stack import STACKS_DIR
from masterba.team.impl_loop import dangling_deletes, named_files, shrunk_rewrites


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_named_file_comes_first_with_its_importers_and_imports(tmp_path: Path) -> None:
    write(
        tmp_path,
        "backend/src/personnel/interface/personnel.module.ts",
        "import { Factory } from '../application/factory';\nexport class M {}\n",
    )
    write(tmp_path, "backend/src/personnel/application/factory.ts", "export class Factory {}\n")
    write(
        tmp_path,
        "backend/src/app.module.ts",
        "import { M } from './personnel/interface/personnel.module';\n",
    )
    write(tmp_path, "backend/src/other/unrelated.ts", "export const x = 1;\n")
    write(
        tmp_path,
        "backend/test/unit/personnel/m.spec.ts",
        "import { M } from '../../../src/personnel/interface/personnel.module';\n",
    )
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    feedback = [
        "src/personnel/interface/personnel.module.ts(156,9): error TS2345: Argument of type "
        "'ActorClaims' is not assignable"
    ]
    shown = named_files(cast(Any, ctx), feedback)
    assert shown[0] == "backend/src/personnel/interface/personnel.module.ts"
    assert "backend/src/app.module.ts" in shown  # imports the named file
    assert "backend/src/personnel/application/factory.ts" in shown  # imported by it
    assert "backend/src/other/unrelated.ts" not in shown
    assert "backend/test/unit/personnel/m.spec.ts" not in shown  # tests are not neighbours
    assert named_files(cast(Any, ctx), ["nothing named here"]) == []


def test_a_class_the_feedback_names_is_shown_with_its_declaring_file(tmp_path: Path) -> None:
    """Spec 44 10.23: the blocker names `DepartmentOrmEntity`, not its path."""
    write(
        tmp_path,
        "backend/src/org/infrastructure/department.orm-entity.ts",
        "@Entity()\nexport class DepartmentOrmEntity {\n  id!: string;\n}\n",
    )
    write(tmp_path, "backend/src/org/other.ts", "export class Unrelated {}\n")
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    shown = named_files(cast(Any, ctx), ["SEC-06: casts DepartmentOrmEntity twice to guess fields"])
    assert shown == ["backend/src/org/infrastructure/department.orm-entity.ts"]


def test_importers_of_a_path_named_file_come_before_those_of_a_named_class(tmp_path: Path) -> None:
    """Spec 44 10.24: the module that imports the named file is not pushed out by service files."""
    write(tmp_path, "backend/src/p/scope.ts", "export const scope = 1;\n")
    write(tmp_path, "backend/src/p/interface/p.module.ts", "import { scope } from '../scope';\n")
    write(tmp_path, "backend/src/p/repo.ts", "export class EmployeeRepository {}\n")
    for n in range(10):
        write(
            tmp_path,
            f"backend/src/p/application/a{n}.ts",
            "import { EmployeeRepository } from '../repo';\n",
        )
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    shown = named_files(
        cast(Any, ctx), ["src/p/scope.ts has 0% coverage; EmployeeRepository is used"]
    )
    assert shown[:2] == ["backend/src/p/scope.ts", "backend/src/p/repo.ts"]
    assert shown[2] == "backend/src/p/interface/p.module.ts"


def test_a_delete_that_leaves_an_importer_is_refused(tmp_path: Path) -> None:
    write(tmp_path, "backend/src/p/scope.ts", "export const scope = 1;\n")
    write(tmp_path, "backend/src/p/p.module.ts", "import { scope } from './scope';\n")
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    gone = FileChanges(delete=["backend/src/p/scope.ts"])
    assert dangling_deletes(cast(Any, ctx), gone) == [
        "backend/src/p/p.module.ts still imports backend/src/p/scope.ts, which you delete; "
        "change backend/src/p/p.module.ts in the same answer"
    ]
    fixed = FileChanges(
        delete=["backend/src/p/scope.ts"],
        files=[FileWrite(path="backend/src/p/p.module.ts", content="export const x = 1;\n")],
    )
    assert dangling_deletes(cast(Any, ctx), fixed) == []


def test_a_long_file_rewritten_much_shorter_is_refused(tmp_path: Path) -> None:
    """Spec 44 10.26: the coder keeps the rest of the file."""
    rel = "backend/src/p/client.ts"
    write(tmp_path, rel, "".join(f"export const a{n} = {n};\n" for n in range(100)))
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    short = FileChanges(files=[FileWrite(path=rel, content="export const a = 1;\n")])
    assert shrunk_rewrites(cast(Any, ctx), short) == [
        f"{rel} would shrink from 100 to 1 lines; change only what the failure needs and "
        "keep the rest of the file"
    ]
    kept = FileChanges(
        files=[FileWrite(path=rel, content="".join(f"export const a{n} = 1;\n" for n in range(90)))]
    )
    assert shrunk_rewrites(cast(Any, ctx), kept) == []
    new_file = FileChanges(files=[FileWrite(path="backend/src/p/new.ts", content="x\n")])
    assert shrunk_rewrites(cast(Any, ctx), new_file) == []


def test_the_api_that_a_screen_file_calls_is_shown_with_it(tmp_path: Path) -> None:
    """Spec 44 10.30: the client and the login controller are seen together."""
    from masterba.team.impl_briefs import api_counterparts

    write(
        tmp_path,
        "frontend/src/api/client.ts",
        "export const login = () => fetch('/access-control/login');\n",
    )
    write(
        tmp_path,
        "backend/src/access/interface/login.controller.ts",
        "@Controller('access-control')\nexport class C { @Post('login') login() {} }\n",
    )
    write(
        tmp_path,
        "backend/src/other/interface/other.controller.ts",
        "@Controller('reports')\nexport class R {}\n",
    )
    ctx = SimpleNamespace(workspace=tmp_path, profile=load_profile(STACKS_DIR, "nestjs-react"))
    shown = api_counterparts(cast(Any, ctx), [])
    assert shown == ["backend/src/access/interface/login.controller.ts"]
