"""`Driver` over the real Fakturama 2.2.1, through UI Automation (and OCR for the opaque grids).

Only what has been checked against the live app is implemented; everything else raises
NotImplementedError with what's missing, which the engine turns into a clean manual-review stop at
that step (nothing after it runs). Every UI target comes from `locators.LOCATORS`.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from order_bot.fakturama import locator as L
from order_bot.fakturama.locators import resolve
from order_bot.fakturama.safety import parse_display_date
from order_bot.flow.driver import ContactRow, DocRow, Editor, Header, LineRow, PaymentState, ProductRow
from order_bot.models import Debtor, LineItem


def _todo(what: str):
    raise NotImplementedError(what)


class LiveDriver:
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self._editor: Editor | None = None  # the editor this run opened; Fakturama's own tabs are not trusted

    @property
    def win(self):
        return L.main_window(timeout=self.timeout)

    # --- documents -----------------------------------------------------------------------------
    def documents(self, cust_ref: str) -> list[DocRow]:
        return _todo("searching Data › Documents for the Cust.Ref. (OCR of the Documents grid) is not built yet; "
                     "pass --skip-duplicate-check to go on knowingly")

    def open_document(self, number: str) -> None:
        _todo("opening a saved document from Data › Documents is not built yet")

    def editor(self) -> Editor | None:
        return self._editor

    def open_new_order(self) -> str:
        win = self.win
        L.invoke(resolve(win, "toolbar.new_order"))
        L.wait_until(lambda: L.by_name(win, "PaneControl", "New Order"), self.timeout, what="New Order editor")
        number = L.wait_until(lambda: L.get_value(resolve(win, "editor.number")).strip() or None, self.timeout,
                              what="proposed No.")
        self._editor = Editor("Order", number, "", dirty=True)
        return number

    def header(self) -> Header:
        win = self.win
        shown_date = L.get_value(resolve(win, "editor.date"))
        try:
            d: date | None = parse_display_date(shown_date)
        except ValueError:
            d = None
        return Header(number=L.get_value(resolve(win, "editor.number")), date=d,
                      cust_ref=L.get_value(resolve(win, "editor.cust_ref")),
                      price_mode=L.get_value(resolve(win, "editor.price_mode")))

    def set_header(self, field: str, value: str) -> str:
        if field == "cust_ref":
            shown = L.set_value(resolve(self.win, "editor.cust_ref"), value)
            if self._editor:
                self._editor = Editor(self._editor.kind, self._editor.number, shown, True)
            return shown
        if field == "date":
            return _todo("Date: typing the date in Fakturama's display format and reading it back is not built yet")
        if field == "price_mode":
            return _todo("Net/Gross combo (ExpandCollapse + select 'Net') is not built yet")
        raise ValueError(field)

    def save(self) -> None:
        _todo("Save (invoke once, then confirm in Data › Documents) is not built yet")

    def create_follow_up_invoice(self) -> str:
        return _todo("follow-up Invoice (the editor's 'Invoice' button) is not built yet")

    # --- debtor --------------------------------------------------------------------------------
    def selected_contact(self) -> ContactRow | None:
        return _todo("reading the selected Debtor from the Addresses box is not built yet")

    def find_contacts(self, company: str) -> list[ContactRow]:
        return _todo("Select-the-address search + OCR of the result rows is not built yet")

    def create_contact(self, debtor: Debtor, payment_method: str) -> ContactRow:
        return _todo("New Contact editor is not built yet")

    def select_contact(self, contact_id: str) -> None:
        _todo("selecting a Debtor row is not built yet")

    # --- master data ---------------------------------------------------------------------------
    def payment_methods(self) -> list[str]:
        return _todo("reading Data › terms of payment is not built yet")

    def create_payment_method(self, name: str, code: str) -> None:
        _todo("creating a payment method is not built yet")

    def vat_rates(self) -> list[Decimal]:
        return _todo("reading Data › VATs is not built yet")

    def create_vat(self, rate: Decimal) -> None:
        _todo("creating a VAT rate is not built yet")

    def find_products(self, sku: str) -> list[ProductRow]:
        return _todo("Select-a-product search + OCR of the result rows is not built yet")

    def create_product(self, item: LineItem) -> None:
        _todo("New product editor is not built yet")

    # --- lines ---------------------------------------------------------------------------------
    def lines(self) -> list[LineRow]:
        return _todo("OCR of the Items grid is not built yet")

    def add_line(self, sku: str) -> None:
        _todo("adding an item line is not built yet")

    def set_line(self, sku: str, quantity: Decimal, unit_net: Decimal, discount_pct: Decimal) -> None:
        _todo("editing item-line cells by keyboard is not built yet")

    def totals(self) -> dict[str, str]:
        win = self.win
        return {"VAT": L.get_value(resolve(win, "editor.vat_total")), "Total": L.get_value(resolve(win, "editor.total"))}

    # --- payment -------------------------------------------------------------------------------
    def payment(self) -> PaymentState:
        return _todo("reading the Invoice's payment fields is not built yet")

    def set_payment(self, method: str, paid: bool, paid_on: date | None, value: Decimal | None) -> None:
        _todo("setting the Invoice's payment fields is not built yet")
