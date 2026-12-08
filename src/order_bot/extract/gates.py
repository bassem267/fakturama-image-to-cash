"""Per-field format gates. A value that fails its gate is never accepted silently: the consensus
extractor uses gates to break ties between readers, and a critical field that fails stops the run.

Keys are flat field paths as produced by the readers: 'order_date', 'billing.zip', 'items.0.sku'.
"""
from __future__ import annotations

import os
import re
from datetime import date
from decimal import Decimal

from order_bot.models import PAYMENT_CODES

# The sample catalogue's SKUs: letter groups, then a numeric group (CHR-ERG-01, MAT-DESK-02).
# Override per customer with ORDER_BOT_SKU_PATTERN.
DEFAULT_SKU_PATTERN = r"[A-Z]{2,}(-[A-Z]{2,})*-\d{2,}"

AMOUNT = re.compile(r"(EUR|€)?\s*\d{1,3}(,\d{3})*\.\d{2}|(EUR|€)?\s*\d+\.\d{2}")
PERCENT = re.compile(r"\d{1,3}(\.\d+)?\s*%")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"\+?\d[\d ()/-]{5,}\d")
STATUSES = {"PAID", "UNPAID", "PARTIALLY PAID"}

# Fields where a wrong value would put wrong data into Fakturama (brief: exact-match fields, money, dates).
CRITICAL = re.compile(
    r"external_reference|order_date|payment_date|company|contact_name|payment_method|paid_status"
    r"|net_total|vat_total|gross_total|(billing|delivery)\.(zip|city)"
    r"|items\.\d+\.(sku|quantity|unit_net|discount|vat|line_net)"
)
REQUIRED = re.compile(
    r"external_reference|order_date|company|contact_name|payment_method|paid_status"
    r"|net_total|vat_total|gross_total|(billing|delivery)\.(name_line|street|zip|city|country)"
    r"|items\.\d+\.(sku|description|quantity|unit_net|discount|vat|line_net)"
)


def is_critical(key: str) -> bool:
    return bool(CRITICAL.fullmatch(key))


def is_required(key: str, paid_status: str | None = None) -> bool:
    return bool(REQUIRED.fullmatch(key)) or (key == "payment_date" and paid_status == "PAID")


def sku_pattern() -> re.Pattern[str]:
    return re.compile(os.environ.get("ORDER_BOT_SKU_PATTERN", DEFAULT_SKU_PATTERN))


def _iso_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None
    except ValueError:
        return False


def _percent(text: str) -> bool:
    from order_bot.extract.ocr_extract import ExtractionError, parse_percent

    try:
        return Decimal(parse_percent(text)) <= 100
    except ExtractionError:
        return False


def check(key: str, text: str | None, country: str | None = None) -> str | None:
    """None if `text` is a plausible value for `key`, else the reason it isn't."""
    if text is None or not text.strip():
        return "empty"
    t = text.strip()
    leaf = key.rsplit(".", 1)[-1]
    rules: dict[str, tuple[bool, str]] = {
        "external_reference": (re.fullmatch(r"[A-Z0-9][A-Z0-9-]{3,}", t) is not None, "letters, digits and dashes"),
        "order_date": (_iso_date(t), "an ISO date YYYY-MM-DD"),
        "payment_date": (_iso_date(t), "an ISO date YYYY-MM-DD"),
        "customer_id": (re.fullmatch(r"[A-Z]+-?\d+", t) is not None, "like CUST-1007"),
        "currency": (re.fullmatch(r"[A-Z]{3}", t) is not None, "a 3-letter currency code"),
        "company": (re.search(r"[A-Za-z]{2}", t) is not None, "a name"),
        "contact_name": (re.fullmatch(r"[^\d@]+\s+[^\d@]+", t) is not None, "first and last name"),
        "customer_alias": (re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", t) is not None, "an upper-case alias"),
        "email": (EMAIL.fullmatch(t) is not None, "an e-mail address"),
        "phone": (PHONE.fullmatch(t) is not None, "a phone number"),
        "payment_method": (t in PAYMENT_CODES, f"one of {sorted(PAYMENT_CODES)}"),
        "paid_status": (t.upper() in STATUSES, f"one of {sorted(STATUSES)}"),
        "net_total": (AMOUNT.fullmatch(t) is not None, "an amount like EUR 570.00"),
        "vat_total": (AMOUNT.fullmatch(t) is not None, "an amount like EUR 108.30"),
        "gross_total": (AMOUNT.fullmatch(t) is not None, "an amount like EUR 678.30"),
        "name_line": (re.search(r"[A-Za-z]{2}", t) is not None, "a name"),
        "street": (re.search(r"[A-Za-z]{2}", t) is not None and re.search(r"\d", t) is not None,
                   "a street with a house number"),
        "zip": ((re.fullmatch(r"\d{5}", t) if country in (None, "Germany", "Deutschland")
                 else re.fullmatch(r"[A-Z0-9][A-Z0-9 -]{2,9}", t)) is not None,
                "5 digits (Germany)" if country in (None, "Germany", "Deutschland") else "a postcode"),
        "city": (re.fullmatch(r"[^\d@]{2,}", t) is not None, "a city name"),
        "country": (re.fullmatch(r"[A-Za-z][A-Za-z .-]+", t) is not None, "a country name"),
        "sku": (sku_pattern().fullmatch(t) is not None, f"an SKU matching {sku_pattern().pattern}"),
        "description": (re.search(r"[A-Za-z]{2}", t) is not None, "a description"),
        "quantity": (re.fullmatch(r"\d+(\.\d+)?", t) is not None and Decimal(t) > 0, "a positive number"),
        "unit": (re.fullmatch(r"[A-Za-z.]{1,10}", t) is not None, "a unit like pcs"),
        "unit_net": (AMOUNT.fullmatch(t) is not None, "an amount like 250.00"),
        "line_net": (AMOUNT.fullmatch(t) is not None, "an amount like 450.00"),
        "discount": (_percent(t), "a percentage 0-100"),
        "vat": (_percent(t), "a percentage 0-100"),
    }
    name = leaf if leaf in rules else key
    if name not in rules:
        return None
    ok, expected = rules[name]
    return None if ok else f"{t!r} is not {expected}"
