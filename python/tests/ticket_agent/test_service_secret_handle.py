import pytest

from ticket_agent.secrets import SecretStore
from ticket_agent.service import InvalidRequest, RunService


class Reached(Exception):
    """Raised by the stub client on first contact, which means start got past the handle check."""


class StubClient:
    def list_workflows(self, *args, **kwargs):
        raise Reached()

    def __getattr__(self, name):
        raise Reached()


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def service(store):
    return RunService(StubClient(), "q", check_worker=False, secrets=store)


async def test_unknown_handle_is_rejected_before_any_workflow_call():
    with pytest.raises(InvalidRequest, match="invalid secret_handle"):
        await service(SecretStore()).start("HOOK-102", "200k", secret_handle="nope")


async def test_spent_handle_is_rejected():
    store = SecretStore()
    handle = store.put("v")
    store.redeem(handle)
    with pytest.raises(InvalidRequest, match="invalid secret_handle"):
        await service(store).start("HOOK-102", "200k", secret_handle=handle)


async def test_expired_handle_is_rejected():
    clock = Clock()
    store = SecretStore(ttl_s=10, clock=clock)
    handle = store.put("v")
    clock.now = 11
    with pytest.raises(InvalidRequest, match="invalid secret_handle"):
        await service(store).start("HOOK-102", "200k", secret_handle=handle)


async def test_handle_without_a_store_is_rejected():
    with pytest.raises(InvalidRequest, match="invalid secret_handle"):
        await service(None).start("HOOK-102", "200k", secret_handle="h")


async def test_valid_handle_passes_the_check_and_is_not_redeemed():
    store = SecretStore()
    handle = store.put("v")
    with pytest.raises(Reached):
        await service(store).start("HOOK-102", "200k", secret_handle=handle)
    assert store.redeem(handle) == "v"


async def test_partly_used_multi_use_handle_still_passes_the_check():
    store = SecretStore()
    handle = store.put("v", uses=2)
    store.redeem(handle)
    with pytest.raises(Reached):
        await service(store).start("HOOK-102", "200k", secret_handle=handle)


@pytest.mark.parametrize("effort", ["ultra", "HIGH", ""])
async def test_an_unknown_effort_is_rejected_before_any_workflow_call(effort):
    with pytest.raises(InvalidRequest, match="invalid claude_effort"):
        await service(SecretStore()).start("HOOK-102", "200k", claude_effort=effort)


async def test_a_known_effort_gets_past_the_check():
    with pytest.raises(Reached):
        await service(SecretStore()).start("HOOK-102", "200k", claude_effort="xhigh")


def hc_service(store=None):
    return RunService(
        StubClient(),
        "q",
        check_worker=False,
        secrets=store or SecretStore(),
        harness="agent_runner.harness.hc_dispatch:factory",
    )


async def test_a_handle_on_a_harness_that_does_not_run_on_a_token_is_refused_at_start():
    store = SecretStore()
    handle = store.put("v")
    svc = RunService(StubClient(), "q", check_worker=False, secrets=store, harness="claude_code")
    with pytest.raises(InvalidRequest, match="does not run on a Claude token"):
        await svc.start("HOOK-102", "200k", secret_handle=handle)


async def test_no_handle_on_the_token_harness_is_refused_at_start():
    with pytest.raises(InvalidRequest, match="needs a Claude token"):
        await hc_service().start("HOOK-102", "200k")


async def test_a_handle_on_the_token_harness_gets_past_the_check():
    store = SecretStore()
    handle = store.put("v")
    with pytest.raises(Reached):
        await hc_service(store).start("HOOK-102", "200k", secret_handle=handle)


@pytest.mark.parametrize("model", ["", "-opus", "a b", "x" * 65, "o;pus"])
async def test_a_bad_claude_model_is_refused_before_any_workflow_call(model):
    with pytest.raises(InvalidRequest, match="invalid claude_model"):
        await service(SecretStore()).start("HOOK-102", "200k", claude_model=model)


async def test_the_fake_harness_still_takes_a_handle_for_the_leak_check():
    store = SecretStore()
    handle = store.put("v")
    svc = RunService(StubClient(), "q", check_worker=False, secrets=store, harness="fake")
    with pytest.raises(Reached):
        await svc.start("HOOK-102", "200k", secret_handle=handle)


@pytest.mark.parametrize("owner", ["", "a" * 41, "<b>x</b>", "x\ny", "semi;colon"])
async def test_an_owner_that_is_not_a_short_plain_label_is_rejected_before_any_workflow_call(owner):
    with pytest.raises(InvalidRequest, match="invalid owner"):
        await service(SecretStore()).start("HOOK-102", "200k", owner=owner)


async def test_a_plain_owner_label_gets_past_the_check():
    with pytest.raises(Reached):
        await service(SecretStore()).start("HOOK-102", "200k", owner="ando.north@lab-1")
