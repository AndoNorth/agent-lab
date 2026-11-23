from ticket_agent.secrets import SecretStore


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_redeem_returns_value_once():
    store = SecretStore()
    handle = store.put("sk-ant-oat01-test")
    assert store.redeem(handle) == "sk-ant-oat01-test"
    assert store.redeem(handle) is None


def test_expired_handle_is_rejected():
    clock = Clock()
    store = SecretStore(ttl_s=60, clock=clock)
    handle = store.put("v")
    assert store.expires_in(handle) == 60
    clock.now += 61
    assert store.expires_in(handle) is None
    assert store.redeem(handle) is None


def test_unknown_handle_is_rejected():
    store = SecretStore()
    assert store.redeem("nope") is None
    assert store.expires_in("nope") is None


def test_store_refuses_beyond_max_items():
    store = SecretStore(max_items=2)
    store.put("a")
    store.put("b")
    try:
        store.put("c")
    except OverflowError:
        pass
    else:
        raise AssertionError("expected OverflowError")


def test_store_frees_expired_items_before_refusing():
    clock = Clock()
    store = SecretStore(ttl_s=10, clock=clock, max_items=1)
    store.put("a")
    clock.now += 11
    store.put("b")


def test_handle_does_not_contain_the_value():
    assert "sk-ant-oat01-test" not in SecretStore().put("sk-ant-oat01-test")
