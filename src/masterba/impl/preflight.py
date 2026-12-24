"""Every model of the tiers answers before a run is opened or resumed (spec 47 section 3)."""

from masterba.impl.tiers import ModelPicker, Role
from masterba.llm.base import LLMError
from masterba.llm.probe import PROBE_SECONDS, probe_models


class ModelsUnreachableError(LLMError):
    """A model of the tiers does not answer; no run was opened and no checkpoint touched."""

    def __init__(self, models: dict[str, str]) -> None:
        self.models = dict(models)
        lines = "; ".join(f"{name}: {problem}" for name, problem in models.items())
        super().__init__(f"the run was not started, model(s) without an answer: {lines}")


def tier_models(picker: ModelPicker) -> list[str]:
    """The distinct models the roles may use, also after an upgrade to the strong tier."""
    names = [picker.model(role, upgraded) for role in Role for upgraded in (False, True)]
    return list(dict.fromkeys(names))


def check_models(picker: ModelPicker, seconds: float = PROBE_SECONDS) -> None:
    """Raise `ModelsUnreachableError` when a model of the tiers does not answer."""
    dead = probe_models(tier_models(picker), picker.factory, seconds)
    if dead:
        raise ModelsUnreachableError(dead)


__all__ = ["ModelsUnreachableError", "check_models", "tier_models"]
