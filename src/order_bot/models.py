"""Typed order model. Money is Decimal, rounded half-up to 2 places; never float."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CENT = Decimal("0.01")

# The three payment methods the brief maps to a Fakturama payment code (step 2.10.4).
PaymentMethodName = Literal["Bank Transfer", "Credit Card", "SEPA Direct Debit"]
PAYMENT_CODES: dict[str, str] = {
    "Bank Transfer": "Credit transfer",
    "Credit Card": "Credit card",
    "SEPA Direct Debit": "SEPA direct debit",
}


def money(value: Decimal | int | str) -> Decimal:
    """Round to cents, half-up (the way an invoice rounds), from Decimal, int or str."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class Address(_Model):
    name_line: str = Field(description="First line of the address block, e.g. the company or warehouse name")
    street: str
    zip: str
    city: str
    country: str

    def same_place(self, other: Address) -> bool:
        return self.model_dump() == other.model_dump()


class Debtor(_Model):
    company: str
    first_name: str
    last_name: str
    alias: str | None = None
    email: str | None = None
    phone: str | None = None
    source_customer_id: str | None = Field(
        default=None, description="Customer ID printed on the image; only logged, Fakturama proposes its own (D-005)"
    )
    billing: Address
    delivery: Address

    @property
    def same_addresses(self) -> bool:
        return self.billing.same_place(self.delivery)


class Payment(_Model):
    method: PaymentMethodName
    status: Literal["PAID", "UNPAID", "PARTIALLY PAID"]
    paid_on: date | None = None

    @property
    def payment_code(self) -> str:
        return PAYMENT_CODES[self.method]


class LineItem(_Model):
    sku: str
    description: str
    quantity: Decimal = Field(gt=0)
    unit: str | None = None
    unit_net: Decimal = Field(ge=0)
    discount_pct: Decimal = Field(default=Decimal(0), ge=0, le=100)
    vat_pct: Decimal = Field(ge=0, le=100)
    line_net: Decimal = Field(description="Line net total as printed on the source")

    @property
    def computed_net(self) -> Decimal:
        """qty × unit net × (1 − discount/100), rounded to cents (brief step 3.16)."""
        return money(self.quantity * self.unit_net * (1 - self.discount_pct / 100))

    @property
    def product_gross_price(self) -> Decimal:
        """Product master gross price: unit net × (1 + VAT/100); no line discount (brief step 3.9)."""
        return money(self.unit_net * (1 + self.vat_pct / 100))


class Order(_Model):
    external_ref: str
    order_date: date
    currency: str = "EUR"
    debtor: Debtor
    payment: Payment
    items: list[LineItem] = Field(min_length=1)
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
