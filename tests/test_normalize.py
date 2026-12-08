from datetime import date
from decimal import Decimal

import pytest

from order_bot.extract.llm import RawAddress, RawItem, RawOrder, normalize, parse_decimal, split_name
from order_bot.extract.validate import validate


def raw_sample() -> RawOrder:
    """What the model is asked to return for the sample: strings exactly as printed."""
    return RawOrder(
        external_reference="WEB-2026-0714-A17", order_date="2026-07-14", customer_id="CUST-1007",
        currency="EUR", company="Northstar Office GmbH", customer_alias="NORTHSTAR-BERLIN",
        contact_name="Marta Klein", email="marta.klein@example.test", phone="+49 30 5550 1420",
        billing_address=RawAddress(name_line="Northstar Office GmbH", street="Friedrichstrasse 88",
                                   zip="10117", city="Berlin", country="Germany"),
        delivery_address=RawAddress(name_line="Northstar Office Warehouse", street="Beusselstrasse 44",
                                    zip="10553", city="Berlin", country="Germany"),
        payment_method="Bank Transfer", paid_status="PAID", payment_date="2026-07-18",
        items=[
            RawItem(sku="CHR-ERG-01", description="Ergonomic Desk Chair", quantity="2", unit="pcs",
                    unit_net="250.00", discount="10%", vat="19%", line_net="450.00"),
            RawItem(sku="MAT-DESK-02", description="Anti-Fatigue Desk Mat", quantity="3", unit="pcs",
                    unit_net="40.00", discount="0%", vat="19%", line_net="120.00"),
        ],
        net_total="EUR 570.00", vat_total="EUR 108.30", gross_total="EUR 678.30",
    )


def test_normalize_matches_the_sample_fixture(sample_order):
    assert normalize(raw_sample()) == sample_order


def test_normalized_sample_validates():
    order = normalize(raw_sample())
    assert validate(order) == []
    assert order.order_date == date(2026, 7, 14)
    assert order.debtor.first_name == "Marta" and order.debtor.last_name == "Klein"


@pytest.mark.parametrize("text, value", [
    ("EUR 570.00", "570.00"), ("10%", "10"), ("1,234.50", "1234.50"), ("€ 47.60", "47.60"),
])
def test_parse_decimal(text, value):
    assert parse_decimal(text) == Decimal(value)


@pytest.mark.parametrize("text", ["1,5", "abc", ""])
def test_parse_decimal_refuses_ambiguous(text):
    with pytest.raises(ValueError):
        parse_decimal(text)


def test_unknown_payment_method_is_rejected():
    raw = raw_sample().model_copy(update={"payment_method": "Cash"})
    with pytest.raises(ValueError):
        normalize(raw)


def test_single_word_contact_name_is_rejected():
    with pytest.raises(ValueError):
        split_name("Marta")
