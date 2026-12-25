"""Stack profiles: a tech stack is data under `stacks/<profile_id>/` (spec 44 section 3)."""

import tomllib
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from masterba.models import Layer, StackChoice
from masterba.models.base import FrozenModel

PROFILE_FILE = "profile.toml"
# The stack profiles shipped with MasterBA (`stacks/` at the repository root, also in the image).
STACKS_DIR = Path(__file__).resolve().parents[3] / "stacks"
REQUIRED_COMMANDS = ("typecheck", "lint", "test_unit", "test_it", "test_st", "coverage")
# Layers whose imports the layer gate checks; `domain` may import none of the others.
CHECKED_LAYERS = (Layer.DOMAIN, Layer.APPLICATION, Layer.INFRASTRUCTURE, Layer.INTERFACE)


class StackProfileError(ValueError):
    """A profile folder is missing, unreadable or invalid."""


class LayerRule(FrozenModel):
    paths: list[str] = Field(min_length=1)
    may_import: list[Layer] = Field(default_factory=list)


class StackOption(FrozenModel):
    """A choice the UI shows (frontend `react | none`); the first value is the default."""

    label: str = Field(min_length=1)
    values: list[str] = Field(min_length=1)


class WorkspaceRules(FrozenModel):
    """Where the team puts a bounded context's code and tests (spec 44 section 4.2)."""

    # `{context}` is the context name in `context_case` (kebab: `order-history`).
    context_root: str = "backend/src/{context}"
    context_case: Literal["kebab", "snake"] = "kebab"
    # A file every new package folder needs (`__init__.py`); empty: a `.gitkeep`.
    package_marker: str = ""
    unit_test_root: str = "backend/test/unit/{context}"
    it_test_root: str = "backend/test/it"
    # Files no agent may change (manifests and lockfiles: the image fixes the dependencies).
    protected: list[str] = Field(default_factory=list)
    # Patterns of runner output that mean a test file itself does not parse (red step).
    red_syntax: list[str] = Field(default_factory=list)
    # Contexts the scaffold already has; the architect may not create them again.
    reserved_contexts: list[str] = Field(default_factory=lambda: ["identity", "shared", "health"])
    # Absolute imports that point into the workspace (`app` -> `backend/app` for Python).
    import_roots: dict[str, str] = Field(default_factory=dict)
    # Import names of a dependency whose name differs (`pyjwt` -> `jwt`), for the dependency gate.
    import_names: dict[str, list[str]] = Field(default_factory=dict)
    # Third-party packages the domain layer may import (none by default: plain language only).
    domain_packages: list[str] = Field(default_factory=list)
    # The React sources; a context's screens go to `<frontend_root>/<context in kebab case>`.
    frontend_root: str = "frontend/src"
    # Shared frontend folders every slice sees (the API client), besides the root's own files.
    frontend_shared: list[str] = Field(default_factory=lambda: ["api"])
    # Files nearly every slice extends (modules, the app, the API client): in full in its brief.
    wiring: list[str] = Field(default_factory=list)
    # The design kit folder under the frontend root; its sources are in every screen brief (46.2.1).
    frontend_kit: str = "ui"
    # Where the end-to-end writer puts the Playwright tests of the ST cases.
    e2e_root: str = "e2e/tests"
    # The only environment variables an end-to-end test may read (spec 44 10.37).
    e2e_env: list[str] = Field(
        default_factory=lambda: ["APP_URL", "VITE_API_URL", "ADMIN_LOGIN_ID", "ADMIN_PASSWORD"]
    )
    # Scaffold files a resume copies over the workspace's (test configuration, spec 44 10.12).
    refresh: list[str] = Field(default_factory=list)

    def folder(self, name: str) -> str:
        """The folder name of a context (`order_history` -> `order-history` in kebab case)."""
        return name.replace("_", "-") if self.context_case == "kebab" else name

    def frontend_folder(self, name: str) -> str:
        """Where a context's screens live (`frontend/src/order-history`)."""
        return f"{self.frontend_root}/{name.replace('_', '-')}"


class SystemRules(FrozenModel):
    """How the IT and ST steps start the whole system in the sandbox (spec 44 section 6.2)."""

    database_image: str = "postgres:17-alpine"
    # `{password}` is a fresh random value per step; the host `db` is the throw-away database.
    database_url: str = "postgres://app:{password}@db:5432/app"
    # Starts the backend and the frontend in the background (the ST step only).
    start: str = ""
    # Addresses that must accept connections before the ST command runs.
    ready: list[str] = Field(default_factory=lambda: ["127.0.0.1:3000", "127.0.0.1:5173"])
    app_url: str = "http://127.0.0.1:5173"
    api_url: str = "http://127.0.0.1:3000"


class MigrationRules(FrozenModel):
    """How the sandbox writes the database migrations of a finished system (spec 50 section 3)."""

    command: str = Field(min_length=1)
    folder: str = Field(min_length=1)
    files: str = Field(min_length=1)
    # A workspace without this file was made before the stack had migrations: it gets none.
    needs: str = Field(min_length=1)


class StackProfile(FrozenModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    title: str = Field(min_length=1)
    description: str = ""
    languages: list[str] = Field(min_length=1)
    commands: dict[str, str]
    # Where each command leaves its machine-readable results (globs relative to the workspace):
    # JUnit XML for test steps, Istanbul `coverage-summary.json` files for `coverage`.
    results: dict[str, list[str]] = Field(default_factory=dict)
    # A test step for some cases only (spec 47 section 6.2): `{pattern}` or `{names}` is filled in.
    select: dict[str, str] = Field(default_factory=dict)
    layers: dict[Layer, LayerRule]
    allowed_dependencies: dict[str, str] = Field(default_factory=dict)
    options: dict[str, StackOption] = Field(default_factory=dict)
    coverage_min: int = Field(default=80, ge=0, le=100)
    coverage_layers: list[Layer] = Field(default_factory=lambda: [Layer.DOMAIN, Layer.APPLICATION])
    workspace: WorkspaceRules = Field(default_factory=WorkspaceRules)
    system: SystemRules = Field(default_factory=SystemRules)
    migrations: MigrationRules | None = None

    @model_validator(mode="after")
    def _rules(self) -> Self:
        missing = [c for c in REQUIRED_COMMANDS if not self.commands.get(c, "").strip()]
        if missing:
            raise ValueError(f"commands missing: {missing}")
        absent = [layer.value for layer in CHECKED_LAYERS if layer not in self.layers]
        if absent:
            raise ValueError(f"layers missing: {absent}")
        if self.layers[Layer.DOMAIN].may_import:
            raise ValueError("the domain layer may import no other layer")
        for step, command in self.select.items():
            if step not in REQUIRED_COMMANDS or not (
                "{pattern}" in command or "{names}" in command
            ):
                raise ValueError(f"select.{step} is no test step or has no place for the cases")
        unknown = sorted(set(self.results) - set(REQUIRED_COMMANDS))
        if unknown:
            raise ValueError(f"results for unknown commands: {unknown}")
        if Layer.DOMAIN not in self.layers[Layer.APPLICATION].may_import:
            raise ValueError("the application layer must be allowed to import the domain layer")
        return self

    def resolve(self, choice: StackChoice) -> StackChoice:
        """Check a choice against this profile and fill in the default of every option."""
        if choice.profile != self.id:
            raise StackProfileError(f"choice is for {choice.profile}, not {self.id}")
        unknown = sorted(set(choice.options) - set(self.options))
        if unknown:
            raise StackProfileError(f"unknown options {unknown} for {self.id}")
        options: dict[str, str] = {}
        for key, option in self.options.items():
            value = choice.options.get(key, option.values[0])
            if value not in option.values:
                raise StackProfileError(f"{key}={value} is not one of {option.values}")
            options[key] = value
        return StackChoice(profile=self.id, options=options)


def conventions(stacks_dir: Path, profile_id: str) -> str:
    """`stacks/<id>/conventions.md`, given to every agent of the team (empty when absent)."""
    path = stacks_dir / profile_id / "conventions.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def load_profile(stacks_dir: Path, profile_id: str) -> StackProfile:
    folder = stacks_dir / profile_id
    path = folder / PROFILE_FILE
    if not path.is_file():
        raise StackProfileError(f"no stack profile {profile_id!r} in {stacks_dir}")
    try:
        profile = StackProfile.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except (tomllib.TOMLDecodeError, ValidationError) as error:
        raise StackProfileError(f"invalid stack profile {profile_id!r}: {error}") from error
    if profile.id != profile_id:
        raise StackProfileError(f"profile {path} declares id {profile.id!r}")
    return profile


def list_profiles(stacks_dir: Path) -> list[StackProfile]:
    """Every valid profile, sorted by id; an invalid folder raises (a broken stack is a bug)."""
    if not stacks_dir.is_dir():
        return []
    return [
        load_profile(stacks_dir, folder.name)
        for folder in sorted(stacks_dir.iterdir())
        if (folder / PROFILE_FILE).is_file()
    ]
