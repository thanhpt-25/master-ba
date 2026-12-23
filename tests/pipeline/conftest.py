import pytest

from masterba.team import impl_loop


@pytest.fixture(autouse=True)
def _no_dispute_of_repeated_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scripted fake runs repeat one failure on purpose; spec 44 10.46 is tested on its own."""
    monkeypatch.setattr(impl_loop, "DISPUTE_REPEATED", False)
