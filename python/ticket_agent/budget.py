from ticket_agent.models import Budget, PhaseBudget

# preset -> (plan allowance, implement allowance), in tokens
PRESETS: dict[str, tuple[int, int]] = {
    "25k": (5_000, 20_000),
    "50k": (10_000, 40_000),
    "100k": (20_000, 80_000),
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
