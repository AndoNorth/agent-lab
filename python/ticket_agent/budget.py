from ticket_agent.models import Budget, PhaseBudget

# preset -> (plan allowance, implement allowance), in tokens. The spike measured about 54k tokens at the median
# (72k at most) for the implement step on a one-function issue, because every model call resends the whole
# conversation, so the plan gets a tenth and the implement step the rest.
PRESETS: dict[str, tuple[int, int]] = {
    "100k": (10_000, 90_000),
    "200k": (20_000, 180_000),
    "400k": (40_000, 360_000),
}

# USD per million tokens: input, output, cache read, cache write. List prices, to be checked against Anthropic's
# pricing page.
_PRICES: dict[str, tuple[float, float, float, float]] = {
    "haiku": (1.0, 5.0, 0.10, 1.25),
    "sonnet": (3.0, 15.0, 0.30, 3.75),
    "opus": (5.0, 25.0, 0.50, 6.25),
}


def new_budget(preset: str) -> Budget:
    plan, implement = PRESETS[preset]
    return Budget(
        preset=preset,
        total_tokens=plan + implement,
        phases={"plan": PhaseBudget(plan), "implement": PhaseBudget(implement)},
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


def default_extend_tokens(preset: str, phase: str) -> int:
    """What Extend adds by default: the preset's own allowance for the phase that ran out."""
    plan, implement = PRESETS[preset]
    return plan if phase == "plan" else implement
