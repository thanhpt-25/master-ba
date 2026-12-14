from pathlib import Path

import pytest

from masterba.impl import StackProfileError, list_profiles, load_profile
from masterba.models import Layer, StackChoice

PROFILE = """
id = "demo-stack"
title = "Demo"
languages = ["typescript"]
coverage_min = 80

[commands]
typecheck = "npm run typecheck"
lint = "npm run lint"
test_unit = "npm test -- --selectProjects unit"
test_it = "npm test -- --selectProjects it"
test_st = "npx playwright test"
coverage = "npm run coverage"

[results]
test_unit = ["reports/junit/unit-*.xml"]

[layers.domain]
paths = ["backend/src/*/domain/**"]

[layers.application]
paths = ["backend/src/*/application/**"]
may_import = ["domain"]

[layers.infrastructure]
paths = ["backend/src/*/infrastructure/**"]
may_import = ["domain", "application"]

[layers.interface]
paths = ["backend/src/*/interface/**"]
may_import = ["domain", "application"]

[allowed_dependencies]
"@nestjs/core" = "11.1.0"

[options.frontend]
label = "フロントエンド"
values = ["react", "none"]
"""


def _write(root: Path, folder: str, text: str) -> Path:
    (root / folder).mkdir(parents=True)
    (root / folder / "profile.toml").write_text(text, encoding="utf-8")
    return root


def test_a_valid_profile_loads_and_resolves_defaults(tmp_path: Path) -> None:
    profile = load_profile(_write(tmp_path, "demo-stack", PROFILE), "demo-stack")
    assert profile.layers[Layer.APPLICATION].may_import == [Layer.DOMAIN]
    assert profile.coverage_layers == [Layer.DOMAIN, Layer.APPLICATION]
    resolved = profile.resolve(StackChoice(profile="demo-stack"))
    assert resolved.options == {"frontend": "react"}
    assert profile.resolve(StackChoice(profile="demo-stack", options={"frontend": "none"}))
    assert [p.id for p in list_profiles(tmp_path)] == ["demo-stack"]


@pytest.mark.parametrize(
    ("options", "message"),
    [({"frontend": "vue"}, "not one of"), ({"orm": "prisma"}, "unknown options")],
)
def test_a_choice_outside_the_profile_is_refused(
    tmp_path: Path, options: dict[str, str], message: str
) -> None:
    profile = load_profile(_write(tmp_path, "demo-stack", PROFILE), "demo-stack")
    with pytest.raises(StackProfileError, match=message):
        profile.resolve(StackChoice(profile="demo-stack", options=options))
    with pytest.raises(StackProfileError, match="not demo-stack"):
        profile.resolve(StackChoice(profile="other-stack"))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('lint = "npm run lint"', 'lint = " "', "commands missing"),
        (
            '[layers.domain]\npaths = ["backend/src/*/domain/**"]',
            '[layers.domain]\npaths = ["x"]\nmay_import = ["infrastructure"]',
            "import no other",
        ),
        ('may_import = ["domain"]\n', "may_import = []\n", "must be allowed to import the domain"),
        ('id = "demo-stack"', 'id = "other-stack"', "declares id"),
        ('title = "Demo"', "title = ", "invalid stack profile"),
    ],
)
def test_broken_profiles_are_refused(tmp_path: Path, old: str, new: str, message: str) -> None:
    assert old in PROFILE
    _write(tmp_path, "demo-stack", PROFILE.replace(old, new, 1))
    with pytest.raises(StackProfileError, match=message):
        load_profile(tmp_path, "demo-stack")


def test_missing_profiles(tmp_path: Path) -> None:
    with pytest.raises(StackProfileError, match="no stack profile"):
        load_profile(tmp_path, "nestjs-react")
    assert list_profiles(tmp_path / "absent") == []
