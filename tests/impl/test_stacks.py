"""The stack profiles shipped in stacks/ (spec 44 section 3)."""

import json
import re
from pathlib import Path

import pytest

from masterba.impl import list_profiles, load_profile
from masterba.impl.stack import STACKS_DIR

PROFILES = ["fastapi-react", "nestjs-react"]


def test_the_shipped_profiles_load() -> None:
    assert [p.id for p in list_profiles(STACKS_DIR)] == PROFILES


def _manifest_dependencies(scaffold: Path) -> dict[str, str]:
    deps: dict[str, str] = {}
    for manifest in sorted(scaffold.glob("*/package.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for key in ("dependencies", "devDependencies"):
            deps.update(data.get(key, {}))
    for requirements in sorted(scaffold.glob("*/requirements*.txt")):
        for line in requirements.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith(("#", "-")):
                name, version = line.split("==")
                deps[name] = version
    return deps


@pytest.mark.parametrize("profile_id", PROFILES)
def test_the_allow_list_is_exactly_what_the_image_installs(profile_id: str) -> None:
    profile = next(p for p in list_profiles(STACKS_DIR) if p.id == profile_id)
    assert profile.allowed_dependencies == _manifest_dependencies(
        STACKS_DIR / profile_id / "scaffold"
    )


@pytest.mark.parametrize("profile_id", PROFILES)
def test_every_scaffold_source_file_has_a_trace_header(profile_id: str) -> None:
    scaffold = STACKS_DIR / profile_id / "scaffold"
    skipped = {"node_modules", "reports", "dist", ".vite-cache", "__pycache__"}
    sources = [
        p
        for p in scaffold.rglob("*")
        if p.suffix in {".ts", ".tsx", ".py"}
        and not skipped & set(p.parts)
        and p.name not in {"__init__.py", "vite-env.d.ts"}
    ]
    assert sources
    missing = [
        str(p.relative_to(scaffold))
        for p in sources
        if not re.match(r"^(//|#) @trace scaffold", p.read_text(encoding="utf-8"))
    ]
    assert missing == []


@pytest.mark.parametrize("profile_id", PROFILES)
def test_no_lockfile_is_missing_and_no_secret_is_committed(profile_id: str) -> None:
    scaffold = STACKS_DIR / profile_id / "scaffold"
    for manifest in scaffold.glob("*/package.json"):
        assert (manifest.parent / "package-lock.json").is_file(), manifest
    assert not (scaffold / ".env").exists()
    assert "JWT_SECRET=\n" in (scaffold / ".env.example").read_text(encoding="utf-8")


def test_both_react_scaffolds_ship_the_same_ui_kit() -> None:
    """Spec 46 section 9: one kit, refreshed into resumed projects and protected from the coder."""
    kits = {
        profile_id: {
            p.name: p.read_bytes()
            for p in (STACKS_DIR / profile_id / "scaffold" / "frontend" / "src" / "ui").iterdir()
        }
        for profile_id in PROFILES
    }
    first, second = kits.values()
    assert first == second
    assert {"tokens.css", "base.css", "AppShell.tsx", "Field.tsx", "index.ts"} <= first.keys()
    for profile_id in PROFILES:
        profile = load_profile(STACKS_DIR, profile_id)
        refreshed = {r for r in profile.workspace.refresh if r.startswith("frontend/src/ui/")}
        assert refreshed == {f"frontend/src/ui/{n}" for n in first if n != "ui.test.tsx"}
        main = (STACKS_DIR / profile_id / "scaffold" / "frontend" / "src" / "main.tsx").read_text(
            encoding="utf-8"
        )
        assert "./ui/tokens.css" in main and "./ui/base.css" in main
