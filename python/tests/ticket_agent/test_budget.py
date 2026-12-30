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


# Each Claude model is priced at its own list rate: USD per million input, output, cache-read and 5-minute cache-write
# tokens, typed from https://platform.claude.com/docs/en/about-claude/pricing as read on 2026-12-30. An alias is priced
# as the model Claude Code 2.1.337 resolves it to.
@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("claude-haiku-5-5", (0.10, 0.50, 0.01, 0.125)),
        ("haiku", (0.10, 0.50, 0.01, 0.125)),
        ("anthropic/claude-haiku-5-5", (0.10, 0.50, 0.01, 0.125)),
        ("claude-haiku-4-5-20251001", (1.0, 5.0, 0.10, 1.25)),
        ("Anthropic/Claude-Haiku-4-5", (1.0, 5.0, 0.10, 1.25)),
        ("claude-sonnet-5-5", (2.0, 10.0, 0.10, 2.50)),
        ("sonnet", (2.0, 10.0, 0.10, 2.50)),
        ("claude-sonnet-5", (2.0, 10.0, 0.20, 2.50)),
        ("claude-sonnet-4-6", (3.0, 15.0, 0.30, 3.75)),
        ("claude-sonnet-4-5[1m]", (3.0, 15.0, 0.30, 3.75)),
        ("claude-opus-5-5", (4.0, 20.0, 0.20, 5.0)),
        ("opus", (4.0, 20.0, 0.20, 5.0)),
        ("anthropic/claude-opus-5", (5.0, 25.0, 0.50, 6.25)),
        ("claude-opus-4-5@20251101", (5.0, 25.0, 0.50, 6.25)),
        ("claude-opus-4-20250514", (15.0, 75.0, 1.50, 18.75)),
        ("claude-fable-5-2", (8.0, 40.0, 0.20, 10.0)),
        (None, (2.0, 10.0, 0.10, 2.50)),
    ],
)
def test_each_claude_model_is_priced_at_its_own_list_rate_for_every_token_kind(model, rates):
    for i, rate in enumerate(rates):
        counts = [0, 0, 0, 0]
        counts[i] = 1_000_000
        assert cost_usd(counts[0], counts[1], model, counts[2], counts[3]) == rate


def test_a_real_haiku_5_5_plan_session_costs_a_tenth_of_what_haiku_4_5_rates_said():
    usage = {**REAL_PLAN_SESSION_USAGE, "model": "claude-haiku-5-5"}
    counts = [
        usage[k]
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
    ]

    # 4 x 0.10 + 2,195 x 0.50 + 11,080 x 0.01 + 5,094 x 0.125 per million, where Haiku 4.5's rates gave 0.018454.
    assert cost_usd(counts[0], counts[1], usage["model"], counts[2], counts[3]) == pytest.approx(
        0.00184545, abs=1e-6
    )


# The same pricing page: Haiku 5.5 bills a request whose prompt is over 100,000 tokens at 0.50/2.50/0.05/0.625 instead.
# A step's usage is the sum of its requests, so the step's average prompt decides.
@pytest.mark.parametrize(
    ("requests", "expected"),
    [
        # 387,239 prompt tokens over 3 requests, 129,080 each: 6 x 0.50 + 1,566 x 2.50 + 380,000 x 0.05 + 7,233 x 0.625
        (3, 0.027438625),
        # over 4 requests, 96,810 each: 6 x 0.10 + 1,566 x 0.50 + 380,000 x 0.01 + 7,233 x 0.125
        (4, 0.005487725),
        # no request count, as from the planner's single completion: never the long-prompt prices
        (0, 0.005487725),
    ],
)
def test_haiku_5_5_prompts_over_100k_tokens_are_priced_at_its_long_prompt_rates(requests, expected):
    assert cost_usd(6, 1_566, "claude-haiku-5-5", 380_000, 7_233, requests) == pytest.approx(
        expected, abs=1e-6
    )


def test_the_long_prompt_rates_are_haiku_5_5_only():
    # Sonnet 5.5 has one rate card for its whole 1M context: 400,000 x 2.00 + 1,000 x 10.00 per million.
    assert cost_usd(400_000, 1_000, "claude-sonnet-5-5", requests=1) == 0.81


@pytest.mark.parametrize("model", ["mock/fixed", "qwen3-coder", "ollama/sonnet-local", ""])
def test_a_local_or_unknown_model_costs_nothing(model):
    assert cost_usd(1_000_000, 1_000_000, model, 1_000_000, 1_000_000) == 0.0
