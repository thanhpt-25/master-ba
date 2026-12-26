"""The generated system names every setting it reads (spec 49 section 4)."""

from pathlib import Path

import pytest

from masterba.impl.env_names import (
    HEADING,
    complete_example,
    complete_readme,
    settings_in_tests,
    settings_read,
)
from masterba.impl.stack import STACKS_DIR

STACKS = ["nestjs-react", "fastapi-react"]


def write(root: Path, rel: str, text: str) -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")
    return rel


def test_typescript_and_python_reads_are_found_with_their_defaults(tmp_path: Path) -> None:
    files = [
        write(
            tmp_path,
            "a.ts",
            "process.env.HR_PASSWORD; process.env['API_KEY'] ; process.env.PAGE_SIZE ?? '50';"
            "process.env.DATABASE_URL",
        ),
        write(
            tmp_path,
            "b.py",
            "os.environ['HR_LOGIN_ID']; os.environ.get('LIMIT', '5'); os.getenv('REGION')",
        ),
    ]
    assert settings_read(tmp_path, [*files, "gone.ts"]) == {
        "API_KEY": True,
        "HR_LOGIN_ID": True,
        "HR_PASSWORD": True,
        "LIMIT": False,
        "PAGE_SIZE": False,
        "REGION": True,
    }


def test_the_example_gets_the_missing_settings_once_and_no_value(tmp_path: Path) -> None:
    write(tmp_path, ".env.example", "# Copy\nJWT_SECRET=\n")
    code = [
        write(
            tmp_path,
            "a.ts",
            "process.env.JWT_SECRET; process.env.HR_PASSWORD; process.env.SIZE ?? '5'",
        )
    ]
    assert complete_example(tmp_path, code) == ["HR_PASSWORD", "SIZE"]
    text = (tmp_path / ".env.example").read_text(encoding="utf-8")
    assert text == f"# Copy\nJWT_SECRET=\n\n{HEADING}\nHR_PASSWORD=\n# SIZE=\n"
    assert complete_example(tmp_path, code) == []
    code.append(write(tmp_path, "b.ts", "process.env.MORE"))
    assert complete_example(tmp_path, code) == ["MORE"]
    assert (tmp_path / ".env.example").read_text(encoding="utf-8") == text + "MORE=\n"


def test_a_workspace_without_an_example_is_left_alone(tmp_path: Path) -> None:
    code = [write(tmp_path, "a.ts", "process.env.HR_PASSWORD")]
    assert complete_example(tmp_path, code) == []


@pytest.mark.parametrize("stack", STACKS)
def test_the_scaffold_passes_every_setting_to_the_backend(stack: str) -> None:
    root = STACKS_DIR / stack / "scaffold"
    compose = (root / "compose.yaml").read_text(encoding="utf-8")
    assert "env_file: [.env]" in compose.split("  backend:")[1].split("  frontend:")[0]
    code = [
        str(p.relative_to(root))
        for folder in ("src", "app")
        for p in (root / "backend" / folder).rglob("*")
        if p.suffix in (".ts", ".py")
    ]
    example = (root / ".env.example").read_text(encoding="utf-8")
    assert all(f"{name}=" in example for name in settings_read(root, code))


def test_the_settings_show_what_a_test_gives_them_but_no_secret(tmp_path: Path) -> None:
    """RUN-0005 SL-14: the format of the fixed clock and the first account were guessed."""
    clock, seed, spec = "src/clock.ts", "src/seed.ts", "test/it/site.it-spec.ts"
    for rel, text in {
        clock: "const now = process.env.SYSTEM_FIXED_NOW;",
        seed: "const p = process.env['INITIAL_ADMIN_PASSWORD']; const n = process.env.ADMIN_NAME;",
        spec: "process.env.SYSTEM_FIXED_NOW = '2027/01/10 09:00:00';\n"
        "Object.assign(process.env, { INITIAL_ADMIN_PASSWORD: 'Aa1-hidden' });\n",
    }.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    assert settings_in_tests(tmp_path, [clock, seed], [spec]) == [
        f"- ADMIN_NAME: read by {seed}",
        f"- INITIAL_ADMIN_PASSWORD: read by {seed}; {spec} gives a secret",
        f"- SYSTEM_FIXED_NOW: read by {clock}; {spec} gives `2027/01/10 09:00:00`",
    ]


@pytest.mark.parametrize("stack", STACKS)
def test_the_readme_names_the_first_accounts_of_the_design(stack: str, tmp_path: Path) -> None:
    scaffold = (STACKS_DIR / stack / "scaffold" / "README.md").read_text(encoding="utf-8")
    write(tmp_path, "README.md", scaffold)
    code = [write(tmp_path, "a.ts", "process.env.ADMIN_LOGIN_ID; process.env.ADMIN_PASSWORD")]
    assert complete_readme(tmp_path, code) == []
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == scaffold
    code.append(write(tmp_path, "b.ts", "process.env.FIRST_LOGIN_ID; process.env.FIRST_PASSWORD"))
    assert complete_readme(tmp_path, code) == ["FIRST"]
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "http://localhost:5173" in text and "- 画面は役割" in text
    assert text.index("`FIRST_LOGIN_ID`") < text.index("`ADMIN_LOGIN_ID`")
    assert "`ADMIN_PASSWORD` でログインします" not in text
    complete_readme(tmp_path, code)
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == text
