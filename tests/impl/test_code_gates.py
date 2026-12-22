from pathlib import Path

import pytest

from implhelpers import run
from masterba.impl.code_gates import (
    check_coverage,
    check_imports,
    check_secrets,
    check_size,
    check_tests_untouched,
    check_trace,
    imports_of,
    is_test_file,
    package_of,
    snapshot,
)
from masterba.impl.sandbox import SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.impl.workspace import workspace_files

NEST = load_profile(STACKS_DIR, "nestjs-react")
FASTAPI = load_profile(STACKS_DIR, "fastapi-react")
REF = "DOC-DETAIL_DESIGN-0001#item.1"


def write(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return sorted(files)


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_each_scaffold_passes_the_static_gates(profile_id: str) -> None:
    profile = load_profile(STACKS_DIR, profile_id)
    scaffold = STACKS_DIR / profile_id / "scaffold"
    files = workspace_files(scaffold)
    assert check_imports(scaffold, profile, files).problems == []
    assert check_secrets(scaffold, profile, files).problems == []
    before = snapshot(scaffold, files)
    assert check_trace(scaffold, profile, files, set(), set(), before).problems == []


def test_typescript_layers_and_dependencies(tmp_path: Path) -> None:
    paths = write(
        tmp_path,
        {
            "backend/src/orders/domain/order.ts": (
                f"// @trace {REF}\n"
                "import { Entity } from 'typeorm';\n"
                "import { randomUUID } from 'node:crypto';\n"
                "import { EventEmitter } from 'events';\n"
                "import { Money } from './money';\n"
            ),
            "backend/src/orders/domain/money.ts": f"// @trace {REF}\nexport class Money {{}}\n",
            "backend/src/orders/application/place.ts": (
                f"// @trace {REF}\n"
                "import { OrmOrders } from '../infrastructure/orm-orders';\n"
                "import { Order } from '../domain/order';\n"
                "import _ from 'lodash';\n"
                "const x = require('../../../../../etc/passwd');\n"
            ),
            "backend/src/orders/infrastructure/orm-orders.ts": (
                f"// @trace {REF}\nimport {{ Repository }} from 'typeorm';\n"
                "import { Injectable } from '@nestjs/common/decorators';\n"
                "export {\n  Order,\n} from '../domain/order';\n"
            ),
        },
    )
    problems = check_imports(tmp_path, NEST, paths).problems
    assert problems == [
        "backend/src/orders/application/place.ts:2: the application layer may not import the "
        "infrastructure layer (../infrastructure/orm-orders)",
        "backend/src/orders/application/place.ts:4: 'lodash' is not an allowed dependency of "
        "nestjs-react",
        "backend/src/orders/application/place.ts:5: import '../../../../../etc/passwd' leaves "
        "the workspace",
        "backend/src/orders/domain/order.ts:2: the domain layer may not import 'typeorm' "
        "(no framework, ORM or HTTP package in the domain)",
    ]
    exported = imports_of(tmp_path, NEST, "backend/src/orders/infrastructure/orm-orders.ts")
    assert [i.local for i in exported if i.local] == ["backend/src/orders/domain/order.ts"]


def test_python_layers_dependencies_and_import_names(tmp_path: Path) -> None:
    paths = write(
        tmp_path,
        {
            "backend/app/orders/__init__.py": "",
            "backend/app/orders/domain/__init__.py": "",
            "backend/app/orders/domain/order.py": (
                f"# @trace {REF}\nimport uuid\nfrom sqlalchemy import Column\nfrom . import money\n"
            ),
            "backend/app/orders/domain/money.py": f"# @trace {REF}\n",
            "backend/app/orders/application/place.py": (
                f"# @trace {REF}\nimport jwt\nimport requests\n"
                "from app.orders.infrastructure.orm import OrmOrders\n"
                "from ..domain.order import Order\n"
                "from ..... import beyond\n"
            ),
            "backend/app/orders/infrastructure/orm.py": (
                f"# @trace {REF}\nfrom starlette.requests import Request\n"
                "from app.orders.domain import order\n"
            ),
            "backend/app/broken.py": "def (:\n",
        },
    )
    problems = check_imports(tmp_path, FASTAPI, paths).problems
    assert problems == [
        "backend/app/orders/application/place.py:3: 'requests' is not an allowed dependency of "
        "fastapi-react",
        "backend/app/orders/application/place.py:4: the application layer may not import the "
        "infrastructure layer (app.orders.infrastructure.orm)",
        "backend/app/orders/application/place.py:6: import '.....' leaves the workspace",
        "backend/app/orders/domain/order.py:3: the domain layer may not import 'sqlalchemy' "
        "(no framework, ORM or HTTP package in the domain)",
    ]
    found = imports_of(tmp_path, FASTAPI, "backend/app/orders/domain/order.py")
    assert [i.local for i in found] == [None, None, "backend/app/orders/domain/money.py"]
    assert imports_of(tmp_path, FASTAPI, "README.md") == []
    assert package_of("@nestjs/common/decorators") == "@nestjs/common"
    assert package_of("react-dom/client") == "react-dom"


def test_trace_headers(tmp_path: Path) -> None:
    before = {"backend/src/app.module.ts": "// @trace scaffold\nexport class AppModule {}\n"}
    paths = write(
        tmp_path,
        {
            **before,
            "backend/src/orders/domain/order.ts": "export class Order {}\n",
            "backend/src/orders/domain/line.ts": "// @trace see the design\n",
            "backend/src/orders/domain/fake.ts": "// @trace scaffold\n",
            "backend/src/orders/domain/ok.ts": f"// @trace {REF}, BC-01#aggregate.1\n",
            "backend/src/orders/domain/bad.ts": (
                "// @trace DOC-DETAIL_DESIGN-0001#item.9, BC-01#aggregate.7\n"
            ),
            "backend/src/orders/domain/empty.ts": "\n",
            "backend/src/env.d.ts": "declare const x: string;\n",
            "backend/test/unit/orders/order.spec.ts": "it('x', () => 0);\n",
            "backend/README.md": "notes\n",
        },
    )
    report = check_trace(tmp_path, NEST, paths, {REF}, {"BC-01#aggregate.1"}, before)
    assert report.problems == [
        "backend/src/orders/domain/bad.ts: @trace names DOC-DETAIL_DESIGN-0001#item.9, "
        "which does not exist",
        "backend/src/orders/domain/bad.ts: @trace names BC-01#aggregate.7, which does not exist",
        "backend/src/orders/domain/fake.ts: the @trace header names no design item",
        "backend/src/orders/domain/line.ts: the @trace header names no design item",
        "backend/src/orders/domain/order.ts: no @trace header in the first 5 lines "
        "(name the design items it implements)",
    ]


def test_tests_untouched_and_test_files() -> None:
    assert check_tests_untouched({"a": "1", "b": "2"}, {"a": "1", "c": "3"}).problems == [
        "b: a test file changed after the red step",
        "c: a test file changed after the red step",
    ]
    assert is_test_file("backend/test/unit/o/order.spec.ts")
    assert is_test_file("backend/test/it/order.it-spec.ts")
    assert is_test_file("frontend/src/App.test.tsx")
    assert is_test_file("backend/tests/unit/o/test_order.py")
    assert not is_test_file("backend/tests/unit/o/fakes.py")


def test_secrets_block_and_personal_data_advises(tmp_path: Path) -> None:
    paths = write(
        tmp_path,
        {
            "backend/src/config.ts": "export const key = 'AKIAABCDEFGHIJKLMNOP';\n",
            "backend/src/auth.ts": "const password = 'hunter2hunter2';\nconst m = 'a@b.co.jp';\n",
            "backend/test/unit/a/auth.spec.ts": "const password = 'hunter2hunter2';\n",
        },
    )
    report = check_secrets(tmp_path, NEST, paths)
    assert [p.split(":")[0] for p in report.problems] == [
        "backend/src/auth.ts",
        "backend/src/config.ts",
    ]
    assert "aws_key" in report.problems[1]
    assert report.advisories == [
        "backend/src/auth.ts:2: looks like personal data (email)",
        "backend/test/unit/a/auth.spec.ts:1: a password or secret in test data",
    ]


def test_coverage_per_touched_file_of_the_covered_layers() -> None:
    result = SandboxResult(
        step=SandboxStep.COVERAGE,
        exit_code=0,
        coverage={
            "backend/src/o/domain/order.ts": 62.5,
            "backend/src/o/application/place.ts": 100.0,
            "backend/src/o/infrastructure/orm.ts": 0.0,
        },
    )
    touched = [
        "backend/src/o/domain/order.ts",
        "backend/src/o/domain/types.ts",  # not in the report: not instrumented
        "backend/src/o/application/place.ts",
        "backend/src/o/infrastructure/orm.ts",
        "backend/test/unit/o/order.spec.ts",
    ]
    report = check_coverage(NEST, result, touched, "")
    assert report.problems == [
        "backend/src/o/domain/order.ts: line coverage 62.5% is under 80% (domain layer); add "
        "the code paths the tests reach, or remove code no test case needs"
    ]
    failed = run(SandboxStep.COVERAGE, failed=["TC-UT-0001"])
    assert check_coverage(NEST, failed, touched, "boom").problems == [
        "the coverage run failed: boom"
    ]


def test_size_is_advisory(tmp_path: Path) -> None:
    body = "\n".join("    x = 1" for _ in range(65))
    ts_body = "\n".join("    x++;" for _ in range(65))
    paths = write(
        tmp_path,
        {
            "backend/app/o/domain/big.py": f"def long() -> None:\n{body}\n",
            "backend/src/o/domain/big.ts": (
                f"export class A {{\n  run(): void {{\n{ts_body}\n  }}\n}}\n" + "// filler\n" * 400
            ),
        },
    )
    advisories = check_size(tmp_path, NEST, paths).advisories
    assert "backend/src/o/domain/big.ts: function run has 67 lines (over 60)" in advisories
    assert any(a.startswith("backend/src/o/domain/big.ts: 4") for a in advisories)
    assert check_size(tmp_path, FASTAPI, paths).advisories[0] == (
        "backend/app/o/domain/big.py: function long has 66 lines (over 60)"
    )


def test_a_string_ending_in_import_is_not_a_bare_import(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "e2e/tests/system.e2e.ts": (
                "const done = r.url().endsWith('/migration/import') && r.request().method();\n"
                "import 'reflect-metadata';\n"
                "const x = 1; import './setup';\n"
            ),
        },
    )
    found = imports_of(tmp_path, NEST, "e2e/tests/system.e2e.ts")
    assert [i.target for i in found] == ["reflect-metadata", "./setup"]


def test_a_controller_may_not_declare_its_own_request_user(tmp_path: Path) -> None:
    from masterba.impl.code_gates import check_auth_contract

    own = "backend/src/workforce/interface/employee.controller.ts"
    ident = "backend/src/identity/interface/jwt-auth.guard.ts"
    paths = write(
        tmp_path,
        {
            own: "type Req = { user?: { userId?: string } };\n",
            ident: "export interface AuthenticatedRequest { user?: TokenClaims }\n",
            "backend/src/workforce/interface/ok.controller.ts": (
                "import { AuthenticatedRequest } from '../../identity/interface/jwt-auth.guard';\n"
            ),
            "backend/src/workforce/application/a.ts": "type U = { user: { id: string } };\n",
        },
    )
    report = check_auth_contract(tmp_path, NEST, paths)
    assert len(report.problems) == 1
    assert f"{own}:1" in report.problems[0]
    assert "TokenClaims" in report.problems[0]
    assert check_auth_contract(tmp_path, FASTAPI, paths).problems == []


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_each_scaffold_passes_the_auth_contract(profile_id: str) -> None:
    from masterba.impl.code_gates import check_auth_contract

    profile = load_profile(STACKS_DIR, profile_id)
    scaffold = STACKS_DIR / profile_id / "scaffold"
    assert check_auth_contract(scaffold, profile, workspace_files(scaffold)).problems == []
