"""Spec 44 10.21: the files an error names are shown first, with their neighbours."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from masterba.impl import load_profile
from masterba.impl.stack import STACKS_DIR
from masterba.team.impl_loop import named_files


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
