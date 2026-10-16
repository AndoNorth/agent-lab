import pytest

from ticket_agent.budget import PRESETS, cost_usd, new_budget


@pytest.mark.parametrize(
    ("preset", "plan", "implement", "total"),
    [
        ("100k", 10_000, 90_000, 100_000),
        ("200k", 20_000, 180_000, 200_000),
        ("400k", 40_000, 360_000, 400_000),
    ],
)
def test_presets_split_plan_and_implement(preset, plan, implement, total):
    budget = new_budget(preset)

    assert budget.total_tokens == total
    assert budget.phases["plan"].allowance == plan
    assert budget.phases["implement"].allowance == implement
    assert budget.spent_tokens == 0


def test_unknown_preset_is_a_key_error():
    with pytest.raises(KeyError):
        new_budget("100K")


def test_all_presets_are_listed():
    assert set(PRESETS) == {"100k", "200k", "400k"}


def test_cost_uses_per_token_rates():
    assert cost_usd(1_000_000, 0) == 3.0
    assert cost_usd(0, 1_000_000) == 15.0
