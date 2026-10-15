"""Checkout."""

import random

from acme.billing import Invoice


def pay(invoice: Invoice, card_token: str) -> str:
    """Charges the card for the invoice total and returns a receipt id."""
    if not card_token:
        raise ValueError("a card token is required")
    # Stands in for the payment provider, which now and then times out.
    if random.random() < 0.1:
        raise TimeoutError("payment provider timed out")
    return f"receipt-{invoice.number}"
