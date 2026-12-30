import pytest

from ticket_agent.budget import PRESETS, cost_usd, counted_tokens, new_budget

from .conftest import REAL_PLAN_SESSION_USAGE


# The plan's share was raised from 10 to 30 percent so a plan session, a re-plan and a question round fit the smallest
# preset.
@pytest.mark.parametrize(
    ("preset", "plan", "implement", "total"),
    [
        ("100k", 30_000, 70_000, 100_000),
        ("200k", 60_000, 140_000, 200_000),
        ("400k", 120_000, 280_000, 400_000),
    ],
)
def test_presets_split_plan_and_implement(preset, plan, implement, total):
    budget = new_budget(preset)

    assert budget.total_tokens == total
    assert budget.phases["plan"].allowance == plan
    assert budget.phases["implement"].allowance == implement
    assert budget.spent_tokens == 0


@pytest.mark.parametrize(
    ("preset", "plan", "implement"),
    [("100k", 10_000, 90_000), ("200k", 20_000, 180_000), ("400k", 40_000, 360_000)],
)
def test_a_run_started_before_plan_sessions_keeps_the_ten_and_ninety_split(preset, plan, implement):
    budget = new_budget(preset, before_plan_sessions=True)

    assert budget.phases["plan"].allowance == plan
    assert budget.phases["implement"].allowance == implement


def test_the_budget_counts_ten_cache_read_tokens_as_one():
    assert counted_tokens(new_budget("100k"), REAL_PLAN_SESSION_USAGE) == 4 + 2_195 + 1_108 + 5_094


def test_a_run_started_before_plan_sessions_counts_cache_reads_in_full():
    budget = new_budget("100k", before_plan_sessions=True)

    assert counted_tokens(budget, REAL_PLAN_SESSION_USAGE) == 18_373


def test_unknown_preset_is_a_key_error():
    with pytest.raises(KeyError):
        new_budget("100K")


def test_all_presets_are_listed():
    assert set(PRESETS) == {"100k", "200k", "400k"}


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("sonnet", (3.0, 15.0, 0.30, 3.75)),
        ("claude-sonnet-5-5", (3.0, 15.0, 0.30, 3.75)),
        ("Anthropic/Claude-Haiku-4-5", (1.0, 5.0, 0.10, 1.25)),
        ("haiku", (1.0, 5.0, 0.10, 1.25)),
        ("opus", (5.0, 25.0, 0.50, 6.25)),
        ("anthropic/claude-opus-5", (5.0, 25.0, 0.50, 6.25)),
        (None, (3.0, 15.0, 0.30, 3.75)),
    ],
)
def test_cost_is_priced_per_family_for_every_token_kind(model, rates):
    for i, rate in enumerate(rates):
        counts = [0, 0, 0, 0]
        counts[i] = 1_000_000
        assert cost_usd(counts[0], counts[1], model, counts[2], counts[3]) == rate


@pytest.mark.parametrize("model", ["mock/fixed", "qwen3-coder", "ollama/sonnet-local", ""])
def test_a_local_or_unknown_model_costs_nothing(model):
    assert cost_usd(1_000_000, 1_000_000, model, 1_000_000, 1_000_000) == 0.0
