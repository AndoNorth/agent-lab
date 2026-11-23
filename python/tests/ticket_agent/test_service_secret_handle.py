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
