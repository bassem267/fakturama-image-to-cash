"""Image → RawOrder with Claude vision (structured output), then RawOrder → Order in code.

The model copies strings exactly as printed; all parsing (dates, money, percentages) is done
by `normalize`, so a model "correction" can't slip in unnoticed and validation sees real numbers.
"""
from __future__ import annotations

import base64
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import BaseModel, Field

from order_bot.models import Address, Debtor, LineItem, Order, Payment

DEFAULT_MODEL = "claude-opus-5-5"

PROMPT = """You are reading a sales order document. Copy every value exactly as printed:
keep spelling, case, punctuation, currency symbols and percent signs; do not compute, convert
or correct anything. Use null for a field the document does not show. List every item row in
the order printed and skip empty rows."""


class RawAddress(BaseModel):
    name_line: str = Field(description="first line of the address block")
    street: str
    zip: str
    city: str
    country: str


class RawItem(BaseModel):
    sku: str
    description: str
    quantity: str
    unit: str | None
    unit_net: str = Field(description="unit net price as printed")
    discount: str = Field(description="discount as printed, e.g. '10%'")
    vat: str = Field(description="VAT rate as printed, e.g. '19%'")
    line_net: str = Field(description="line net total as printed")


class RawOrder(BaseModel):
    external_reference: str
    order_date: str
    customer_id: str | None
    currency: str | None
    company: str
    customer_alias: str | None
    contact_name: str
    email: str | None
    phone: str | None
    billing_address: RawAddress
    delivery_address: RawAddress
    payment_method: str
    paid_status: str
    payment_date: str | None
    items: list[RawItem]
    net_total: str
    vat_total: str
    gross_total: str


def extract_raw(image_path: Path, model: str | None = None) -> RawOrder:
    """Call Claude once. Reads ANTHROPIC_API_KEY (or another configured credential) from the environment."""
    import anthropic  # imported here so offline code paths and tests don't need the SDK configured

    media_type = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}[image_path.suffix.lower()]
    data = base64.standard_b64encode(image_path.read_bytes()).decode("ascii")
    client = anthropic.Anthropic()
    response = client.messages.parse(
        model=model or os.environ.get("ORDER_BOT_MODEL", DEFAULT_MODEL),
        max_tokens=16000,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}},
                {"type": "text", "text": PROMPT},
            ],
        }],
        output_format=RawOrder,
    )
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise RuntimeError(f"extraction stopped early: stop_reason={response.stop_reason}")
    return response.parsed_output


# --- normalisation ---------------------------------------------------------------------------

def parse_decimal(text: str) -> Decimal:
    """'EUR 570.00' → 570.00, '10%' → 10, '1,234.50' → 1234.50. Refuses anything ambiguous."""
    cleaned = re.sub(r"[^\d.,\-]", "", text)
    if cleaned.count(",") and cleaned.count("."):
        cleaned = cleaned.replace(",", "")  # thousands separators in an English-format number
    elif cleaned.count(","):
        raise ValueError(f"ambiguous decimal separator in {text!r}")
    try:
        return Decimal(cleaned)
    except InvalidOperation as e:
        raise ValueError(f"not a number: {text!r}") from e


def parse_date(text: str) -> date:
    return date.fromisoformat(text.strip())  # the sample states 'Dates: YYYY-MM-DD'


def split_name(full: str) -> tuple[str, str]:
    parts = full.split()
    if len(parts) < 2:
        raise ValueError(f"can't split contact name {full!r} into first and last name")
    return " ".join(parts[:-1]), parts[-1]


def normalize(raw: RawOrder) -> Order:
    first, last = split_name(raw.contact_name)
    addr = lambda a: Address(**a.model_dump())  # noqa: E731
    return Order(
        external_ref=raw.external_reference,
        order_date=parse_date(raw.order_date),
        currency=raw.currency or "EUR",
        debtor=Debtor(
            company=raw.company,
            first_name=first,
            last_name=last,
            alias=raw.customer_alias,
            email=raw.email,
            phone=raw.phone,
            source_customer_id=raw.customer_id,
            billing=addr(raw.billing_address),
            delivery=addr(raw.delivery_address),
        ),
        payment=Payment(
            method=raw.payment_method.strip(),
            status=raw.paid_status.strip().upper(),
            paid_on=parse_date(raw.payment_date) if raw.payment_date else None,
        ),
        items=[
            LineItem(
                sku=i.sku,
                description=i.description,
                quantity=parse_decimal(i.quantity),
                unit=i.unit,
                unit_net=parse_decimal(i.unit_net),
                discount_pct=parse_decimal(i.discount),
                vat_pct=parse_decimal(i.vat),
                line_net=parse_decimal(i.line_net),
            )
            for i in raw.items
        ],
        net_total=parse_decimal(raw.net_total),
        vat_total=parse_decimal(raw.vat_total),
        gross_total=parse_decimal(raw.gross_total),
    )


def extract(image_path: Path, model: str | None = None) -> Order:
    return normalize(extract_raw(image_path, model))
