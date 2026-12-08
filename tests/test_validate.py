from decimal import Decimal

from order_bot.extract.validate import validate, vat_by_rate
from order_bot.models import money


def test_sample_order_is_consistent(sample_order):
    assert validate(sample_order) == []


def test_sample_line_nets(sample_order):
    chair, mat = sample_order.items
    assert chair.computed_net == Decimal("450.00")  # 2 × 250.00 × 0.90
    assert mat.computed_net == Decimal("120.00")  # 3 × 40.00


def test_sample_totals(sample_order):
    assert sum(i.computed_net for i in sample_order.items) == Decimal("570.00")
    assert vat_by_rate(sample_order) == {Decimal("19"): Decimal("108.30")}
    assert sample_order.net_total + sample_order.vat_total == Decimal("678.30")


def test_product_gross_prices_ignore_line_discount(sample_order):
    chair, mat = sample_order.items
    assert chair.product_gross_price == Decimal("297.50")  # 250.00 × 1.19, no 10% discount
    assert mat.product_gross_price == Decimal("47.60")  # 40.00 × 1.19


def test_wrong_line_net_is_flagged(sample_order):
    items = list(sample_order.items)
    items[0] = items[0].model_copy(update={"line_net": Decimal("500.00")})  # discount ignored
    issues = validate(sample_order.model_copy(update={"items": items}))
    assert [i.check for i in issues] == ["line"]


def test_wrong_totals_are_flagged(sample_order):
    bad = sample_order.model_copy(update={"vat_total": Decimal("108.31"), "gross_total": Decimal("678.30")})
    checks = {i.check for i in validate(bad)}
    assert checks == {"vat", "gross"}


def test_paid_without_date_is_flagged(sample_order):
    payment = sample_order.payment.model_copy(update={"paid_on": None})
    issues = validate(sample_order.model_copy(update={"payment": payment}))
    assert [i.check for i in issues] == ["payment"]


def test_money_rounds_half_up():
    assert money(Decimal("0.125")) == Decimal("0.13")
    assert money(Decimal("2.675")) == Decimal("2.68")  # float would give 2.67


def test_payment_code_mapping(sample_order):
    assert sample_order.payment.payment_code == "Credit transfer"


def test_addresses_differ_on_sample(sample_order):
    assert not sample_order.debtor.same_addresses  # D-004: a second address with the Delivery role
