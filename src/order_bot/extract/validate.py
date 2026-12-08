"""Deterministic checks on an extracted order. Any issue means manual review before Fakturama is touched."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from order_bot.models import Order, money


@dataclass(frozen=True)
class Issue:
    check: str
    message: str

    def __str__(self) -> str:
        return f"[{self.check}] {self.message}"


def vat_by_rate(order: Order) -> dict[Decimal, Decimal]:
    """VAT per rate, computed on the summed net of that rate (how Fakturama totals a document)."""
    net_by_rate: dict[Decimal, Decimal] = defaultdict(Decimal)
    for item in order.items:
        net_by_rate[item.vat_pct] += item.computed_net
    return {rate: money(net * rate / 100) for rate, net in net_by_rate.items()}


def validate(order: Order) -> list[Issue]:
    issues: list[Issue] = []

    for n, item in enumerate(order.items, start=1):
        if item.computed_net != money(item.line_net):
            issues.append(Issue(
                "line",
                f"line {n} ({item.sku}): {item.quantity} × {item.unit_net} × (1 − {item.discount_pct}%) "
                f"= {item.computed_net}, source says {item.line_net}",
            ))

    lines_net = sum((i.computed_net for i in order.items), Decimal(0))
    if lines_net != money(order.net_total):
        issues.append(Issue("net", f"sum of lines {lines_net} ≠ net total {order.net_total}"))

    vat = sum(vat_by_rate(order).values(), Decimal(0))
    if vat != money(order.vat_total):
        issues.append(Issue("vat", f"VAT by rate {vat} ≠ VAT total {order.vat_total}"))

    if money(order.net_total + order.vat_total) != money(order.gross_total):
        issues.append(Issue(
            "gross", f"net {order.net_total} + VAT {order.vat_total} ≠ gross total {order.gross_total}"
        ))

    if order.payment.status == "PAID" and order.payment.paid_on is None:
        issues.append(Issue("payment", "status is PAID but no payment date was extracted"))

    if order.payment.paid_on is not None and order.payment.paid_on < order.order_date:
        issues.append(Issue(
            "payment_date", f"payment date {order.payment.paid_on} is before the order date {order.order_date}"
        ))

    return issues
