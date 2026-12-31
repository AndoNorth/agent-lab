from pathlib import Path

import pytest
from temporalio.client import WorkflowHistory
from temporalio.worker import Replayer

from ticket_agent.workflows import TicketToMrWorkflow

HISTORIES = Path(__file__).parent / "histories"


@pytest.mark.parametrize("name", ["open-at-mr-gate", "completed"])
async def test_a_history_recorded_before_the_guardrails_still_replays(name):
    """Runs open when the guardrails shipped must keep replaying. A change that alters the command order fails here."""
    history = WorkflowHistory.from_json(
        "run-HOOK-102-aaaaaaaa", (HISTORIES / f"{name}.json").read_text()
    )

    await Replayer(workflows=[TicketToMrWorkflow]).replay_workflow(history)


async def test_a_run_that_went_on_past_a_lost_cancel_still_replays():
    """Recorded before a cancel ended the flow in every case: the cancel was accepted in the workflow task that took a
    status write's completion, and the run went on to the plan gate. Such a run must keep replaying, open or closed,
    since a query replays a closed run too."""
    history = WorkflowHistory.from_json(
        "run-HOOK-102-aaaaaaaa", (HISTORIES / "lost-cancel.json").read_text()
    )

    await Replayer(workflows=[TicketToMrWorkflow]).replay_workflow(history)
