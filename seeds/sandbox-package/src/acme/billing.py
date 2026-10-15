"""Invoices."""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    unit_price: Decimal
    quantity: int = 1

    def amount(self) -> Decimal:
        return (self.unit_price * self.quantity).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Invoice:
    number: str
    lines: list[InvoiceLine] = field(default_factory=list)

    def total(self) -> Decimal:
        return sum((line.amount() for line in self.lines), Decimal("0.00"))

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "lines": [
                {"description": line.description, "unit_price": str(line.unit_price), "quantity": line.quantity}
                for line in self.lines
            ],
            "total": str(self.total()),
        }
