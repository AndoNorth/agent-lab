from ticket_agent.models import Budget, PhaseBudget

# preset -> (plan allowance, implement allowance), in tokens. With a Claude token the plan, an investigation and a
# shaping round are each a Claude Code session, and on a small ticket a Haiku plan session counted about 8,400 tokens
# against 11,100 for implement (cache reads at a tenth). So the plan gets 30 percent, room for a plan, a re-plan and a
# question round, and the 70 percent left still holds the 67k a local model's one-function fix spent in the live runs.
PRESETS: dict[str, tuple[int, int]] = {
    "100k": (30_000, 70_000),
    "200k": (60_000, 140_000),
    "400k": (120_000, 280_000),
}

# The split for a plan that was one chat completion of a few thousand tokens. Runs that started with it keep it, so
# their histories replay to the same budget decisions.
PRESETS_BEFORE_PLAN_SESSIONS: dict[str, tuple[int, int]] = {
    "100k": (10_000, 90_000),
    "200k": (20_000, 180_000),
    "400k": (40_000, 360_000),
}

# A cache read costs a tenth of an uncached input token or less on every Claude model, and on most models Anthropic's
# input-token rate limits leave it out, so the budget counts ten cache-read tokens as one. Counted in full, a session's
# spend grew with each turn's re-read of the conversation more than with its work. A cache write is new prompt and
# counts in full.
CACHE_READS_PER_TOKEN = 10

# USD per million tokens: input, output, cache read, cache write. List prices, to be checked against Anthropic's
# pricing page.
_PRICES: dict[str, tuple[float, float, float, float]] = {
    "haiku": (1.0, 5.0, 0.10, 1.25),
    "sonnet": (3.0, 15.0, 0.30, 3.75),
    "opus": (5.0, 25.0, 0.50, 6.25),
}


def new_budget(preset: str, *, before_plan_sessions: bool = False) -> Budget:
    """`before_plan_sessions` is the budget of a run that started before plan sessions: the old split, cache reads in full."""
    plan, implement = _split(preset, before_plan_sessions)
    return Budget(
        preset=preset,
        total_tokens=plan + implement,
        phases={"plan": PhaseBudget(plan), "implement": PhaseBudget(implement)},
        cache_reads_per_token=1 if before_plan_sessions else CACHE_READS_PER_TOKEN,
    )


def counted_tokens(budget: Budget, usage: dict) -> int:
    """The tokens a model call's usage spends from `budget`. A part of a cache-read token rounds up, so reads never vanish."""
    cache_read = usage.get("cache_read_tokens", 0)
    return (
        usage.get("input_tokens", 0)
        + usage.get("output_tokens", 0)
        + -(-cache_read // budget.cache_reads_per_token)
        + usage.get("cache_creation_tokens", 0)
    )


def cost_usd(
    input_tokens: int,
    output_tokens: int,
    model: str | None = None,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> float:
    """Display only. A Claude model is priced by family (alias or full id, with or without `anthropic/`).

    A local or unknown model costs nothing. No model at all is priced as sonnet.
    """
    if model is None:
        family = "sonnet"
    else:
        name = model.lower()
        family = next((f for f in _PRICES if f in name), None)
        if family is None or ("/" in name and not name.startswith("anthropic/")):
            return 0.0
    rates = _PRICES[family]
    counts = (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
    return round(sum(n * r for n, r in zip(counts, rates, strict=True)) / 1e6, 6)


def default_extend_tokens(preset: str, phase: str, *, before_plan_sessions: bool = False) -> int:
    """What Extend adds by default: the preset's own allowance for the phase that ran out."""
    plan, implement = _split(preset, before_plan_sessions)
    return plan if phase == "plan" else implement


def _split(preset: str, before_plan_sessions: bool) -> tuple[int, int]:
    return (PRESETS_BEFORE_PLAN_SESSIONS if before_plan_sessions else PRESETS)[preset]
