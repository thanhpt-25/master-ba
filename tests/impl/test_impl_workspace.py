from pathlib import Path

import pytest

from masterba.impl.agents import FileChanges, FileWrite
from masterba.impl.paths import glob_match, layer_of, path_problem
from masterba.impl.stack import STACKS_DIR, conventions, load_profile
from masterba.impl.workspace import (
    CODER,
    TEST_WRITER,
    ChangeRefused,
    add_context_folders,
    apply_changes,
    change_problems,
    copy_scaffold,
    files_view,
    refresh_lint_configs,
    scan_workspace,
    workspace_files,
)
from masterba.models import BoundedContext, CodeKind, DomainModel, Layer

NEST = load_profile(STACKS_DIR, "nestjs-react")
FASTAPI = load_profile(STACKS_DIR, "fastapi-react")


@pytest.mark.parametrize(
    ("path", "glob", "hit"),
    [
        ("backend/src/a/domain/x.ts", "backend/src/*/domain/**", True),
        ("backend/src/a/b/domain/x.ts", "backend/src/*/domain/**", False),
        ("backend/src/main.ts", "backend/src/*.ts", True),
        ("backend/src/a/main.ts", "backend/src/*.ts", False),
        ("frontend/src/App.test.tsx", "frontend/src/**/*.test.tsx", True),
        ("frontend/package.json", "*/package.json", True),
        ("backend/requirements-dev.txt", "backend/requirements*.txt", True),
        ("x.py", "?.py", True),
    ],
)
def test_glob_match(path: str, glob: str, hit: bool) -> None:
    assert glob_match(path, glob) is hit


def test_layers_put_tests_first() -> None:
    assert layer_of(NEST, "frontend/src/LoginPage.test.tsx") is Layer.TEST
    assert layer_of(NEST, "frontend/src/LoginPage.tsx") is Layer.FRONTEND
    assert layer_of(NEST, "backend/src/orders/domain/order.ts") is Layer.DOMAIN
    assert layer_of(FASTAPI, "backend/app/orders/application/list_orders.py") is Layer.APPLICATION
    assert layer_of(NEST, "README.md") is Layer.OTHER


@pytest.mark.parametrize(
    "path",
    ["", "/etc/passwd", "../x", "a/../b", "a//b", "node_modules/x.js", ".git/config", "a\\b", " a"],
)
def test_unsafe_paths_are_refused(path: str) -> None:
    assert path_problem(path) is not None


def test_scaffold_copy_skips_generated_folders(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    copy_scaffold(STACKS_DIR / "fastapi-react", workspace)
    files = workspace_files(workspace)
    assert "backend/app/main.py" in files
    assert not any("__pycache__" in f or "node_modules" in f or ".ruff_cache" in f for f in files)
    (workspace / "stale.txt").write_text("x")
    copy_scaffold(STACKS_DIR / "fastapi-react", workspace)
    assert not (workspace / "stale.txt").exists()


def _model(*names: str) -> DomainModel:
    return DomainModel(
        contexts=[BoundedContext(id=f"BC-{n:02d}", name=name) for n, name in enumerate(names, 1)]
    )


def test_context_folders_follow_the_stack(tmp_path: Path) -> None:
    made = add_context_folders(tmp_path, FASTAPI, _model("order_history"))
    assert "backend/app/order_history/__init__.py" in made
    assert "backend/app/order_history/domain/__init__.py" in made
    assert "backend/tests/unit/order_history/__init__.py" in made
    assert add_context_folders(tmp_path, FASTAPI, _model("order_history")) == []
    nest = add_context_folders(tmp_path / "n", NEST, _model("order_history"))
    assert "backend/src/order-history/domain/.gitkeep" in nest
    assert "backend/test/unit/order-history/.gitkeep" in nest
    assert not any(p == "backend/src/order-history/.gitkeep" for p in nest)


def _changes(*paths: str, delete: tuple[str, ...] = ()) -> FileChanges:
    return FileChanges(files=[FileWrite(path=p, content="x") for p in paths], delete=list(delete))


def test_each_role_writes_only_its_files(tmp_path: Path) -> None:
    test = "backend/test/unit/orders/order.spec.ts"
    code = "backend/src/orders/domain/order.ts"
    assert change_problems(NEST, TEST_WRITER, _changes(test)) == []
    assert change_problems(NEST, CODER, _changes(code)) == []
    assert "test writer writes tests only" in change_problems(NEST, TEST_WRITER, _changes(code))[0]
    assert "may not change tests" in change_problems(NEST, CODER, _changes(test))[0]
    assert "may not change tests" in change_problems(NEST, CODER, _changes(delete=(test,)))[0]
    assert "protected" in change_problems(NEST, CODER, _changes("backend/package.json"))[0]
    assert (
        "outside the project folders (backend/, e2e/, frontend/)"
        in (change_problems(NEST, CODER, _changes("src/App.ts"))[0])
    )
    assert "twice" in change_problems(NEST, CODER, _changes(code, code))[0]
    big = FileChanges(files=[FileWrite(path=code, content="x" * 70_000)])
    assert "longer than" in change_problems(NEST, CODER, big)[0]
    with pytest.raises(ChangeRefused):
        apply_changes(tmp_path, NEST, CODER, _changes("../escape.ts"))


def test_apply_writes_and_deletes(tmp_path: Path) -> None:
    code = "backend/src/orders/domain/order.ts"
    assert apply_changes(tmp_path, NEST, CODER, _changes(code)) == [code]
    assert (tmp_path / code).read_text() == "x"
    assert apply_changes(tmp_path, NEST, CODER, _changes(delete=(code, "missing.ts"))) == [code]
    assert not (tmp_path / code).exists()


def test_files_view_stops_at_the_limit(tmp_path: Path) -> None:
    (tmp_path / "a.ts").write_text("a" * 50)
    (tmp_path / "b.ts").write_text("b" * 50)
    view = files_view(tmp_path, ["a.ts", "b.ts", "gone.ts"], limit=100)
    assert '<file path="a.ts">' in view
    assert "not shown, over the size limit: b.ts" in view


def test_scan_reads_trace_headers_and_test_ids(tmp_path: Path) -> None:
    code = tmp_path / "backend/src/orders/domain/order.ts"
    code.parent.mkdir(parents=True)
    code.write_text(
        "// @trace DOC-DETAIL_DESIGN-0001#item.5, BC-01#aggregate.1\nexport class Order {}\n"
    )
    spec = tmp_path / "backend/test/unit/orders/order.spec.ts"
    spec.parent.mkdir(parents=True)
    spec.write_text(
        "it('TC-UT-0005 lists orders', () => {});\n// @trace DOC-DETAIL_DESIGN-0001#item.9\n"
    )
    (tmp_path / "README.md").write_text("# app")
    found = {f.path: f for f in scan_workspace(tmp_path, NEST)}
    order = found["backend/src/orders/domain/order.ts"]
    assert (order.kind, order.layer) == (CodeKind.SOURCE, Layer.DOMAIN)
    assert order.design_refs == ("DOC-DETAIL_DESIGN-0001#item.5",)
    assert order.domain_refs == ("BC-01#aggregate.1",)
    test = found["backend/test/unit/orders/order.spec.ts"]
    assert (test.kind, test.test_ids, test.design_refs) == (CodeKind.TEST, ("TC-UT-0005",), ())
    assert found["README.md"].kind is CodeKind.CONFIG


def test_every_stack_has_conventions() -> None:
    for profile in ("nestjs-react", "fastapi-react"):
        text = conventions(STACKS_DIR, profile)
        assert "@trace" in text and "TC" in text
    assert conventions(STACKS_DIR, "nope") == ""


def test_every_stack_gives_the_default_error_statuses() -> None:
    """A design that names no status leaves no gap for the readiness review (spec 52)."""
    for profile in ("nestjs-react", "fastapi-react"):
        errors = conventions(STACKS_DIR, profile).split("## Errors\n")[1].split("\n## ")[0]
        assert all(status in errors for status in ("400", "401", "403", "404", "409"))
        assert "Where the design names a status or a body, use it" in errors.replace("\n  ", " ")


def test_a_lint_config_of_any_extension_is_protected() -> None:
    for name in (
        "backend/eslint.config.js",
        "backend/eslint.config.mjs",
        "frontend/eslint.config.cjs",
    ):
        assert "protected" in change_problems(NEST, CODER, _changes(name))[0]


def test_lint_configs_are_made_the_scaffolds(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    copy_scaffold(STACKS_DIR / "nestjs-react", workspace)
    assert refresh_lint_configs(STACKS_DIR / "nestjs-react", workspace) == []
    (workspace / "backend/eslint.config.js").write_text("export default [];\n", encoding="utf-8")
    (workspace / "backend/eslint.config.mjs").write_text("old\n", encoding="utf-8")
    changed = refresh_lint_configs(STACKS_DIR / "nestjs-react", workspace)
    assert sorted(changed) == ["backend/eslint.config.js", "backend/eslint.config.mjs"]
    assert not (workspace / "backend/eslint.config.js").exists()
    scaffold = STACKS_DIR / "nestjs-react/scaffold/backend/eslint.config.mjs"
    assert (workspace / "backend/eslint.config.mjs").read_text() == scaffold.read_text()


def test_scaffold_test_files_are_refreshed_and_protected(tmp_path: Path) -> None:
    from masterba.impl.workspace import refresh_scaffold_files

    workspace = tmp_path / "workspace"
    copy_scaffold(STACKS_DIR / "nestjs-react", workspace)
    paths = NEST.workspace.refresh
    assert "backend/test/support/reset-database.ts" in paths
    assert refresh_scaffold_files(STACKS_DIR / "nestjs-react", workspace, paths) == []
    (workspace / "backend/jest.config.js").write_text("old\n", encoding="utf-8")
    (workspace / "backend/test/support/reset-database.ts").unlink()
    changed = refresh_scaffold_files(STACKS_DIR / "nestjs-react", workspace, paths)
    assert sorted(changed) == ["backend/jest.config.js", "backend/test/support/reset-database.ts"]
    assert "protected" in change_problems(NEST, CODER, _changes(paths[1]))[0]


def test_a_masked_secret_token_is_never_written_into_a_file() -> None:
    bad = FileChanges(files=[FileWrite(path="backend/src/x.ts", content="const p = '⟦SECRET-1⟧';")])
    problems = change_problems(NEST, CODER, bad)
    assert len(problems) == 1 and "⟦SECRET-1⟧" in problems[0] and "process.env" in problems[0]
    ok = FileChanges(files=[FileWrite(path="backend/src/x.ts", content="const n = '⟦PII-1⟧';")])
    assert change_problems(NEST, CODER, ok) == []


def test_an_it_test_may_not_replace_the_guard_of_the_application() -> None:
    # spec 44 10.37: IT meets the real guard, with a token from the real login
    path = "backend/test/it/staff.it-spec.ts"
    bad = FileChanges(
        files=[FileWrite(path=path, content="Test.createTestingModule({}).overrideGuard(G)")]
    )
    app = FileChanges(
        files=[
            FileWrite(
                path=path, content="overrideProvider(APP_GUARD).useValue({ canActivate: () => 1 })"
            )
        ]
    )
    good = FileChanges(files=[FileWrite(path=path, content="await login(app, 'admin')")])
    assert "replaces a guard" in change_problems(NEST, TEST_WRITER, bad)[0]
    assert "replaces a guard" in change_problems(NEST, TEST_WRITER, app)[0]
    assert change_problems(NEST, TEST_WRITER, good) == []
    unit = FileChanges(
        files=[FileWrite(path="backend/test/unit/staff/a.spec.ts", content="x.overrideGuard(G)")]
    )
    assert change_problems(NEST, TEST_WRITER, unit) == []


def test_the_test_writer_does_not_write_end_to_end_tests() -> None:
    # spec 44 10.40: an IT case keeps its test in the IT folder
    moved = FileChanges(
        files=[FileWrite(path="e2e/tests/perf.e2e.ts", content="test('TC-IT-0027', () => {})")]
    )
    assert "end-to-end" in change_problems(NEST, TEST_WRITER, moved)[0]
    kept = FileChanges(
        files=[FileWrite(path="backend/test/it/perf.it-spec.ts", content="it('TC-IT-0027')")]
    )
    assert change_problems(NEST, TEST_WRITER, kept) == []
