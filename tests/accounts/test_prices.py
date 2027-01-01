from pathlib import Path

import pytest

from masterba.accounts import PriceStore, PriceTable


def test_prices_round_trip_and_cost_per_million_tokens(tmp_path: Path) -> None:
    store = PriceStore(tmp_path / "prices.json")
    assert store.get().empty
    table = PriceTable.from_json({"currency": "JPY", "models": {"m-1": {"input": 3, "output": 15}}})
    store.set(table)
    again = store.get()
    assert again.to_json() == {"currency": "JPY", "models": {"m-1": {"input": 3.0, "output": 15.0}}}
    assert again.cost("m-1", 1_000_000, 100_000) == pytest.approx(4.5)
    assert again.cost("other", 1, 1) is None
    assert again.cost(None, 1, 1) is None


@pytest.mark.parametrize(
    "data",
    [
        {"currency": "yen"},
        {"models": {"bad id!": {"input": 1, "output": 1}}},
        {"models": {"m": {"input": -1, "output": 1}}},
        {"models": {"m": {"input": True, "output": 1}}},
        {"models": {"m": "free"}},
        {"models": [1]},
    ],
)
def test_invalid_prices_are_refused(data: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        PriceTable.from_json(data)


def test_a_cache_read_price_is_kept_and_used_for_cached_tokens() -> None:
    """Spec 56 section 3: without `cache_read`, cached input is priced as input."""
    data = {
        "models": {
            "m-1": {"input": 3, "output": 15, "cache_read": 0.3},
            "m-2": {"input": 3, "output": 15},
        }
    }
    table = PriceTable.from_json(data)
    assert table.to_json()["models"] == {
        "m-1": {"input": 3.0, "output": 15.0, "cache_read": 0.3},
        "m-2": {"input": 3.0, "output": 15.0},
    }
    one, two = table.models["m-1"], table.models["m-2"]
    assert one.cost(1_000_000, 0, cached=600_000) == pytest.approx(0.4 * 3 + 0.6 * 0.3)
    assert two.cost(1_000_000, 0, cached=600_000) == pytest.approx(3.0)
    assert table.cost("m-1", 1_000_000, 100_000) == pytest.approx(4.5)  # admin: no cached part
    with pytest.raises(ValueError, match="cache_read"):
        PriceTable.from_json({"models": {"m": {"input": 1, "output": 1, "cache_read": -1}}})
