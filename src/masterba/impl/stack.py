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

    def folder(self, name: str) -> str:
        """The folder name of a context (`order_history` -> `order-history` in kebab case)."""
        return name.replace("_", "-") if self.context_case == "kebab" else name


class StackProfile(FrozenModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    title: str = Field(min_length=1)
    description: str = ""
    languages: list[str] = Field(min_length=1)
    commands: dict[str, str]
    # Where each command leaves its machine-readable results (globs relative to the workspace):
    # JUnit XML for test steps, Istanbul `coverage-summary.json` files for `coverage`.
    results: dict[str, list[str]] = Field(default_factory=dict)
    layers: dict[Layer, LayerRule]
    allowed_dependencies: dict[str, str] = Field(default_factory=dict)
    options: dict[str, StackOption] = Field(default_factory=dict)
    coverage_min: int = Field(default=80, ge=0, le=100)
    coverage_layers: list[Layer] = Field(default_factory=lambda: [Layer.DOMAIN, Layer.APPLICATION])
    workspace: WorkspaceRules = Field(default_factory=WorkspaceRules)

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
