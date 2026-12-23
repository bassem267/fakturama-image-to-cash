"""What the ensure-steps need from Fakturama, as a small interface (D-012).

`LiveDriver` (order_bot.fakturama.driver) implements it through UI Automation and OCR;
`FakeFakturama` (order_bot.flow.fake) implements it in memory, so every state transition of the
flow (fresh database, pre-populated database, crash and re-run, ambiguity) is unit-tested without
Fakturama. Rows are what the UI shows, already parsed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from order_bot.models import Address, Debtor, LineItem


@dataclass(frozen=True)
class DocRow:
    """A row of Data › Documents."""
    kind: str                 # "Order" | "Invoice"
    number: str               # Fakturama's No.
    cust_ref: str
    total: Decimal
    paid: bool = False
    source_order: str | None = None  # an Invoice created as follow-up of this Order No.


@dataclass(frozen=True)
class ContactRow:
    """A row of the Select-the-address dialog (or the contact behind it)."""
    contact_id: str
    company: str
    first_name: str
    last_name: str
    billing: Address
    delivery: Address | None = None  # None: one address with both roles


@dataclass(frozen=True)
class ProductRow:
    sku: str
    name: str
    gross_price: Decimal
    vat_pct: Decimal


@dataclass(frozen=True)
class VatRow:
    """A row of Data › VATs (the E-Invoice code is only in the VAT's editor: `Driver.vat_code`)."""
    name: str
    value: Decimal


@dataclass(frozen=True)
class LineRow:
    sku: str
    quantity: Decimal
    unit_net: Decimal
    discount_pct: Decimal
    price: Decimal | None = None    # the line's Price column, when the driver can read it (3.16)
    vat_pct: Decimal | None = None  # the line's VAT, when shown (3.14)


@dataclass(frozen=True)
class Header:
    number: str
    date: date | None
    cust_ref: str
    price_mode: str           # "Net" | "Gross"


@dataclass(frozen=True)
class InvoiceHeader:
    """5.1: what the Invoice editor shows of the header fields it copies from the Order."""
    cust_ref: str
    order_date: date | None   # the Invoice's own Order Date field (its Date is the Invoice Date)
    price_mode: str           # "Net" | "Gross"
    vat: str                  # "With VAT"


@dataclass(frozen=True)
class PaymentState:
    method: str | None
    paid: bool
    paid_on: date | None
    value: Decimal | None


@dataclass(frozen=True)
class Editor:
    """The document editor in front: its kind, No., and whether it has unsaved changes."""
    kind: str                 # "Order" | "Invoice"
    number: str
    cust_ref: str
    dirty: bool


class Driver(Protocol):
    # Data › Documents
    def documents(self, cust_ref: str) -> list[DocRow]: ...
    def open_document(self, number: str) -> None: ...
    # the editor in front
    def editor(self) -> Editor | None: ...
    def open_new_order(self) -> str: ...
    def header(self) -> Header: ...
    def set_header(self, field: str, value: str) -> str: ...  # returns what the UI shows after the write
    def save(self) -> None: ...
    def create_follow_up_invoice(self) -> str: ...
    # Debtor
    def selected_contact(self) -> ContactRow | None: ...
    def find_contacts(self, company: str) -> list[ContactRow]: ...
    # 2.5-2.11: the New Debtor editor stays open between these three
    def start_contact(self, debtor: Debtor) -> None: ...  # fields, addresses, Miscellaneous; ends on Payment
    def contact_payment_methods(self) -> list[str]: ...  # what the Debtor's Payment list offers
    def finish_contact(self, payment_method: str) -> ContactRow: ...  # select it, Save once, back to the Order
    def discard_contact(self) -> None: ...  # close the New Debtor unsaved (D-026)
    def select_contact(self, contact_id: str) -> None: ...
    # master data
    # these return to the editor that was in front (the open Debtor, or the Order)
    def payment_methods(self, name: str) -> list[str]: ...  # rows shown when searching `name`
    def create_payment_method(self, name: str, code: str) -> None: ...
    def vats(self) -> list[VatRow]: ...
    def vat_code(self, name: str) -> str: ...  # "S" for S (Standard rate)
    def create_vat(self, rate: Decimal) -> None: ...
    def create_product(self, item: LineItem) -> None: ...
    # item lines
    def lines(self) -> list[LineRow]: ...
    def select_product(self, sku: str) -> str | None: ...
    def known_skus(self) -> set[str]: ...  # SKUs known as typed text: created, or other rows of a selector list
    """3.2-3.3 / 3.12: Select a product from the Order, search the exact SKU. Returns the SKU of the
    line that got added (Fakturama takes a lone row by itself), or None when no exact row was shown
    and Cancel was clicked. Several exact rows → ManualReview."""
    def set_line(self, sku: str, quantity: Decimal, unit_net: Decimal, discount_pct: Decimal) -> None: ...
    def totals(self) -> dict[str, str]: ...  # {"VAT": "€108.30", "Total": "€678.30"} as shown
    # the linked Invoice (in front): the copied header (5.1); its addresses, lines and totals are
    # read with selected_contact(), lines() and totals(), as on the Order
    def invoice_header(self) -> InvoiceHeader: ...
    def payment(self) -> PaymentState: ...
    def set_payment(self, method: str, paid: bool, paid_on: date | None, value: Decimal | None) -> None: ...
