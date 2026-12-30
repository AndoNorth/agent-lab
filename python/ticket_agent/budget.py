import re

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

# USD per million tokens: input, output, cache read, cache write. Anthropic's list prices from
# https://platform.claude.com/docs/en/about-claude/pricing, read on 2026-12-30. A cache write is priced as a 5-minute
# write, because a step's usage does not say how long each write was kept for.
_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0),
    "claude-mythos-5-2": (8.0, 40.0, 0.20, 10.0),
    "claude-fable-5-1": (10.0, 50.0, 0.25, 12.5),
    "claude-mythos-5-1": (10.0, 50.0, 0.25, 12.5),
    "claude-fable-5": (10.0, 50.0, 1.0, 12.5),
    "claude-mythos-5": (10.0, 50.0, 1.0, 12.5),
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-8": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-7": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-6": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-1": (15.0, 75.0, 1.50, 18.75),
    "claude-opus-4": (15.0, 75.0, 1.50, 18.75),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 2.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.50),
    "claude-sonnet-5": (2.0, 10.0, 0.20, 2.50),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
    "claude-sonnet-4-5": (3.0, 15.0, 0.30, 3.75),
    "claude-sonnet-4": (3.0, 15.0, 0.30, 3.75),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-haiku-4-5": (1.0, 5.0, 0.10, 1.25),
}

# Haiku 5.5 bills a request whose prompt (input, cache reads and cache writes together) is over 100,000 tokens at
# these prices instead.
_LONG_PROMPT_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-haiku-5-5": (0.50, 2.50, 0.05, 0.625),
}
LONG_PROMPT_TOKENS = 100_000

# A family name with no version, such as Claude Code's alias `haiku`, is priced as the model the alias names on the
# Claude Code version the runner pins (2.1.337). So is an id of the family that the table does not name yet.
_FAMILIES: dict[str, str] = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
    "fable": "claude-fable-5-2",
    "mythos": "claude-mythos-5-2",
}

# A snapshot date (`-20251001`, or Vertex's `@20251001`) and Claude Code's context-window tag (`[1m]`) do not change
# the price.
_ID_SUFFIX = re.compile(r"(\[[a-z0-9]+\])?([-@]\d{8})?(\[[a-z0-9]+\])?$")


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
    requests: int = 0,
) -> float:
    """Display only. A Claude model (alias or full id, with or without `anthropic/`) is priced at its own list rates.

    A local or unknown model costs nothing. No model at all is priced as the `sonnet` alias. `requests` is how many
    model requests the usage covers, and with none given Haiku 5.5's long-prompt prices never apply.
    """
    key = _FAMILIES["sonnet"] if model is None else _price_key(model)
    if key is None:
        return 0.0
    # Anthropic prices each request by its own prompt, but a step's usage is the sum of its requests, so each is taken
    # to have the step's average prompt.
    prompt = input_tokens + cache_read_tokens + cache_creation_tokens
    long_prompts = (
        key in _LONG_PROMPT_PRICES and 0 < requests and prompt > LONG_PROMPT_TOKENS * requests
    )
    rates = (_LONG_PROMPT_PRICES if long_prompts else _PRICES)[key]
    counts = (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
    return round(sum(n * r for n, r in zip(counts, rates, strict=True)) / 1e6, 6)


def _price_key(model: str) -> str | None:
    """The `_PRICES` key a model name is priced by, or None for a local or unknown model."""
    name = model.lower()
    if "/" in name:
        if not name.startswith("anthropic/"):
            return None
        name = name.removeprefix("anthropic/")
    name = _ID_SUFFIX.sub("", name)
    if name in _PRICES:
        return name
    return next((key for family, key in _FAMILIES.items() if family in name), None)


def default_extend_tokens(preset: str, phase: str, *, before_plan_sessions: bool = False) -> int:
    """What Extend adds by default: the preset's own allowance for the phase that ran out."""
    plan, implement = _split(preset, before_plan_sessions)
    return plan if phase == "plan" else implement


def _split(preset: str, before_plan_sessions: bool) -> tuple[int, int]:
    return (PRESETS_BEFORE_PLAN_SESSIONS if before_plan_sessions else PRESETS)[preset]
