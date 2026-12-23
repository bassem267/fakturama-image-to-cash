"""An in-memory Fakturama behind the `Driver` interface, for unit tests and `run --simulate`.

It keeps a database (documents, contacts, products, VAT rates, payment methods) and one editor.
The database survives a simulated crash, the editor doesn't, which is how a real crash behaves:
saved data stays, unsaved edits are lost. `crash_on` raises `SimulatedCrash` the n-th time a
method is called, *after* that call took effect (e.g. after Save wrote the Order).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from order_bot.flow.driver import (ContactRow, DocRow, Editor, Header, InvoiceHeader, LineRow, PaymentState,
                                   ProductRow, VatRow)
from order_bot.models import Debtor, LineItem, money



def _fold(text: str) -> str:
    return text.strip().upper().translate(str.maketrans("OIL|", "0111"))

class SimulatedCrash(BaseException):
    """BaseException, like a killed process: the engine doesn't catch it."""


@dataclass
class FakeDb:
    documents: list[dict] = field(default_factory=list)
    contacts: list[ContactRow] = field(default_factory=list)
    products: list[ProductRow] = field(default_factory=list)
    # a fresh Fakturama 2.2.1 database has one VAT, "Tax-free" (live, 2026-12-08); value → code
    vats: list[tuple[VatRow, str]] = field(default_factory=lambda: [(VatRow("Tax-free", Decimal(0)), "Z")])
    payment_methods: list[str] = field(default_factory=list)
    counters: dict[str, itertools.count] = field(default_factory=lambda: {
        "Order": itertools.count(1), "Invoice": itertools.count(1), "contact": itertools.count(1)})


PREFIX = {"Order": "PO", "Invoice": "IN"}


class FakeFakturama:
    def __init__(self, db: FakeDb | None = None, currency_symbol: str = "€", crash_on: tuple[str, int] | None = None):
        self.db = db or FakeDb()
        self.symbol = currency_symbol
        self.crash_on = crash_on
        self.calls: dict[str, int] = {}
        self.seen_skus: set[str] = set()
        self.ed: dict | None = None  # the editor in front

    # --- helpers -------------------------------------------------------------------------------
    def _called(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1
        if self.crash_on and self.crash_on == (name, self.calls[name]):
            raise SimulatedCrash(f"simulated crash after {name}")

    def _next_no(self, kind: str) -> str:
        return f"{PREFIX[kind]}{next(self.db.counters[kind]):06d}"

    def _need_editor(self) -> dict:
        if not self.ed:
            raise RuntimeError("no editor open")
        return self.ed

    def _doc(self, number: str) -> dict | None:
        return next((d for d in self.db.documents if d["number"] == number), None)

    # --- documents -----------------------------------------------------------------------------
    def documents(self, cust_ref: str) -> list[DocRow]:
        return [DocRow(d["kind"], d["number"], d["cust_ref"], d["total"], d["paid"], d.get("source_order"))
                for d in self.db.documents if d["cust_ref"] == cust_ref]

    def open_document(self, number: str) -> None:
        d = self._doc(number)
        if d is None:
            raise RuntimeError(f"no document {number}")
        self.ed = {**{k: (list(v) if isinstance(v, list) else v) for k, v in d.items()}, "dirty": False, "saved": True}

    def editor(self) -> Editor | None:
        e = self.ed
        return Editor(e["kind"], e["number"], e["cust_ref"], e["dirty"]) if e else None

    def open_new_order(self) -> str:
        self.ed = {"kind": "Order", "number": self._next_no("Order"), "cust_ref": "", "date": date.today(),
                   "price_mode": "Gross", "contact_id": None, "lines": [], "dirty": True, "saved": False,
                   "paid": False, "paid_on": None, "pay_value": None, "method": None}
        return self.ed["number"]

    def header(self) -> Header:
        e = self._need_editor()
        return Header(e["number"], e["date"], e["cust_ref"], e["price_mode"])

    def set_header(self, name: str, value: str) -> str:
        e = self._need_editor()
        if name == "date":
            e["date"] = date.fromisoformat(value)
            shown = e["date"].isoformat()
        elif name == "cust_ref":
            e["cust_ref"] = shown = value
        elif name == "price_mode":
            e["price_mode"] = shown = value
        else:
            raise ValueError(name)
        e["dirty"] = True
        return shown

    def save(self) -> None:
        e = self._need_editor()
        net, vat, gross = self._sums(e)
        row = {k: e[k] for k in ("kind", "number", "cust_ref", "date", "price_mode", "contact_id", "paid",
                                 "paid_on", "pay_value", "method")}
        row |= {"lines": list(e["lines"]), "total": gross, "source_order": e.get("source_order")}
        existing = self._doc(e["number"])
        if existing:
            existing.update(row)
        else:
            self.db.documents.append(row)
        e["dirty"], e["saved"] = False, True
        self._called("save")

    def create_follow_up_invoice(self) -> str:
        e = self._need_editor()
        if e["kind"] != "Order" or not e["saved"]:
            raise RuntimeError("follow-up needs a saved Order in front")
        self.ed = {**e, "kind": "Invoice", "number": self._next_no("Invoice"), "lines": list(e["lines"]),
                   "source_order": e["number"], "dirty": True, "saved": False}
        self._called("create_follow_up_invoice")
        return self.ed["number"]

    # --- debtor --------------------------------------------------------------------------------
    def selected_contact(self) -> ContactRow | None:
        cid = self._need_editor()["contact_id"]
        return next((c for c in self.db.contacts if c.contact_id == cid), None)

    def find_contacts(self, company: str) -> list[ContactRow]:
        return [c for c in self.db.contacts if company.lower() in c.company.lower()]

    def start_contact(self, debtor: Debtor) -> None:
        self.draft = debtor  # the New Debtor editor (lost on a crash, like any unsaved editor)
        self.draft_methods = list(self.db.payment_methods)  # like 2.2.1: the list is filled when it opens
        self._called("start_contact")

    def contact_payment_methods(self) -> list[str]:
        return list(self.draft_methods)

    def discard_contact(self) -> None:
        self.draft = None
        self._called("discard_contact")

    def finish_contact(self, payment_method: str) -> ContactRow:
        from order_bot.flow.engine import ManualReview

        if payment_method not in self.draft_methods:
            raise ManualReview(f"{payment_method!r} is not in the Debtor's Payment list", {})
        d = self.draft
        c = ContactRow(str(next(self.db.counters["contact"])), d.company, d.first_name, d.last_name,
                       d.billing, None if d.same_addresses else d.delivery)
        self.db.contacts.append(c)
        self.draft = None
        self._called("finish_contact")
        return c

    def select_contact(self, contact_id: str) -> None:
        e = self._need_editor()
        e["contact_id"], e["dirty"] = contact_id, True

    # --- master data ---------------------------------------------------------------------------
    def payment_methods(self, name: str) -> list[str]:
        return [m for m in self.db.payment_methods if name.lower() in m.lower()]

    def create_payment_method(self, name: str, code: str) -> None:
        self.db.payment_methods.append(name)

    def vats(self) -> list[VatRow]:
        return [v for v, _ in self.db.vats]

    def vat_code(self, name: str) -> str:
        return next(code for v, code in self.db.vats if v.name == name)

    def create_vat(self, rate: Decimal) -> None:
        from order_bot.flow.ensure import vat_name

        self.db.vats.append((VatRow(vat_name(rate), rate), "S"))


    def create_product(self, item: LineItem) -> None:
        self.db.products.append(ProductRow(item.sku, item.description, item.product_gross_price, item.vat_pct))
        self.seen_skus.add(item.sku)
        self._called("create_product")

    # --- lines ---------------------------------------------------------------------------------
    def lines(self) -> list[LineRow]:
        return list(self._need_editor()["lines"])

    def select_product(self, sku: str) -> str | None:
        """Like 2.2.1: the search filters by substring; one row left is taken at once (even if it
        isn't the exact SKU); several rows → the exact one is picked; none → Cancel."""
        from order_bot.flow.engine import ManualReview

        # the live driver reads the rows by OCR and compares them up to O/0 and I/1 (fold), so the
        # fake lists what the bot would see, not only Fakturama's own text filter
        shown = [p for p in self.db.products if _fold(sku) in _fold(p.sku)]
        self.seen_skus |= {p.sku for p in shown}
        exact = [p for p in shown if p.sku == sku]
        if len(shown) == 1:
            p = shown[0]
        elif len(exact) == 1:
            p = exact[0]
        elif len(exact) > 1:
            raise ManualReview(f"{len(exact)} products with SKU {sku}", {"sku": sku})
        else:
            return None
        self._add_line(p)
        return p.sku

    def known_skus(self) -> set[str]:
        return set(self.seen_skus)

    def _add_line(self, p: ProductRow) -> None:
        e = self._need_editor()
        net = money(p.gross_price / (1 + p.vat_pct / 100))
        e["lines"].append(LineRow(p.sku, Decimal(1), net, Decimal(0)))
        e["dirty"] = True

    def set_line(self, sku: str, quantity: Decimal, unit_net: Decimal, discount_pct: Decimal) -> None:
        e = self._need_editor()
        e["lines"] = [replace(ln, quantity=quantity, unit_net=unit_net, discount_pct=discount_pct)
                      if ln.sku == sku else ln for ln in e["lines"]]
        e["dirty"] = True

    def _sums(self, e: dict) -> tuple[Decimal, Decimal, Decimal]:
        net = vat = Decimal(0)
        for ln in e["lines"]:
            p = next(p for p in self.db.products if p.sku == ln.sku)
            line_net = money(ln.quantity * ln.unit_net * (1 - ln.discount_pct / 100))
            net += line_net
            vat += money(line_net * p.vat_pct / 100)
        return net, vat, net + vat

    def totals(self) -> dict[str, str]:
        _, vat, gross = self._sums(self._need_editor())
        return {"VAT": f"{self.symbol}{vat:,.2f}", "Total": f"{self.symbol}{gross:,.2f}"}

    # --- payment -------------------------------------------------------------------------------
    def invoice_header(self) -> InvoiceHeader:
        e = self._need_editor()
        if e["kind"] != "Invoice":
            raise RuntimeError("no Invoice in front")
        self._called("invoice_header")
        # a follow-up Invoice keeps the Order's date in its Order Date field
        return InvoiceHeader(e["cust_ref"], e["date"], e["price_mode"], e.get("vat", "With VAT"))

    def payment(self) -> PaymentState:
        e = self._need_editor()
        return PaymentState(e["method"], e["paid"], e["paid_on"], e["pay_value"])

    def set_payment(self, method: str, paid: bool, paid_on: date | None, value: Decimal | None) -> None:
        e = self._need_editor()
        e.update(method=method, paid=paid, paid_on=paid_on, pay_value=value, dirty=True)
