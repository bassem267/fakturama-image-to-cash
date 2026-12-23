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
    return _drv(ctx).documents(ctx["order"].external_ref)


def same_no(a: str | None, b: str | None) -> bool:
    """Document numbers are equal up to the letters OCR swaps with digits (O/0, I/1): a number read
    from the Documents list (OCR) is compared with one read from the editor (UIA)."""
    if a is None or b is None:
        return a is b
    from order_bot.codes import fold_ocr  # dashes, spaces, O/0, I/1

    return fold_ocr(a) == fold_ocr(b)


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
        contact = create_debtor(ctx)
        ctx["created"] = ctx.get("created", []) + [f"contact {contact.contact_id}"]
    _drv(ctx).select_contact(contact.contact_id)
    shown = _drv(ctx).selected_contact()
    if not (shown and _addresses_ok(shown, d)):
        # an existing Debtor whose stored addresses differ: master data is never edited (D-004)
        raise ManualReview("the selected Debtor's Invoice/Delivery address differs from the order; master data is never edited (D-004)",
                           {"contact_id": contact.contact_id})


def create_debtor(ctx: Ctx) -> ContactRow:
    """2.5-2.11: New Contact from the left panel; fields, addresses (D-004), Miscellaneous; then the
    Payment tab. When the exact Payment Method isn't in its list, the Debtor editor stays open while
    Data › terms of payment is searched and, if no exact row exists, the method is created there
    (2.10.1-2.10.6); then back to the Debtor, select it, Save once."""
    order: Order = ctx["order"]
    drv = _drv(ctx)
    drv.start_contact(order.debtor)
    method = order.payment.method
    offered = drv.contact_payment_methods().count(method)
    if offered > 1:
        raise ManualReview(f"the Debtor's Payment list shows {method!r} {offered} times; not choosing one", {})
    if not offered:
        if not payment_method_exists(ctx):
            drv.create_payment_method(method, order.payment.payment_code)
            ctx["created"] = ctx.get("created", []) + [f"payment method {method}"]
        if method not in drv.contact_payment_methods():
            # 2.2.1 fills the Debtor's Payment list when the editor opens, so a method made while it
            # is open isn't offered (D-026): close it unsaved, open New Contact again, refill.
            drv.discard_contact()
            drv.start_contact(order.debtor)
    return drv.finish_contact(method)


def payment_method_exists(ctx: Ctx) -> bool:
    """2.10.2: one exact row → reuse it; several exact rows → stop for review."""
    method = ctx["order"].payment.method
    return _one([m for m in _drv(ctx).payment_methods(method) if m == method], f"payment methods named {method!r}") is not None


# --- stage 3: per item, in source order: select or create the Product, then complete the line ----

def vat_name(rate: Decimal) -> str:
    """3.4: "VAT" followed by the percentage, e.g. VAT 19%."""
    return f"VAT {rate.normalize():f}%"


def vat_exists(ctx: Ctx, rate: Decimal) -> bool:
    """3.5: reuse one row only when Name, Value and code S all match; any conflict stops."""
    name = vat_name(rate)
    row = _one([v for v in _drv(ctx).vats() if v.name == name], f"VATs named {name!r}")
    if row is None:
        return False
    if row.value != rate:
        raise ManualReview(f"{name} exists with value {row.value}%", {"name": name, "value": str(row.value)})
    code = _drv(ctx).vat_code(name)
    if code != "S":
        raise ManualReview(f"{name} exists with VAT code {code!r}, not S (Standard rate)", {"name": name, "code": code})
    return True


def _other_skus_alike(ctx: Ctx, sku: str) -> list[str]:
    """Other SKUs, known as typed text (this order's items, products the driver created or saw as
    separate rows), that equal `sku` up to O/0 and I/1: then a tolerant match can't tell them apart."""
    known = {it.sku for it in ctx["order"].items} | set(_drv(ctx).known_skus())
    return sorted(k for k in known if k != sku and same_no(k, sku))


def sku_matches(ctx: Ctx, read: str | None, sku: str) -> bool:
    """D-027: a SKU read by OCR is `sku` if it is exactly `sku`, or equal up to O/0 and I/1 swaps
    when no other known SKU is equal the same way. Ambiguous → manual review, never a guess."""
    if read is None:
        return False
    if read.strip() == sku:
        return True
    if not same_no(read, sku):
        return False
    alike = _other_skus_alike(ctx, sku)
    if alike:
        raise ManualReview(f"{read!r} could be {sku!r} or {', '.join(map(repr, alike))} (O/0, I/1 look alike); "
                           f"not choosing one", {"read": read, "sku": sku, "alike": alike})
    return True


def _line_for(ctx: Ctx, sku: str, lines: list | None = None):
    # the Items grid is read by OCR: an exact SKU first, else one equal up to O/0 and I/1 if unambiguous
    lines = _drv(ctx).lines() if lines is None else lines
    exact = [ln for ln in lines if ln.sku.strip() == sku]
    if exact:
        return _one(exact, f"lines with SKU {sku}")
    return _one([ln for ln in lines if sku_matches(ctx, ln.sku, sku)], f"lines with SKU {sku}")


def ensure_product(item: LineItem) -> tuple:
    def ok(ctx: Ctx) -> bool:
        """Already done when the Order has this SKU's line (a re-run)."""
        return _line_for(ctx, item.sku) is not None

    def act(ctx: Ctx) -> None:
        drv = _drv(ctx)
        added = drv.select_product(item.sku)  # 3.2-3.3: the Order's selector is the existence check
        if added is None:  # no exact SKU: Cancel was clicked; create it (3.4-3.11)
            if not vat_exists(ctx, item.vat_pct):  # 3.4-3.5, before New product (3.7)
                drv.create_vat(item.vat_pct)  # 3.6
                ctx["created"] = ctx.get("created", []) + [f"VAT {item.vat_pct}%"]
            drv.create_product(item)
            ctx["created"] = ctx.get("created", []) + [f"product {item.sku}"]
            added = drv.select_product(item.sku)  # 3.12: reselect from the still-open Order
            if added is None:
                raise ManualReview(f"{item.sku} not found in Select a product after creating it", {"sku": item.sku})
        if not sku_matches(ctx, added, item.sku):
            raise ManualReview(f"Select a product added {added!r}, not {item.sku!r}; the Order is left unsaved",
                               {"sku": item.sku, "added": added})

    return ok, act


def ensure_line(item: LineItem) -> tuple:
    def ok(ctx: Ctx) -> bool:
        line = _line_for(ctx, item.sku)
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
        if _line_for(ctx, item.sku) is None:
            raise ManualReview(f"no line for {item.sku}: its Product step didn't add one", {"sku": item.sku})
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


def invoice_copy_problems(ctx: Ctx) -> list[str]:
    """5.1: what the linked Invoice must have copied from the Order: Cust.Ref., Order Date, price mode
    and VAT, the Invoice and Delivery address, every item line, and the totals. Each is compared with
    the source order, which the Order itself was checked against before it was saved. Returns what
    differs; addresses are named, not quoted, so no personal data lands in the review file."""
    order: Order = ctx["order"]
    drv = _drv(ctx)
    h = drv.invoice_header()
    problems = []
    if not same_value("text", order.external_ref, h.cust_ref):
        problems.append(f"Cust.Ref. is {h.cust_ref!r}, the order says {order.external_ref!r}")
    if h.order_date != order.order_date:
        problems.append(f"Order Date is {h.order_date}, the order says {order.order_date}")
    if h.price_mode != "Net":
        problems.append(f"price mode is {h.price_mode!r}, not 'Net'")
    if h.vat != "With VAT":
        problems.append(f"VAT is {h.vat!r}, not 'With VAT'")
    contact = drv.selected_contact()
    if contact is None:
        problems.append("no address on the Invoice")
    else:
        if _place(contact.billing) != _place(order.debtor.billing):
            problems.append("the Invoice address differs from the order's billing address")
        if _place(contact.delivery or contact.billing) != _place(order.debtor.delivery):
            problems.append("the Delivery address differs from the order's delivery address")
    lines = drv.lines()  # one read of the grid for all items
    if len(lines) != len(order.items):
        problems.append(f"{len(lines)} item line(s), the order has {len(order.items)}")
    for item in order.items:
        line = _line_for(ctx, item.sku, lines)
        if line is None:
            problems.append(f"no line for {item.sku}")
            continue
        shown = {"Qty.": line.quantity, "U.Price": line.unit_net, "Discount": line.discount_pct,
                 "VAT": line.vat_pct, "Price": line.price}
        want = {"Qty.": item.quantity, "U.Price": item.unit_net, "Discount": item.discount_pct,
                "VAT": item.vat_pct, "Price": item.line_net}
        problems += [f"line {item.sku}: {col} is {shown[col]}, the order says {want[col]}"
                     for col in want if shown[col] is not None and shown[col] != want[col]]
    totals = drv.totals()
    problems += totals_mismatches(totals, {"VAT": order.vat_total, "Total": order.gross_total}, order.currency)
    # what was read, for the step's line in the audit log (no address in it)
    ctx["invoice_copy"] = {"cust_ref": h.cust_ref, "order_date": str(h.order_date), "price_mode": h.price_mode,
                           "vat": h.vat, "addresses": "read" if contact else "none", "lines": len(lines), **totals}
    return problems


def confirm_invoice_copy(ctx: Ctx) -> None:
    """5.1, once per run, with the Invoice editor in front and before its payment is touched: a
    wrong copy stops the run with the Invoice unsaved."""
    if ctx.get("invoice_copy_checked"):
        return
    problems = invoice_copy_problems(ctx)
    if problems:
        raise ManualReview("the linked Invoice doesn't show what the Order has (5.1); it is left unsaved",
                           {"problems": problems})
    ctx["invoice_copy_checked"] = True


def _wanted_payment(order: Order):
    paid = order.payment.status == "PAID"
    return order.payment.method, paid, order.payment.paid_on if paid else None, order.gross_total if paid else None


def payment_ok(ctx: Ctx) -> bool:
    ed = _drv(ctx).editor()
    if not (ed and ed.kind == "Invoice"):
        inv = _one(_invoices(ctx), "Invoices with this Cust.Ref.")
        return bool(inv and inv.paid == (ctx["order"].payment.status == "PAID"))
    confirm_invoice_copy(ctx)  # 5.1 comes first, also when the payment is already as wanted
    p = _drv(ctx).payment()
    return (p.method, p.paid, p.paid_on, p.value) == _wanted_payment(ctx["order"])


def ensure_payment(ctx: Ctx) -> None:
    """5.1: confirm what the Invoice copied from the Order. 5.2-5.3: payment method; PAID → paid on
    the payment date with value = invoice total."""
    _invoice_in_front(ctx)
    confirm_invoice_copy(ctx)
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
        Step("ensure_debtor_selected", ensure_debtor_selected, check=debtor_ok, retries=0, brief_ref="2.1-2.13",
             timeout=300,  # live: a new Debtor, its payment method and the reopen (D-026) take ~1.5 min
             target=order.debtor.company,
             observe=lambda c: (s := _drv(c).selected_contact()) and f"{s.contact_id}: {s.company}"),
    ]
    for n, item in enumerate(order.items, start=1):  # 3.1 / 3.17: one item at a time, in source order
        ok, act = ensure_product(item)
        steps.append(Step(f"ensure_product_{n}", act, check=ok, retries=0, brief_ref="3.2-3.12", timeout=300,
                          target=f"{item.sku} (VAT {item.vat_pct}% if created)"))
        ok, act = ensure_line(item)
        steps.append(Step(f"ensure_line_{n}", act, check=ok, brief_ref="3.13-3.16",
                          # live: the check and the verify each read the whole grid, ~2 s a line
                          timeout=60 + 10 * len(order.items),
                          target=f"{item.sku} × {item.quantity} @ {item.unit_net} −{item.discount_pct}%",
                          observe=lambda c, s=item.sku: [str(ln) for ln in _drv(c).lines() if same_no(ln.sku, s)]))
    steps += [
        Step("check_order_totals", check_totals, writes=False, retries=0, brief_ref="4.1-4.3",
             target="VAT and Total = source", observe=lambda c: _drv(c).totals()),
        Step("ensure_order_saved", save_editor, check=order_saved, retries=0, brief_ref="4.4-4.5",
             target="Order saved once"),
        Step("ensure_invoice_linked", ensure_invoice, check=invoice_exists, retries=0, brief_ref="4.6-4.7",
             target="follow-up Invoice", observe=lambda c: c.get("invoice_no")),
        Step("ensure_invoice_payment", ensure_payment, check=payment_ok, brief_ref="5.1-5.3",
             timeout=60 + 10 * len(order.items),  # live: 5.1 reads the whole Items grid once
             target=f"copied fields = source; {order.payment.method}, {order.payment.status}",
             observe=lambda c: c.get("invoice_copy")),
        Step("ensure_invoice_saved", save_editor, check=invoice_saved, retries=0, brief_ref="5.4",
             target="Invoice saved once"),
        Step("final_check", final_check, writes=False, retries=0, brief_ref="5.5-5.6",
             target="one Order, one Invoice, totals, paid state"),
    ]
    return steps
