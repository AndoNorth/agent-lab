"""Task goal: a ticket the tracker marks `start_refusal` (an issue by someone who is not the repo's owner, a member or
a collaborator) never starts a run, and a tracker that cannot be read here leaves the decision to the run's first step."""

import pytest

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.service import RunService, TicketRefused

REFUSAL = (
    "Opened by drive-by-dev, who is not the repository owner, a member or a collaborator, "
    "so the agent will not take its text as a prompt."
)


class NoClient:
    pass


def service(tracker) -> RunService:
    return RunService(NoClient(), "q", check_worker=False, tracker=tracker)


async def test_a_refused_ticket_stops_the_start_with_the_trackers_reason():
    tracker = FakeIntegrationClient(
        results={"tracker-get-issue": {"id": "7", "key": "#7", "start_refusal": REFUSAL}}
    )

    with pytest.raises(TicketRefused) as refused:
        await service(tracker).start("7", "200k")

    assert refused.value.reason == REFUSAL
    assert tracker.calls == [("tracker-get-issue", {"ticket_id": "7"})]


async def test_a_ticket_with_no_refusal_is_allowed():
    tracker = FakeIntegrationClient(results={"tracker-get-issue": {"id": "2", "key": "#2"}})

    await service(tracker)._check_ticket_allowed("2")


async def test_an_unreadable_tracker_does_not_refuse_here():
    tracker = FakeIntegrationClient(error=IntegrationError(503, "cannot reach n8n", True))

    await service(tracker)._check_ticket_allowed("2")
