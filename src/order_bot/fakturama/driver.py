"""`Driver` over the real Fakturama 2.2.1, through UI Automation (and OCR for the opaque grids).

Stages 1-5 were run against the live app on 2026-12-08 (docs/evidence/). Anything unclear raises
ManualReview, which the engine turns into a clean stop at that step. Every UI name comes from
`locators.py`.
"""
from __future__ import annotations

import re
import time
from datetime import date
from decimal import Decimal

from order_bot.codes import clean_code, fold_ocr
from order_bot.fakturama import locator as L
from order_bot.fakturama.grid import (Row, click_row, fix_code, grid_pane, matches_shown, matches_shown_code,
                                      read_all, read_stable, scroll_to)
from order_bot.fakturama.locators import DOC_KIND_LABELS, LOCATORS, TITLES, resolve
from order_bot.fakturama.safety import parse_display_date, same_value
from order_bot.flow.driver import ContactRow, DocRow, Editor, Header, InvoiceHeader, LineRow, PaymentState, VatRow
from order_bot.models import Address, Debtor, LineItem


def _maybe(probe):
    try:
        return probe()
    except L.NotFound:
        return None


def fix_percent(text: str) -> str:
    """Windows OCR reads a trailing '%' as '0/0' ('0.00 0/0', 'VAT 190/0'): put the sign back."""
    return re.sub(r"(\d)\s*[0oO]/[0oO](?=\s|$)", r"\1%", text.strip())


def _num(text: str) -> Decimal:
    """'€1,234.50', '2.00', '-10.00%' → Decimal (sign kept)."""
    # a numeric cell has no letters: O and I/l are OCR misreads of 0 and 1 ('€40.OO')
    t = text.replace(" ", "")
    while True:  # only next to a digit or a decimal point, so 'open' stays a word
        fixed = re.sub(r"(?<=[\d.,])[Oo]|[Oo](?=[\d.,])", "0", t)
        fixed = re.sub(r"(?<=[\d.,])[Il]|[Il](?=[\d.,])", "1", fixed)
        if fixed == t:
            break
        t = fixed
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", t)
    if not m:
        raise ValueError(f"no number in {text!r}")
    return Decimal(m.group().replace(",", ""))


def canonical_no(text: str, known: set[str]) -> str:
    """A document number read only by OCR (the Documents list), with the letter/digit swaps in its
    digit tail undone: 'INVOOOOOI' -> 'INV000001'. The tail length comes from numbers already read
    through UIA (Fakturama pads every kind to the same width by default); with none known, or when
    the shapes don't fit, the text is returned as read."""
    text = text.strip()
    widths = {len(m.group()) for n in known if (m := re.search(r"\d+$", n))}
    if len(widths) != 1:
        return text
    width = widths.pop()
    head, tail = text[:-width], text[-width:]
    if not head or not re.fullmatch(r"[0-9OIL|]+", tail.upper()):
        return text
    return head + fold_ocr(tail)


def _exists(node) -> bool:
    try:
        return bool(node.Exists(0, 0))
    except Exception:
        return False


_ZIP_CITY = re.compile(r"^(?:[A-Z]{2}-)?(\S+)\s+(.+)$")


def _ticked(row) -> bool:
    """A checkbox row of an SWT check-table: the tick box is the square at the row's left end; a
    ticked box is filled with the accent blue (Windows 11), an empty one is white with a grey rim."""
    import ctypes

    from PIL import ImageGrab

    left, top, _, bottom = L.rect(row)
    side = bottom - top
    ox, oy = ctypes.windll.user32.GetSystemMetrics(76), ctypes.windll.user32.GetSystemMetrics(77)
    box = ImageGrab.grab(all_screens=True).crop((left - ox, top - oy, left - ox + side, bottom - oy)).convert("RGB")
    blue = sum(1 for r, g, b in box.getdata() if b > 150 and r < 80)
    return blue > side  # a filled tick box is a few hundred such pixels; an empty one none


def parse_address_box(text: str):
    """The Order's address box → (company, first name, last name, Address), or None when empty.

    Fakturama writes: company / "First Last" / street / "DE-10117 Berlin" / country. The first-name
    split is at the first space (the source's own split is compared, so a two-word first name shows
    up as a mismatch and stops the run, never as a wrong selection)."""
    lines = [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip()]
    if len(lines) < 4:
        return None
    country = lines[-1]
    m = _ZIP_CITY.match(lines[-2])
    if not m:
        return None
    zip_, city = m.groups()
    street = lines[-3]
    head = lines[:-3]
    company = head[0] if len(head) >= 2 else ""
    person = head[-1] if head else ""
    first, _, last = person.partition(" ")
    return company, first, last, Address(name_line=company or person, street=street, zip=zip_, city=city,
                                         country=country)


class LiveDriver:
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self._editor: Editor | None = None  # the editor this run opened; Fakturama's own tabs are not trusted
        self._last_search: str | None = None
        self._order_title: str | None = None  # the Order editor's tab title ("New Order" until saved)
        self._invoice_title: str | None = None
        self._skus: list[str] = []  # SKUs of this order, to undo OCR O/0 and I/1 swaps when reading lines
        self._known_skus: set[str] = set()  # typed by the bot, or other rows of a multi-row selector list
        self._contact_open = False  # 2.10: the New Debtor editor is open while a payment method is made
        self.notes: list[str] = []  # informational messages Fakturama showed (kept for the run log)
        self._doc_refs: dict[str, str] = {}  # folded document No. → the Cust.Ref. it was listed under
        self._numbers: set[str] = set()  # document numbers read through UIA, to undo OCR swaps in the list
        self._selected_id: str | None = None

    @property
    def win(self):
        return L.main_window(timeout=self.timeout)

    # --- documents -----------------------------------------------------------------------------
    DOC_COLUMNS = ["Document", "Date", "Cust.Ref.", "State", "Total"]
    DOC_KINDS = {"Orders": "Order", "Invoices": "Invoice"}  # Data › Documents categories (tree, left)

    def documents(self, cust_ref: str) -> list[DocRow]:
        """4.5 / 5.5: Data › Documents, per category (Orders, Invoices), searched for the Cust.Ref.
        The kind comes from the category, not from the number's prefix (that is a user setting)."""
        view = self._open_view("nav.documents")
        tree = L.find_all(view, "TreeControl")
        out: list[DocRow] = []
        for category, kind in self.DOC_KINDS.items():
            items = [t for t in L.find_all(tree[0], "TreeItemControl", category)] if tree else []
            if not items:
                continue  # no document of that kind in the database yet
            L.rect_click(items[0])
            time.sleep(0.6)
            L.type_text(resolve(view, "view.search"), cust_ref)
            time.sleep(0.6)
            for r in read_stable(grid_pane(view), self.DOC_COLUMNS):
                c = r.cells
                if not c["Document"]:
                    continue
                if not matches_shown_code(cust_ref, c["Cust.Ref."]):
                    continue  # the search also matches other columns
                number = next((n for n in self._numbers if fold_ocr(n) == fold_ocr(c["Document"])),
                              canonical_no(c["Document"], self._numbers))
                try:
                    total = _num(c["Total"])
                except ValueError:
                    total = Decimal(-1)
                out.append(DocRow(kind, number, cust_ref, total, paid=c["State"].strip().lower() == "paid"))
                self._doc_refs[fold_ocr(number)] = cust_ref
        self._back_to_front_editor()
        return out

    def open_document(self, number: str) -> None:
        """Open a saved Order or Invoice from Data › Documents (a re-run, or after a crash)."""
        from order_bot.flow.engine import ManualReview

        view = self._open_view("nav.documents")
        tree = L.find_all(view, "TreeControl")
        if tree:
            L.rect_click(L.find_all(tree[0], "TreeItemControl")[0])  # the first category: all documents
            time.sleep(0.6)
        # the number came from the list's OCR (may read O for 0): search the Cust.Ref. it was found by
        L.type_text(resolve(view, "view.search"), self._doc_refs.get(fold_ocr(number), number))
        time.sleep(0.6)
        rows = [r for r in read_stable(grid_pane(view), self.DOC_COLUMNS)
                if fold_ocr(r.cells["Document"]) == fold_ocr(number)]
        if len(rows) != 1:
            raise ManualReview(f"document {number} is not shown once in Data › Documents", {"number": number})
        click_row(rows[0], double=True)
        win = self.win

        def opened():
            self._dismiss_information()
            hits = [t for t in L.find_all(win, "TabControl") if fold_ocr((t.Name or "").lstrip("*")) == fold_ocr(number)]
            return hits[0] if len(hits) == 1 else None

        folder = L.wait_until(opened, self.timeout, what=f"{number} editor")
        # the editor names its kind in a label beside the price mode ("Order" / "Invoice")
        kinds = [k for k in DOC_KIND_LABELS if L.find_all(folder, "TextControl", k)]
        if len(kinds) != 1:
            raise ManualReview(f"document {number}: can't tell if it is an Order or an Invoice", {"labels": kinds})
        kind = kinds[0]
        real = L.get_value(resolve(win, "editor.number")).strip()  # UIA: the exact No.
        self._numbers.add(real)
        if kind == "Order":
            self._order_title = real
        else:
            self._invoice_title = real
        self._editor = Editor(kind, real, L.get_value(resolve(win, "editor.cust_ref")), dirty=False)

    def _dismiss_information(self) -> None:
        """Fakturama's 'Information' box ('<customer> has already ordered n times ...') shows when a
        document of a known customer opens. It only informs: its text goes to the log, then OK."""
        for c in self.win.GetChildren():
            if c.ControlTypeName == "WindowControl" and c.Name == LOCATORS["dialog.information"].name:
                texts = [t.Name for t in L.find_all(c, "TextControl") if t.Name]
                self.notes.append(" / ".join(texts))
                L.invoke(resolve(c, "dialog.ok"))
                time.sleep(0.5)

    def editor(self) -> Editor | None:
        """The document editor this run has in front, with its dirty flag read now."""
        if self._editor is None:
            return None
        title = self._invoice_title if self._editor.kind == "Invoice" else self._order_title
        tabs = [t for t in L.find_all(self.win, "TabItemControl") if (t.Name or "").lstrip("*") == (title or "")]
        if len(tabs) != 1:
            return None  # closed (or Fakturama restarted): the run will reopen it from Data › Documents
        e = self._editor
        self._editor = Editor(e.kind, e.number, e.cust_ref, L.is_dirty(tabs[0]))
        return self._editor

    def _back_to_front_editor(self) -> None:
        if self._editor is not None and self._editor.kind == "Invoice":
            self._activate(self._invoice_title)
        else:
            self._back_to_order()

    def _activate(self, title: str | None) -> None:
        if not title:
            return
        win = self.win
        hits = [t for t in L.find_all(win, "TabItemControl") if (t.Name or "").lstrip("*") == title]
        if len(hits) != 1:
            raise L.NotFound(f"editor tab {title!r}: {len(hits)} open")
        L.tab_click(hits[0])
        L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, title)), self.timeout, what=f"{title} in front")

    def open_new_order(self) -> str:
        win = self.win
        L.invoke(resolve(win, "toolbar.new_order"))
        L.wait_until(lambda: L.by_name(win, "PaneControl", TITLES["order"]), self.timeout, what="New Order editor")
        number = L.wait_until(lambda: L.get_value(resolve(win, "editor.number")).strip() or None, self.timeout,
                              what="proposed No.")
        self._editor = Editor("Order", number, "", dirty=True)
        self._order_title = TITLES["order"]
        self._numbers.add(number)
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
        """1.5-1.7, by keyboard (SWT ignores ValuePattern writes); returns what the field shows."""
        win = self.win
        if field == "cust_ref":
            shown = L.type_text(resolve(win, "editor.cust_ref"), value)
            if self._editor:
                self._editor = Editor(self._editor.kind, self._editor.number, shown, True)
            return shown
        if field == "date":
            d = date.fromisoformat(value)
            shown = L.type_date(resolve(win, "editor.date"), d.day, d.month, d.year)
            try:
                return parse_display_date(shown).isoformat()
            except ValueError:
                return shown
        if field == "price_mode":
            return L.select_combo(resolve(win, "editor.price_mode"), value)
        raise ValueError(field)

    def save(self) -> None:
        """4.4 / 5.4: toolbar Save once, never retried; the tab then carries the document's No."""
        from order_bot.flow.engine import ManualReview

        e = self._editor
        if e is None:
            raise ManualReview("no document editor of this run to save")
        title = self._invoice_title if e.kind == "Invoice" else self._order_title
        self._activate(title)
        win = self.win
        L.invoke(resolve(win, "toolbar.save"))
        try:
            L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, e.number)), self.timeout,
                         what=f"{e.kind} {e.number} saved")
        except L.NotFound as err:
            raise ManualReview(f"{e.kind} still unsaved after Save", {"number": e.number}) from err
        if e.kind == "Invoice":
            self._invoice_title = e.number
        else:
            self._order_title = e.number
        self._editor = Editor(e.kind, e.number, e.cust_ref, dirty=False)

    def create_follow_up_invoice(self) -> str:
        """4.6-4.7: the saved Order's 'Invoice' follow-up button (keeps the Order link), not the toolbar."""
        win = self.win
        self._back_to_order()
        L.invoke(resolve(win, "editor.follow_up_invoice"))
        L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, TITLES["invoice"])), self.timeout, what="New Invoice editor")
        number = L.wait_until(lambda: L.get_value(resolve(win, "editor.number")).strip() or None, self.timeout,
                              what="proposed Invoice No.")
        self._invoice_title = TITLES["invoice"]
        self._numbers.add(number)
        self._editor = Editor("Invoice", number, L.get_value(resolve(win, "editor.cust_ref")), dirty=True)
        return number

    # --- debtor --------------------------------------------------------------------------------
    CONTACT_COLUMNS = ["No.", "First Name", "Name", "Company", "ZIP", "City"]

    def selected_contact(self) -> ContactRow | None:
        """2.4 / 2.13: the Order's Addresses box, read on the Invoice addr. and Delivery addr. tabs."""
        win = self.win
        shown = {}
        if not L.find_all(win, "TabItemControl", LOCATORS["editor.delivery_addr_tab"].name):
            # no contact chosen yet: one empty box, no Invoice/Delivery tabs
            return None if parse_address_box(L.get_value(resolve(win, "editor.address_box"))) is None else                 self._one_box_contact(parse_address_box(L.get_value(resolve(win, "editor.address_box"))))
        for key in ("editor.delivery_addr_tab", "editor.invoice_addr_tab"):  # end on the Invoice tab
            L.tab_click(resolve(win, key))
            time.sleep(0.4)
            shown[key] = parse_address_box(L.get_value(resolve(win, "editor.address_box")))
        inv, dlv = shown["editor.invoice_addr_tab"], shown["editor.delivery_addr_tab"]
        if inv is None:
            return None
        company, first, last, billing = inv
        delivery = dlv[3] if dlv else None
        return ContactRow(self._selected_id or "", company, first, last, billing,
                          None if delivery is None or delivery == billing else delivery)

    def _one_box_contact(self, parsed) -> ContactRow:
        company, first, last, billing = parsed
        return ContactRow(self._selected_id or "", company, first, last, billing, None)

    def _open_selector(self, picker: str, dialog: str):
        win = self.win
        L.rect_click(resolve(win, picker))
        return resolve(win, dialog)

    def _search(self, dlg, text: str, columns: list[str]) -> list[Row]:
        """2.2 / 3.3: type the search, then wait for the list to stabilise. On any failure the
        dialog is cancelled, so the Order is left as it was."""
        try:
            L.type_text(resolve(dlg, "dialog.search"), text)
            time.sleep(0.5)
            return read_stable(resolve(dlg, "dialog.results"), columns)
        except Exception:
            try:
                self._close(dlg, "dialog.cancel")
            except Exception:
                pass
            raise

    def _search_rows(self, dlg, columns: list[str]) -> list[Row]:
        try:
            return read_stable(resolve(dlg, "dialog.results"), columns)
        except Exception:
            self._close(dlg, "dialog.cancel")
            raise

    def _close(self, dlg, button: str) -> None:
        L.invoke(resolve(dlg, button))
        L.wait_until(lambda: not _exists(dlg) or None, self.timeout, what="selector closed")

    def _contact_rows(self, company: str) -> tuple[object, list[tuple[ContactRow, Row]]]:
        dlg = self._open_selector("editor.addresses_picker", "dialog.select_address")
        out = []
        for row in self._search(dlg, company, self.CONTACT_COLUMNS):
            c = row.cells
            if not any(c.values()):
                continue
            # A cut-off Company ("Northstar Office ...") is reported as the searched name when it is a
            # prefix of it; two such rows then both match exactly and the step stops for review, and
            # the full name is confirmed from the Order's address box after selection (2.13).
            shown = c["Company"]
            name = company if matches_shown(company, shown) else shown
            out.append((ContactRow(fix_code(c["No."]), name, c["First Name"], c["Name"],
                                   Address(name_line=name, street="", zip=c["ZIP"], city=c["City"], country="")),
                        row))
        return dlg, out

    def find_contacts(self, company: str) -> list[ContactRow]:
        """2.1-2.3: open Select the address from the Order, search the company, read the rows, Cancel."""
        self._last_search = company
        dlg, rows = self._contact_rows(company)
        self._close(dlg, "dialog.cancel")
        return [c for c, _ in rows]

    def start_contact(self, debtor: Debtor) -> None:
        """2.5-2.9: New Contact in the left New panel; Company, names; Main address = billing with the
        Invoice role (and Delivery if the same), else a second address with the Delivery role (D-004);
        Miscellaneous. The editor stays open, unsaved, for the Payment step (2.10)."""
        win = self.win
        L.rect_click(resolve(win, "nav.new_contact"))
        tab = L.wait_until(lambda: L.editor_tab(win, TITLES["contact"]), self.timeout, what="New Debtor editor")
        self._contact_open = True
        self._contact_id = L.get_value(resolve(tab, "contact.customer_id"))  # 2.6: keep the proposed ID
        self._type(resolve(tab, "contact.company"), debtor.company, "Company")
        self._type(resolve(tab, "contact.first_name"), debtor.first_name, "First Name")
        self._type(resolve(tab, "contact.last_name"), debtor.last_name, "Last Name")
        same = debtor.same_addresses
        self._fill_address(tab, debtor.billing, email=debtor.email, phone=debtor.phone, extra_name=None,
                           roles=("Invoice addr.", "Delivery addr.") if same else ("Invoice addr.",))
        if not same:  # D-004
            L.invoke(resolve(tab, "contact.add_address"))
            L.wait_until(lambda: resolve(tab, "contact.second_address_tab"), what="2nd address tab")
            self._fill_address(tab, debtor.delivery, email=None, phone=None, extra_name=debtor.delivery.name_line,
                               roles=("Delivery addr.",))
        L.tab_click(resolve(tab, "contact.misc_tab"))
        misc = L.wait_until(lambda: resolve(tab, "contact.alias"), what="Miscellaneous tab")
        if debtor.alias:
            self._type(misc, debtor.alias, "Alias name")
        self._type(resolve(tab, "contact.discount"), "0%", "Discount", kind="percent")
        self._combo(resolve(tab, "contact.net_gross"), "Net", "Net or Gross")
        self._debtor = debtor

    def _contact_tab(self):
        return L.editor_tab(self.win, TITLES["contact"])

    def contact_payment_methods(self) -> list[str]:
        """2.10: what the open Debtor's Payment list offers."""
        return L.combo_items(resolve(self._contact_tab(), "contact.payment"))

    def discard_contact(self) -> None:
        """D-026: close the New Debtor without saving. Ctrl+W asks in 'Save Parts' with the editor's
        row ticked; untick it (its checkbox sits at the row's left end, inside the row's UIA rectangle;
        UIA doesn't report the tick, so it is read from the pixels there), then OK."""
        from order_bot.flow.engine import ManualReview

        win = self.win
        L.tab_click(next(t for t in L.find_all(win, "TabItemControl") if (t.Name or "").lstrip("*") == TITLES["contact"]))
        time.sleep(0.5)
        L._auto().SendKeys("{Ctrl}w", waitTime=1.0)
        dlg = L.wait_until(lambda: _maybe(lambda: resolve(win, "dialog.save_parts")), self.timeout, what="Save Parts")
        row = L.by_name(dlg, "ListItemControl", TITLES["contact"])
        for _ in range(2):
            if not _ticked(row):
                break
            left, top, _, bottom = L.rect(row)
            L._auto().Click(left + (bottom - top) // 2, (top + bottom) // 2, waitTime=0.5)
        if _ticked(row):
            L.invoke(resolve(dlg, "dialog.cancel"))
            raise ManualReview("couldn't untick New Debtor in Save Parts; nothing was saved", {})
        L.invoke(resolve(dlg, "dialog.ok"))
        L.wait_until(lambda: not [t for t in L.find_all(win, "TabItemControl")
                                  if (t.Name or "").lstrip("*") == TITLES["contact"]] or None,
                     self.timeout, what="New Debtor closed")
        self._contact_open = False
        self._back_to_order()

    def finish_contact(self, payment_method: str) -> ContactRow:
        """2.10.6-2.11: select the Payment Method, Save the Debtor once, close it, back to the Order."""
        tab = self._contact_tab()
        self._combo(resolve(tab, "contact.payment"), payment_method, "Payment")
        self._save(tab, TITLES["contact"])
        self._close_clean(tab)  # the folder's Name is now the saved Debtor's title
        self._contact_open = False
        self._back_to_order()
        d = self._debtor
        return ContactRow(self._contact_id, d.company, d.first_name, d.last_name, d.billing,
                          None if d.same_addresses else d.delivery)

    # --- editor helpers ------------------------------------------------------------------------
    def _type(self, node, text: str, field: str, kind: str = "text") -> str:
        from order_bot.fakturama.safety import same_value
        from order_bot.flow.engine import ManualReview

        shown = L.type_text(node, text)
        if not same_value(kind, text, shown):
            raise ManualReview(f"read-back mismatch in {field}", {"field": field, "expected": text, "actual": shown})
        return shown

    def _combo(self, node, item: str, field: str) -> str:
        from order_bot.flow.engine import ManualReview

        try:
            shown = L.select_combo(node, item)
        except L.NotFound as e:
            raise ManualReview(f"{field}: {item!r} is not in the list", {"field": field, "wanted": item}) from e
        if shown != item.strip():
            raise ManualReview(f"read-back mismatch in {field}", {"field": field, "expected": item, "actual": shown})
        return shown

    def _fill_address(self, tab, a, email, phone, extra_name, roles) -> None:
        if extra_name:
            self._type(resolve(tab, "address.additional_name"), extra_name, "additional name")
        self._type(resolve(tab, "address.street"), a.street, "Street")
        self._type(resolve(tab, "address.zip"), a.zip, "ZIP")
        self._type(resolve(tab, "address.city"), a.city, "City")
        self._combo(resolve(tab, "address.country"), a.country, "Country")
        if email:
            self._type(resolve(tab, "address.email"), email, "E-Mail")
        if phone:
            self._type(resolve(tab, "address.phone"), phone, "Telephone")
        self._set_roles(tab, roles)

    def _set_roles(self, tab, roles: tuple[str, ...]) -> None:
        """address type: the small button after the field opens two checkboxes (Invoice / Delivery)."""
        from order_bot.flow.engine import ManualReview

        field = resolve(tab, "address.type")
        button = resolve(tab, "address.type_button")
        L.rect_click(button)
        win = self.win
        for key in ("address.role_invoice", "address.role_delivery"):
            role = LOCATORS[key].name
            box = L.wait_until(lambda k=key: resolve(win, k), 5, what=f"{role} checkbox")
            if (box.GetTogglePattern().ToggleState == 1) != (role in roles):
                L.rect_click(box)
        L._auto().SendKeys("{Esc}", waitTime=0.2)
        shown = L.get_value(field)
        if any(r not in shown for r in roles):
            raise ManualReview("address roles not set", {"expected": roles, "actual": shown})

    def _expect(self, node, value: str, field: str, kind: str | None = None) -> None:
        """A field the brief says to leave as proposed: check it, never type it."""
        from order_bot.fakturama.safety import same_value
        from order_bot.flow.engine import ManualReview

        shown = L.get_value(node).strip()
        kind = kind or ("percent" if shown.endswith("%") else "text")
        if not (shown == value or same_value(kind, value, shown)):
            raise ManualReview(f"{field} shows {shown!r}, expected {value!r}", {"field": field, "actual": shown})

    def _close_clean(self, tab) -> None:
        """Close an editor this run only looked at (never one with changes: that would ask to save)."""
        from order_bot.flow.engine import ManualReview

        if L.is_dirty(tab):
            raise ManualReview(f"{tab.Name}: unexpected unsaved changes", {"tab": tab.Name})
        title, win = tab.Name, self.win
        L._auto().SendKeys("{Ctrl}w", waitTime=0.5)
        # the tab folder stays (another editor moves to the front): wait for the tab item to go
        L.wait_until(lambda: not L.find_all(win, "TabItemControl", title) or None, self.timeout,
                     what=f"{title} closed")

    def _back_to_order(self) -> None:
        """Return to the editor the detour started from: the still-open New Debtor while its payment
        method is made (2.10.2, 2.10.6), otherwise the run's still-open Order (1.8, 2.12, 3.12)."""
        win = self.win
        if self._contact_open:
            hits = [t for t in L.find_all(win, "TabItemControl") if (t.Name or "").lstrip("*") == TITLES["contact"]]
            if len(hits) != 1:
                raise L.NotFound(f"Debtor tab: {len(hits)} open")
            L.tab_click(hits[0])
            L.wait_until(lambda: _maybe(self._contact_tab), self.timeout, what="Debtor editor in front")
            return
        if self._editor is None:
            return
        title = self._order_title or TITLES["order"]
        hits = [t for t in L.find_all(win, "TabItemControl") if (t.Name or "").lstrip("*") == title]
        if len(hits) != 1:
            raise L.NotFound(f"Order tab {title!r}: {len(hits)} open")
        L.tab_click(hits[0])
        L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, title)), self.timeout, what="Order editor in front")

    def _save(self, tab, title: str) -> None:
        """Toolbar Save once (never retried), then the editor must be clean."""
        from order_bot.flow.engine import ManualReview

        L.invoke(resolve(self.win, "toolbar.save"))
        try:
            L.wait_until(lambda: (not L.is_dirty(tab)) or None, self.timeout, what=f"{title} saved")
        except L.NotFound as e:
            raise ManualReview(f"{title}: still unsaved after Save", {"tab": tab.Name}) from e

    def select_contact(self, contact_id: str) -> None:
        """2.3 / 2.12: reopen Select the address, search again, click the row with this No., OK."""
        from order_bot.flow.engine import ManualReview

        dlg, rows = self._contact_rows(self._last_search or contact_id)
        hits = [r for c, r in rows if c.contact_id == contact_id]
        if len(hits) != 1:
            self._close(dlg, "dialog.cancel")
            raise ManualReview(f"Debtor {contact_id} is not shown once in Select the address",
                               {"contact_id": contact_id, "rows": [c.contact_id for c, _ in rows]})
        click_row(hits[0])
        self._close(dlg, "dialog.ok")
        time.sleep(0.5)
        self._dismiss_information()  # a returning customer: 'has already ordered n times'
        self._selected_id = contact_id

    # --- master data ---------------------------------------------------------------------------
    def _restore_layout(self) -> None:
        """Undo _maximize_editor before a list view opens: a view opened over a maximized editor
        is drawn narrow and its cells come out cut ('pooo...')."""
        for folder in L.find_all(self.win, "TabControl"):
            restore = L.find_all(folder, "ButtonControl", LOCATORS["folder.restore"].name)
            if len(restore) == 1:
                L.invoke(restore[0])
                time.sleep(1.0)

    def _open_view(self, key: str):
        """Data › <entry> in the left panel (a `nav.*` locator); returns the list view's pane, which
        carries the entry's name."""
        self._restore_layout()
        win = self.win
        nav = LOCATORS[key].name
        L.rect_click(resolve(win, key))
        return L.wait_until(lambda: _maybe(lambda: L.by_name(win, "PaneControl", nav)), self.timeout, what=f"{nav} view")

    def _view_rows(self, nav: str, search: str, columns: list[str]) -> list[Row]:
        view = self._open_view(nav)
        L.type_text(resolve(view, "view.search"), search)
        time.sleep(0.5)
        return read_stable(grid_pane(view), columns)

    def _new_editor(self, button: str, title: str):
        """Click a 'Create a new ...' button (a `view.new_*` locator), wait for the new editor; returns
        its tab folder."""
        win = self.win
        L.invoke(resolve(win, button))
        return L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, title)), self.timeout, what=f"{title} editor")

    def payment_methods(self, name: str) -> list[str]:
        """2.10.1: Data › terms of payment, searched for the method; the names shown."""
        rows = self._view_rows("nav.payment_terms", name, ["Name", "Description"])
        self._back_to_order()
        return [r.cells["Name"] for r in rows]

    def create_payment_method(self, name: str, code: str) -> None:
        """2.10.2-2.10.6: green + of the list, Name = Description = method, Account blank, payment code,
        discounts and days 0, texts blank, not standard; Save once."""
        self._open_view("nav.payment_terms")
        tab = self._new_editor("view.new_payment_method", TITLES["payment"])
        self._type(resolve(tab, "payment.name"), name, "Name")
        self._type(resolve(tab, "payment.description"), name, "Description")
        self._combo(resolve(tab, "payment.code"), code, "payment code")
        for key in ("payment.cash_discount", "payment.discount_days", "payment.net_days"):
            self._expect(resolve(tab, key), "0", LOCATORS[key].name)
        self._save(tab, name)
        self._close_clean(L.editor_tab(self.win, name))
        self._back_to_order()

    def vats(self) -> list[VatRow]:
        rows = self._view_rows("nav.vats", "VAT", ["Name", "Value"])
        self._back_to_order()
        out = []
        for r in rows:
            m = re.search(r"\d+(?:[.,]\d+)?", fix_percent(r.cells["Value"]))
            out.append(VatRow(fix_percent(r.cells["Name"]), Decimal(m.group().replace(",", ".")) if m else Decimal(-1)))
        return out

    def vat_code(self, name: str) -> str:
        """3.5: the E-Invoice code is only in the VAT's editor: open the row, read, close unchanged."""
        from order_bot.flow.engine import ManualReview

        rows = [r for r in self._view_rows("nav.vats", name, ["Name", "Value"]) if fix_percent(r.cells["Name"]) == name]
        if len(rows) != 1:
            raise ManualReview(f"{name}: {len(rows)} rows in Data › VATs", {"name": name})
        click_row(rows[0], double=True)
        win = self.win
        tab = L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, name)), self.timeout, what=f"{name} editor")
        code = L.get_value(resolve(tab, "vat.code")).split(" ")[0]
        self._close_clean(tab)
        self._back_to_order()
        return code

    def create_vat(self, rate: Decimal) -> None:
        """3.6: green + of Data › VATs; Name = Description = "VAT n%", code S kept, Value n%; Save once."""
        from order_bot.flow.ensure import vat_name

        name = vat_name(rate)
        self._open_view("nav.vats")
        tab = self._new_editor("view.new_vat", TITLES["vat"])
        self._type(resolve(tab, "vat.name"), name, "Name")
        self._type(resolve(tab, "vat.description"), name, "Description")
        self._type(resolve(tab, "vat.value"), f"{rate.normalize():f}%", "Value", kind="percent")
        self._expect(resolve(tab, "vat.code"), "S (Standard rate)", "VAT code")
        self._save(tab, name)
        self._close_clean(L.editor_tab(self.win, name))
        self._back_to_order()

    PRODUCT_COLUMNS = ["Item No.", "Name", "Price", "VAT"]

    def create_product(self, item: LineItem) -> None:
        """3.7-3.11: New product; Item Number = SKU, Name = Description = item description, Price
        (gross) = unit net × (1 + VAT), cost price 0.00, the exact VAT, Stock 0.00; Save once."""
        from order_bot.flow.ensure import vat_name

        win = self.win
        self._known_skus.add(item.sku)
        # 3.7 "Click New product": the main toolbar's Product button. The left New panel's entry fails
        # in 2.2.1 (callEditor error) when the Order editor or Data › VATs was last active, which is
        # exactly the state after 3.4-3.6 (live, 2026-12-08; D-018)
        L.invoke(resolve(win, "toolbar.new_product"))
        tab = L.wait_until(lambda: _maybe(lambda: L.editor_tab(win, TITLES["product"])), self.timeout,
                           what="New product editor")
        self._type(resolve(tab, "product.item_number"), item.sku, "Item Number")
        self._type(resolve(tab, "product.name"), item.description, "Name")
        self._type(resolve(tab, "product.description"), item.description, "Description")
        self._type(resolve(tab, "product.price_gross"), f"{item.product_gross_price:.2f}",
                   "Price (gross)", kind="money")
        self._expect(resolve(tab, "product.cost_price"), "0.00", "cost price (net)", kind="money")
        self._combo(resolve(tab, "product.vat"), vat_name(item.vat_pct), "VAT")
        self._expect(resolve(tab, "product.stock"), "0.00", "Stock", kind="money")
        self._save(tab, item.sku)
        self._close_clean(tab)
        self._back_to_order()

    # --- lines ---------------------------------------------------------------------------------
    LINE_COLUMNS = ["Qty.", "Item No.", "VAT", "U.Price", "Discount", "Price"]

    def _maximize_editor(self) -> None:
        """The Items grid shows about 1.5 lines while the views share the window; with the editor
        area maximized it shows a dozen (live, 2026-12-08). The folder's own Maximize button."""
        win = self.win
        title = self._invoice_title if self._editor and self._editor.kind == "Invoice" else self._order_title
        folder = _maybe(lambda: L.editor_tab(win, title or ""))
        if folder is None:
            return
        buttons = L.find_all(folder, "ButtonControl", LOCATORS["folder.maximize"].name)
        if len(buttons) == 1:
            L.invoke(buttons[0])
            time.sleep(1.0)

    def _line_rows(self, sku_hint: str | None = None) -> list[Row]:
        """Every item line: maximised, about 12 show at once; longer orders are read page by page
        through the grid's scrollbar (grid.read_all)."""
        self._maximize_editor()
        return self._clean_lines(read_all(resolve(self.win, "editor.items_grid"), self.LINE_COLUMNS), sku_hint)

    def _clean_lines(self, rows: list[Row], sku_hint: str | None) -> list[Row]:
        out = []
        for r in rows:
            if not r.cells["Item No."]:
                continue
            if sku_hint and fold_ocr(r.cells["Item No."]) == fold_ocr(sku_hint):
                r.cells["Item No."] = sku_hint  # undo O/0, I/1 swaps for the SKU being looked for
            out.append(r)
        return out

    def lines(self) -> list[LineRow]:
        """3.13-3.16: the Items grid, OCR'd cell by cell (Qty., VAT, U.Price, Discount, Price)."""
        from order_bot.flow.engine import ManualReview

        out = []
        for r in self._line_rows():
            c = r.cells
            # undo OCR swaps only when exactly one SKU of this order fits; two (ABC-10, ABC-1O) → as read
            fits = [s for s in self._skus if fold_ocr(s) == fold_ocr(c["Item No."])]
            sku = fits[0] if len(fits) == 1 else clean_code(c["Item No."])
            try:
                vat = re.search(r"\((\d+(?:\.\d+)?)", fix_percent(c["VAT"]))
                out.append(LineRow(sku, _num(c["Qty."]), _num(c["U.Price"]), abs(_num(fix_percent(c["Discount"]))),
                                   _num(c["Price"]), Decimal(vat.group(1)).normalize() if vat else None))
            except (ValueError, ArithmeticError) as e:
                raise ManualReview("an item line could not be read", {"cells": c}) from e
        return out

    def set_line(self, sku: str, quantity: Decimal, unit_net: Decimal, discount_pct: Decimal) -> None:
        """3.13-3.15: click the cell, type, Enter (Fakturama then opens the next row's cell: Esc)."""
        from order_bot.flow.engine import ManualReview

        auto = L._auto()
        rows = [r for r in self._line_rows(sku) if r.cells["Item No."] == sku]
        if len(rows) != 1:
            raise ManualReview(f"{len(rows)} item lines with SKU {sku}", {"sku": sku})
        pane = resolve(self.win, "editor.items_grid")
        for col, value in (("Qty.", quantity), ("U.Price", unit_net), ("Discount", discount_pct)):
            try:  # the line may be on another page of a long order: bring it into view first
                row = scroll_to(pane, self.LINE_COLUMNS, lambda r: fold_ocr(r.cells["Item No."]) == fold_ocr(sku))
            except LookupError as e:
                raise ManualReview(f"the item line {sku} can't be brought into view", {"sku": sku}) from e
            x0, y0, x1, y1 = row.cell_boxes[col]
            auto.Click((x0 + x1) // 2, (y0 + y1) // 2, waitTime=0.4)
            auto.SendKeys(f"{value.normalize():f}" + "{Enter}", interval=0.02, waitTime=0.5)
            auto.SendKeys("{Esc}", waitTime=0.4)

    def select_product(self, sku: str) -> str | None:
        """3.2-3.3 / 3.12: Select a product from the Order, the whole SKU pasted at once.
        2.2.1 takes a lone result by itself (closes the dialog and adds the line), so what got added
        is read from the Items grid afterwards and returned; the step checks it is this SKU (D-017).
        Several rows: the one exact row is clicked, OK. No exact row: Cancel, None."""
        from order_bot.flow.engine import ManualReview

        if sku not in self._skus:
            self._skus.append(sku)
        before = [ln.sku for ln in self.lines()]
        dlg = self._open_selector("editor.items_picker", "dialog.select_product")
        L.paste_text(resolve(dlg, "dialog.search"), sku)
        time.sleep(1.0)
        if _exists(dlg):
            rows = self._search_rows(dlg, self.PRODUCT_COLUMNS)
            hits = [r for r in rows if fold_ocr(r.cells["Item No."]) == fold_ocr(sku)]
            if not hits:
                self._close(dlg, "dialog.cancel")  # 3.3: no exact SKU → Cancel, creation branch
                return None
            if len(hits) > 1:
                self._close(dlg, "dialog.cancel")
                raise ManualReview(f"{len(hits)} products with SKU {sku} in Select a product", {"sku": sku})
            self._known_skus |= {r.cells["Item No."].strip() for r in rows if r is not hits[0] and r.cells["Item No."].strip()}
            click_row(hits[0])
            self._close(dlg, "dialog.ok")
        L._auto().SendKeys("{Esc}", waitTime=0.4)  # Fakturama opens the new line's Qty. for editing
        after = [ln.sku for ln in self.lines()]
        added = list(after)
        for old in before:
            if old in added:
                added.remove(old)
        if len(added) != 1:
            raise ManualReview("Select a product did not add exactly one line",
                               {"sku": sku, "lines_before": before, "lines_after": after})
        return added[0]

    def known_skus(self) -> set[str]:
        return set(self._known_skus)

    def totals(self) -> dict[str, str]:
        win = self.win
        return {"VAT": L.get_value(resolve(win, "editor.vat_total")), "Total": L.get_value(resolve(win, "editor.total"))}

    # --- the linked Invoice ---------------------------------------------------------------------
    def invoice_header(self) -> InvoiceHeader:
        """5.1: the header fields the Invoice copies from the Order, read through UIA: Cust.Ref.,
        Order Date (the Invoice's Date is its own), the price mode and the VAT combo."""
        win = self.win
        self._activate(self._invoice_title)
        try:
            ordered: date | None = parse_display_date(L.get_value(resolve(win, "invoice.order_date")))
        except ValueError:
            ordered = None
        return InvoiceHeader(cust_ref=L.get_value(resolve(win, "editor.cust_ref")).strip(), order_date=ordered,
                             price_mode=L.get_value(resolve(win, "editor.price_mode")).strip(),
                             vat=L.get_value(resolve(win, "editor.vat_mode")).strip())

    def payment(self) -> PaymentState:
        """5.2-5.3 / 5.6: the Invoice's payment method, paid box, 'at' date and Value."""
        win = self.win
        self._activate(self._invoice_title)
        paid = resolve(win, "invoice.paid").GetTogglePattern().ToggleState == 1
        method = L.get_value(resolve(win, "invoice.payment_method")).strip() or None
        if not paid:
            return PaymentState(method, False, None, None)
        try:
            on: date | None = parse_display_date(L.get_value(resolve(win, "invoice.paid_on")))
        except ValueError:
            on = None
        try:
            value: Decimal | None = _num(L.get_value(resolve(win, "invoice.value")))
        except ValueError:
            value = None
        return PaymentState(method, True, on, value)

    def set_payment(self, method: str, paid: bool, paid_on: date | None, value: Decimal | None) -> None:
        """5.2-5.3: method from the list (missing → review); PAID: tick paid, date, Value = Total."""
        win = self.win
        self._activate(self._invoice_title)
        combo = resolve(win, "invoice.payment_method")
        if L.get_value(combo).strip() != method:
            self._combo(combo, method, "payment method")
        box = resolve(win, "invoice.paid")
        if (box.GetTogglePattern().ToggleState == 1) != paid:
            L.rect_click(box)
            L.wait_until(lambda: (box.GetTogglePattern().ToggleState == 1) == paid or None, 5, what="paid box")
        if not paid:
            return
        if paid_on is not None:
            L.type_date(resolve(win, "invoice.paid_on"), paid_on.day, paid_on.month, paid_on.year)
        if value is not None:
            field = resolve(win, "invoice.value")
            if not same_value("money", f"{value:.2f}", L.get_value(field)):
                self._type(field, f"{value:.2f}", "Value", kind="money")
