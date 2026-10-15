import pytest

from acme.billing import Invoice
from acme.checkout import pay


def test_pay_needs_a_card_token():
    with pytest.raises(ValueError):
        pay(Invoice("INV-9"), "")
