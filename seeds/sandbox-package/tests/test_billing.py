from decimal import Decimal

from acme.billing import Invoice, InvoiceLine


def test_the_total_sums_the_lines():
    invoice = Invoice("INV-1", [InvoiceLine("seat", Decimal("10.00"), 2), InvoiceLine("support", Decimal("5.50"))])

    assert invoice.total() == Decimal("25.50")


def test_an_empty_invoice_totals_zero():
    assert Invoice("INV-2").total() == Decimal("0.00")


def test_the_invoice_serializes_its_lines_and_total():
    data = Invoice("INV-3", [InvoiceLine("seat", Decimal("10.00"), 2)]).to_dict()

    assert data["number"] == "INV-3"
    assert data["lines"] == [{"description": "seat", "unit_price": "10.00", "quantity": 2}]
    assert data["total"] == "20.00"
