import json
import os
from pathlib import Path

# The tickets live in `seeds/tickets.json`, the one source for the mock profile and for
# `scripts/seed-sandbox.sh`. In a container the seeds directory is mounted and named by AIATM_SEEDS_DIR.
SEEDS_ROOT = Path(
    os.environ.get("AIATM_SEEDS_DIR") or Path(__file__).resolve().parents[2] / "seeds"
)

# Tickets the live sandbox repo gets: the small ones, and the vague one that drives the questions demo.
LIVE_SIMS = ("small", "ambiguous")


def load_tickets(seeds_dir: Path = SEEDS_ROOT) -> list[dict]:
    return json.loads((seeds_dir / "tickets.json").read_text())


SEED_TICKETS = load_tickets()
