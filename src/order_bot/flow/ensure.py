"""The brief's Order-first flow as ensure-steps (D-012): each step says what must be true, checks
whether it already is, acts only if not, then verifies. Re-running after a crash continues where
the last run stopped, without duplicates; the Cust.Ref. is the key that finds earlier work (D-008).

Rules carried through every step:
  - a wrong entry is worse than none: ambiguity (two matching Debtors, two Orders with the same
    Cust.Ref., an existing Debtor with a different delivery address, D-004) → ManualReview
  - every write is read back (the driver returns what the UI shows, compared by `same_value`)
  - steps that Save run with retries=0; each editor is saved once
  - read-only steps are writes=False, so --dry-run runs them

Brief step numbers are in `brief_ref`.
"""
from __future__ import annotations

from decimal import Decimal

from order_bot.fakturama.safety import same_value, totals_mismatches
from order_bot.flow.driver import ContactRow, Driver
from order_bot.flow.engine import Ctx, ManualReview, Step
from order_bot.models import Debtor, LineItem, Order


def _drv(ctx: Ctx) -> Driver:
    return ctx["driver"]


def _orders(ctx: Ctx) -> list:
    return [d for d in _documents(ctx) if d.kind == "Order"]


def _invoices(ctx: Ctx) -> list:
    return [d for d in _documents(ctx) if d.kind == "Invoice"]


def _documents(ctx: Ctx) -> list:
    try:
        return _drv(ctx).documents(ctx["order"].external_ref)
    except NotImplementedError:
        if ctx.get("skip_duplicate_check"):
            return []  # --skip-duplicate-check: assume a fresh database, knowingly
        raise


def same_no(a: str | None, b: str | None) -> bool:
    """Document numbers are equal up to the letters OCR swaps with digits (O/0, I/1): a number read
    from the Documents list (OCR) is compared with one read from the editor (UIA)."""
    if a is None or b is None:
        return a is b
    fold = str.maketrans("OIL|", "0111")
    return a.strip().upper().translate(fold) == b.strip().upper().translate(fold)


def _one(rows: list, what: str):
    if len(rows) > 1:
        raise ManualReview(f"{len(rows)} {what} found; expected at most one",
                           {"found": [getattr(r, "number", None) or str(r) for r in rows]})
    return rows[0] if rows else None


# --- stage 1: the Order editor and its header --------------------------------------------------

def _order_in_front(ctx: Ctx) -> bool:
    ed = _drv(ctx).editor()
    if not ed or ed.kind != "Order":
        return False
    saved = _one(_orders(ctx), "Orders with this Cust.Ref.")
    if saved:
        return same_no(ed.number, saved.number)
    return ed.number == ctx.get("order_no")  # the new, unsaved Order this run opened


def ensure_order_open(ctx: Ctx) -> None:
    """Resume the saved Order with this Cust.Ref. if there is one, else open a New Order (1.3-1.4)."""
    saved = _one(_orders(ctx), "Orders with this Cust.Ref.")
    if saved:
        _drv(ctx).open_document(saved.number)
        ed = _drv(ctx).editor()
        ctx["order_no"] = ed.number if ed else saved.number  # the editor's No. (UIA), not the list's OCR
    else:
        ctx["order_no"] = _drv(ctx).open_new_order()  # 1.4: keep the proposed No., record it


def _wanted_header(order: Order) -> dict[str, str]:
    return {"date": order.order_date.isoformat(), "cust_ref": order.external_ref, "price_mode": "Net"}


def _header_now(ctx: Ctx) -> dict[str, str]:
    h = _drv(ctx).header()
    return {"date": h.date.isoformat() if h.date else "", "cust_ref": h.cust_ref, "price_mode": h.price_mode}


def header_ok(ctx: Ctx) -> bool:
    now, want = _header_now(ctx), _wanted_header(ctx["order"])
    return all(same_value("date" if k == "date" else "text", want[k], now[k]) for k in want)


def ensure_order_header(ctx: Ctx) -> None:
    """Date, Cust.Ref., Net price mode (1.5-1.7); each write read back."""
    now, want = _header_now(ctx), _wanted_header(ctx["order"])
    for field, value in want.items():
        kind = "date" if field == "date" else "text"
        if same_value(kind, value, now[field]):
            continue
        shown = _drv(ctx).set_header(field, value)
        if not same_value(kind, value, shown):
            raise ManualReview(f"read-back mismatch in {field}", {"field": field, "expected": value, "actual": shown})


# --- stage 2: Debtor -----------------------------------------------------------------------------

def _place(a) -> tuple[str, str, str, str]:
    """Where an address is. The name line is left out: Fakturama's address box shows the company
    there, and the Select-the-address list shows no street at all."""
    return tuple(" ".join(v.split()).casefold() for v in (a.street, a.zip, a.city, a.country))


def _matches(c: ContactRow, d: Debtor) -> bool:
    """2.3: an exact row has the same Company, First Name, Name, ZIP and City."""
    return (c.company == d.company and c.first_name == d.first_name and c.last_name == d.last_name
            and c.billing.zip == d.billing.zip and c.billing.city == d.billing.city)


def _addresses_ok(c: ContactRow, d: Debtor) -> bool:
    """2.4 / 2.13: the populated Invoice address and Delivery address match the source."""
    return _place(c.billing) == _place(d.billing) and _place(c.delivery or c.billing) == _place(d.delivery)


def debtor_ok(ctx: Ctx) -> bool:
    c = _drv(ctx).selected_contact()
    d = ctx["order"].debtor
    return bool(c and _matches(c, d) and _addresses_ok(c, d))


def ensure_debtor_selected(ctx: Ctx) -> None:
    """Select the one exact Debtor, or create it when none exists (2.1-2.13, D-004)."""
    d: Debtor = ctx["order"].debtor
    rows = _drv(ctx).find_contacts(d.company)
    exact = [c for c in rows if _matches(c, d)]
    if len(exact) > 1:
        raise ManualReview(f"{len(exact)} Debtors match exactly; not choosing one",
                           {"contact_ids": [c.contact_id for c in exact]})
    if exact:
        contact = exact[0]
    else:
        similar = [c for c in rows if c.company == d.company]
        if similar:
            raise ManualReview(f"{len(similar)} Debtor(s) with company {d.company!r} differ in name, ZIP or "
                               "city; not creating a near-duplicate", {"contact_ids": [c.contact_id for c in similar]})
        contact = _drv(ctx).create_contact(d, ctx["order"].payment.method)
        ctx["created"] = ctx.get("created", []) + [f"contact {contact.contact_id}"]
    _drv(ctx).select_contact(contact.contact_id)
    shown = _drv(ctx).selected_contact()
    if not (shown and _addresses_ok(shown, d)):
        # an existing Debtor whose stored addresses differ: master data is never edited (D-004)
        raise ManualReview("the selected Debtor's Invoice/Delivery address differs from the order; master data is never edited (D-004)",
                           {"contact_id": contact.contact_id})


# --- master data: payment method, VAT, products --------------------------------------------------

def payment_method_ok(ctx: Ctx) -> bool:
    """2.10.2: one exact row → reuse it; several → stop for review."""
    method = ctx["order"].payment.method
    return _one([m for m in _drv(ctx).payment_methods(method) if m == method], f"payment methods named {method!r}") is not None


def ensure_payment_method(ctx: Ctx) -> None:
    pay = ctx["order"].payment
    _drv(ctx).create_payment_method(pay.method, pay.payment_code)


def vat_name(rate: Decimal) -> str:
    """3.4: "VAT" followed by the percentage, e.g. VAT 19%."""
    return f"VAT {rate.normalize():f}%"


def ensure_vat(rate: Decimal) -> tuple:
    name = vat_name(rate)

    def ok(ctx: Ctx) -> bool:
        """3.5: reuse one row only when Name, Value and code S all match; any conflict stops."""
        row = _one([v for v in _drv(ctx).vats() if v.name == name], f"VATs named {name!r}")
        if row is None:
            return False
        if row.value != rate:
            raise ManualReview(f"{name} exists with value {row.value}%", {"name": name, "value": str(row.value)})
        code = _drv(ctx).vat_code(name)
        if code != "S":
            raise ManualReview(f"{name} exists with VAT code {code!r}, not S (Standard rate)", {"name": name, "code": code})
        return True

    def act(ctx: Ctx) -> None:
        _drv(ctx).create_vat(rate)  # 3.4-3.6: "VAT {rate}%", code S

    return ok, act


def ensure_product(item: LineItem) -> tuple:
    def ok(ctx: Ctx) -> bool:
        exact = [p for p in _drv(ctx).find_products(item.sku) if p.sku == item.sku]
        return _one(exact, f"products with SKU {item.sku}") is not None

    def act(ctx: Ctx) -> None:
        _drv(ctx).create_product(item)  # 3.7-3.12: gross price = unit net × (1 + VAT)

    return ok, act


def ensure_line(item: LineItem) -> tuple:
    def ok(ctx: Ctx) -> bool:
        line = _one([ln for ln in _drv(ctx).lines() if ln.sku == item.sku], f"lines with SKU {item.sku}")
        if not (line and line.quantity == item.quantity and line.unit_net == item.unit_net
                and line.discount_pct == item.discount_pct):
            return False
        # 3.14 / 3.16: the line's VAT and Price as Fakturama computed them
        if line.vat_pct is not None and line.vat_pct != item.vat_pct:
            raise ManualReview(f"line {item.sku} has VAT {line.vat_pct}%, the order says {item.vat_pct}%",
                               {"sku": item.sku})
        if line.price is not None and line.price != item.line_net:
            raise ManualReview(f"line {item.sku} Price {line.price} ≠ qty × unit net × (1 − discount) = {item.line_net}",
                               {"sku": item.sku, "shown": str(line.price), "expected": str(item.line_net)})
        return True

    def act(ctx: Ctx) -> None:
        if not any(ln.sku == item.sku for ln in _drv(ctx).lines()):
            _drv(ctx).add_line(item.sku)
        _drv(ctx).set_line(item.sku, item.quantity, item.unit_net, item.discount_pct)

    return ok, act


# --- stage 4: totals, save the Order, follow-up Invoice -----------------------------------------

def check_totals(ctx: Ctx) -> None:
    order: Order = ctx["order"]
    shown = _drv(ctx).totals()
    problems = totals_mismatches(shown, {"VAT": order.vat_total, "Total": order.gross_total}, order.currency)
    if problems:
        raise ManualReview("totals in Fakturama don't match the order",
                           {"problems": problems, "shown": shown,
                            "expected": {"VAT": str(order.vat_total), "Total": str(order.gross_total)}})


def order_saved(ctx: Ctx) -> bool:
    saved = _one(_orders(ctx), "Orders with this Cust.Ref.")
    ed = _drv(ctx).editor()
    in_front = ed is not None and ed.kind == "Order" and saved is not None and same_no(ed.number, saved.number)
    return saved is not None and (not in_front or not ed.dirty)


def save_editor(ctx: Ctx) -> None:
    _drv(ctx).save()


def invoice_exists(ctx: Ctx) -> bool:
    inv = _one(_invoices(ctx), "Invoices with this Cust.Ref.")
    ed = _drv(ctx).editor()
    if inv:
        ctx["invoice_no"] = inv.number
        return True
    return bool(ed and ed.kind == "Invoice" and ed.cust_ref == ctx["order"].external_ref)


def ensure_invoice(ctx: Ctx) -> None:
    """Follow-up Invoice from the saved Order (4.6-4.7), never the toolbar's New Invoice."""
    order_row = _one(_orders(ctx), "Orders with this Cust.Ref.")
    ed = _drv(ctx).editor()
    if not (ed and ed.kind == "Order" and same_no(ed.number, order_row.number)):
        _drv(ctx).open_document(order_row.number)
    ctx["invoice_no"] = _drv(ctx).create_follow_up_invoice()


# --- stage 5: payment, save the Invoice, final check -------------------------------------------

def _invoice_in_front(ctx: Ctx) -> None:
    ed = _drv(ctx).editor()
    inv = _one(_invoices(ctx), "Invoices with this Cust.Ref.")
    if ed and ed.kind == "Invoice":
        return
    if inv is None:
        raise ManualReview("no Invoice to edit")
    _drv(ctx).open_document(inv.number)


def _wanted_payment(order: Order):
    paid = order.payment.status == "PAID"
    return order.payment.method, paid, order.payment.paid_on if paid else None, order.gross_total if paid else None


def payment_ok(ctx: Ctx) -> bool:
    ed = _drv(ctx).editor()
    if not (ed and ed.kind == "Invoice"):
        inv = _one(_invoices(ctx), "Invoices with this Cust.Ref.")
        return bool(inv and inv.paid == (ctx["order"].payment.status == "PAID"))
    p = _drv(ctx).payment()
    return (p.method, p.paid, p.paid_on, p.value) == _wanted_payment(ctx["order"])


def ensure_payment(ctx: Ctx) -> None:
    """5.2-5.3: payment method; PAID → paid on the payment date with value = invoice total."""
    _invoice_in_front(ctx)
    _drv(ctx).set_payment(*_wanted_payment(ctx["order"]))


def invoice_saved(ctx: Ctx) -> bool:
    inv = _one(_invoices(ctx), "Invoices with this Cust.Ref.")
    ed = _drv(ctx).editor()
    in_front = ed is not None and ed.kind == "Invoice"
    return inv is not None and (not in_front or not ed.dirty)


def final_check(ctx: Ctx) -> None:
    """5.5-5.6: exactly one Order and one Invoice with this Cust.Ref.; totals and paid state as the source."""
    order: Order = ctx["order"]
    orders, invoices = _orders(ctx), _invoices(ctx)
    problems = []
    if len(orders) != 1 or len(invoices) != 1:
        problems.append(f"{len(orders)} Order(s) and {len(invoices)} Invoice(s) with Cust.Ref. {order.external_ref}")
    for row in orders + invoices:
        if abs(row.total - order.gross_total) > Decimal("0.01"):
            problems.append(f"{row.kind} {row.number} total {row.total}, the order says {order.gross_total}")
    for inv in invoices:
        if inv.paid != (order.payment.status == "PAID"):
            problems.append(f"Invoice {inv.number} paid={inv.paid}, the order is {order.payment.status}")
        if orders and inv.source_order is not None and not same_no(inv.source_order, orders[0].number):
            problems.append(f"Invoice {inv.number} is linked to {inv.source_order}, not {orders[0].number}")
    if problems:
        raise ManualReview("final check failed", {"problems": problems})
    ctx["order_no"], ctx["invoice_no"] = orders[0].number, invoices[0].number


# --- the flow ------------------------------------------------------------------------------------

def build_steps(order: Order) -> list[Step]:
    steps = [
        Step("ensure_order_open", ensure_order_open, check=_order_in_front, retries=0, brief_ref="1.3-1.4",
             target=f"Order editor for {order.external_ref}", observe=lambda c: c.get("order_no")),
        Step("ensure_order_header", ensure_order_header, check=header_ok, brief_ref="1.5-1.7",
             target="date, Cust.Ref., Net", observe=_header_now),
        Step("ensure_payment_method", ensure_payment_method, check=payment_method_ok, retries=0,
             brief_ref="2.10.4", target=order.payment.method),
        Step("ensure_debtor_selected", ensure_debtor_selected, check=debtor_ok, retries=0, brief_ref="2.1-2.13",
             target=order.debtor.company,
             observe=lambda c: (s := _drv(c).selected_contact()) and f"{s.contact_id}: {s.company}"),
    ]
    for rate in sorted({i.vat_pct for i in order.items}):
        ok, act = ensure_vat(rate)
        steps.append(Step(f"ensure_vat_{rate}", act, check=ok, retries=0, brief_ref="3.4-3.6", target=f"VAT {rate}%"))
    for n, item in enumerate(order.items, start=1):
        ok, act = ensure_product(item)
        steps.append(Step(f"ensure_product_{n}", act, check=ok, retries=0, brief_ref="3.2-3.12", target=item.sku))
    for n, item in enumerate(order.items, start=1):
        ok, act = ensure_line(item)
        steps.append(Step(f"ensure_line_{n}", act, check=ok, brief_ref="3.13-3.16",
                          target=f"{item.sku} × {item.quantity} @ {item.unit_net} −{item.discount_pct}%",
                          observe=lambda c, s=item.sku: [str(ln) for ln in _drv(c).lines() if ln.sku == s]))
    steps += [
        Step("check_order_totals", check_totals, writes=False, retries=0, brief_ref="4.1-4.3",
             target="VAT and Total = source", observe=lambda c: _drv(c).totals()),
        Step("ensure_order_saved", save_editor, check=order_saved, retries=0, brief_ref="4.4-4.5",
             target="Order saved once"),
        Step("ensure_invoice_linked", ensure_invoice, check=invoice_exists, retries=0, brief_ref="4.6-4.7",
             target="follow-up Invoice", observe=lambda c: c.get("invoice_no")),
        Step("ensure_invoice_payment", ensure_payment, check=payment_ok, brief_ref="5.1-5.3",
             target=f"{order.payment.method}, {order.payment.status}"),
        Step("ensure_invoice_saved", save_editor, check=invoice_saved, retries=0, brief_ref="5.4",
             target="Invoice saved once"),
        Step("final_check", final_check, writes=False, retries=0, brief_ref="5.5-5.6",
             target="one Order, one Invoice, totals, paid state"),
    ]
    return steps
