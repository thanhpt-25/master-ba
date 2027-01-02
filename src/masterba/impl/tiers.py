"""The model of each implementation role (spec 44 section 5).

MasterBA picks the model; the user does not. Three tiers come from the server environment, a
role can be pinned, and a role that keeps failing on a slice is moved to the strong tier.
"""

import os
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from masterba.llm import DEFAULT_MODEL, LLM


class Tier(StrEnum):
    STRONG = "strong"
    STANDARD = "standard"
    LIGHT = "light"


class Role(StrEnum):
    ARCHITECT = "architect"
    TEST_WRITER = "test-writer"
    CODER = "coder"
    REVIEWER = "reviewer"
    E2E_WRITER = "e2e-writer"
    # Spec 45: settles a gap in the design when a run escalates (between runs, not in a slice).
    DECISION_AGENT = "decision-agent"
    # Spec 47 section 4: reads the design for gaps before the architect.
    DESIGN_READER = "design-reader"
    # Spec 47 section 6.5: names the files a role needs before its brief is paid for.
    FILE_SCOUT = "file-scout"


ROLE_TIERS: dict[Role, Tier] = {
    Role.ARCHITECT: Tier.STRONG,
    Role.TEST_WRITER: Tier.STANDARD,
    Role.CODER: Tier.STANDARD,
    Role.REVIEWER: Tier.STRONG,
    Role.E2E_WRITER: Tier.STANDARD,
    Role.DECISION_AGENT: Tier.STRONG,
    Role.DESIGN_READER: Tier.STRONG,
    Role.FILE_SCOUT: Tier.LIGHT,
}
# Failed attempts of one role on one slice after which it moves to the strong tier.
UPGRADE_AFTER = 2


def upgrade_due(
    attempt: int, failures: Sequence[Hashable], *, on_change: bool, upgraded: bool = False
) -> bool:
    """Whether attempt `attempt` of a role runs on the strong tier (spec 72 section 3).

    `failures`: what each earlier attempt failed on, the last one last. Without `on_change` a
    role moves after `UPGRADE_AFTER` failed attempts, as before. With it, a role that already
    moved stays, and it moves only when its last attempt failed differently from the one before:
    a failure that stays the same is left to the rules that stop a stalled slice.
    """
    if not on_change:
        return attempt > UPGRADE_AFTER
    if upgraded:
        return True
    if attempt <= UPGRADE_AFTER:
        return False
    return len(failures) < 2 or failures[-1] != failures[-2]


def _first(env: Mapping[str, str], *names: str) -> str | None:
    for name in names:
        value = env.get(name, "").strip()
        if value:
            return value
    return None


def tier_model(tier: Tier, env: Mapping[str, str] | None = None) -> str:
    """The model of a tier, with the fallbacks of the spec's table."""
    env = os.environ if env is None else env
    standard = _first(env, "MASTERBA_MODEL") or DEFAULT_MODEL
    if tier is Tier.STRONG:
        return _first(env, "MASTERBA_STRONG_MODEL", "MASTERBA_QA_MODEL") or standard
    if tier is Tier.LIGHT:
        return _first(env, "MASTERBA_LIGHT_MODEL", "MASTERBA_TEST_MODEL") or standard
    return standard


def pin_variable(role: Role) -> str:
    """`MASTERBA_IMPL_<ROLE>_MODEL`, e.g. `MASTERBA_IMPL_TEST_WRITER_MODEL`."""
    return f"MASTERBA_IMPL_{role.value.upper().replace('-', '_')}_MODEL"


def role_model(role: Role, env: Mapping[str, str] | None = None, upgraded: bool = False) -> str:
    """The model of a role: the strong tier once upgraded, else its pin, else its tier."""
    env = os.environ if env is None else env
    if upgraded:
        return tier_model(Tier.STRONG, env)
    return _first(env, pin_variable(role)) or tier_model(ROLE_TIERS[role], env)


@dataclass
class ModelPicker:
    """Hands each role its model; one client per model name, made on first use."""

    factory: Callable[[str], LLM]
    env: Mapping[str, str] | None = None
    _clients: dict[str, LLM] = field(default_factory=dict)

    def model(self, role: Role, upgraded: bool = False) -> str:
        return role_model(role, self.env, upgraded)

    def llm(self, role: Role, upgraded: bool = False) -> tuple[str, LLM]:
        name = self.model(role, upgraded)
        if name not in self._clients:
            self._clients[name] = self.factory(name)
        return name, self._clients[name]
