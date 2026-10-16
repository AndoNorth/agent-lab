from ticket_agent.models import Budget, PhaseBudget

# preset -> (plan allowance, implement allowance), in tokens. The spike measured about 54k tokens at the median
# (72k at most) for the implement step on a one-function issue, because every model call resends the whole
# conversation, so the plan gets a tenth and the implement step the rest.
PRESETS: dict[str, tuple[int, int]] = {
    "100k": (10_000, 90_000),
    "200k": (20_000, 180_000),
    "400k": (40_000, 360_000),
}

INPUT_USD_PER_TOKEN = 3e-6
OUTPUT_USD_PER_TOKEN = 15e-6


def new_budget(preset: str) -> Budget:
    plan, implement = PRESETS[preset]
    return Budget(
        preset=preset,
        total_tokens=plan + implement,
        phases={"plan": PhaseBudget(plan), "implement": PhaseBudget(implement)},
    )


def cost_usd(input_tokens: int, output_tokens: int, model: str | None = None) -> float:
    """Display only. Local models cost nothing, so only a hosted `anthropic/` model is priced."""
    if model is not None and not model.startswith("anthropic/"):
        return 0.0
    return round(input_tokens * INPUT_USD_PER_TOKEN + output_tokens * OUTPUT_USD_PER_TOKEN, 6)


def default_extend_tokens(preset: str, phase: str) -> int:
    """What Extend adds by default: the preset's own allowance for the phase that ran out."""
    plan, implement = PRESETS[preset]
    return plan if phase == "plan" else implement
