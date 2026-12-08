"""Every UI target the bot touches, in one declarative map keyed by a semantic name (D-013).

When Fakturama's UI changes, this file is the one place to fix, and `python -m order_bot doctor`
says which entries no longer resolve. Strategies are the locator tiers of design §3:

  name               UIA Name + control type (tier 1)
  label              the Text label, then the next control of that type (tier 2)
  image_after_label  the n-th unnamed image next to a label, clicked at its rectangle's centre (tier 3)
  grid               the opaque NatTable pane (the largest pane with no input controls, under the
                     label when one is given); its rectangle is handed to OCR (tier 4, grid.py)
  window             a dialog by its title (root is ignored)
  after              the first control of that type after the control named `name` (any type)
  toolbar            by name, but only outside the editors and views (the main toolbar)

`screen` says where the target exists, so doctor only checks what the current screen can show:
  main          the main window, always
  order_editor  a document editor (New Order / Order / Invoice) is the active tab
  select_dialog the "Select ..." contact or product dialog is open

Values come from the UIA probe of Fakturama 2.2.1 (docs/probe/dump_*.txt).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from order_bot.fakturama import locator as L

Strategy = Literal["name", "label", "image_after_label", "grid", "window", "after", "toolbar"]
Screen = Literal["main", "order_editor", "invoice_editor", "select_dialog"]


@dataclass(frozen=True)
class Loc:
    strategy: Strategy
    control: str              # UIA control type; for image_after_label/grid it's informational
    name: str                 # the element's Name, or the label's text
    index: int = 0            # image_after_label: which image next to the label
    screen: Screen = "main"
    note: str = ""


LOCATORS: dict[str, Loc] = {
    # main window toolbar
    "toolbar.new_order": Loc("name", "ButtonControl", "Create: New Order"),
    "toolbar.new_invoice": Loc("name", "ButtonControl", "Create: New Invoice", note="not used: the brief wants a follow-up Invoice"),
    "toolbar.save": Loc("name", "ButtonControl", "Save the current contents"),
    "toolbar.new_contact": Loc("name", "SplitButtonControl", "Create a new contact"),
    "toolbar.new_product": Loc("toolbar", "ButtonControl", "Create a new product",
                               note="Data › Products has a second button with this name; the left panel's "
                                    "New product fails in 2.2.1 while that view is open (callEditor error)"),
    # document editor: header
    "editor.number": Loc("label", "EditControl", "No.", screen="order_editor"),
    "editor.date": Loc("label", "EditControl", "Date", screen="order_editor"),
    "editor.price_mode": Loc("label", "ComboBoxControl", "Date", screen="order_editor",
                             note="the Net/Gross combo is the first combo after the Date label"),
    "editor.cust_ref": Loc("name", "EditControl", "Cust.Ref.", screen="order_editor"),
    "editor.addresses_picker": Loc("image_after_label", "ImageControl", "Addresses", 0, "order_editor",
                                   "1st of 2 icons: select a contact"),
    "editor.items_picker": Loc("image_after_label", "ImageControl", "Items", 0, "order_editor",
                               "1st of 4 icons: select a product"),
    "editor.address_box": Loc("label", "EditControl", "Addresses", screen="order_editor",
                              note="read-only text of the address on the active tab below"),
    "editor.invoice_addr_tab": Loc("name", "TabItemControl", "Invoice addr.", screen="order_editor"),
    "editor.delivery_addr_tab": Loc("name", "TabItemControl", "Delivery addr.", screen="order_editor"),
    "editor.items_grid": Loc("grid", "PaneControl", "Items", screen="order_editor", note="NatTable: OCR only"),
    "editor.follow_up_invoice": Loc("name", "ButtonControl", "Invoice", screen="order_editor",
                                    note="follow-up document, next to the VAT combo"),
    # document editor: totals
    "editor.total_gross": Loc("name", "EditControl", "Total Gross", screen="order_editor"),
    "editor.vat_total": Loc("name", "EditControl", "VAT", screen="order_editor"),
    "editor.total": Loc("name", "EditControl", "Total", screen="order_editor"),
    # invoice editor: payment (5.2-5.3)
    "invoice.paid": Loc("name", "CheckBoxControl", "paid", screen="invoice_editor"),
    "invoice.payment_method": Loc("after", "ComboBoxControl", "paid", screen="invoice_editor",
                                  note="unnamed combo right of the paid box"),
    "invoice.paid_on": Loc("label", "EditControl", "at", screen="invoice_editor",
                           note="shown once paid is ticked; a CDateTime field (locator.type_date)"),
    "invoice.value": Loc("name", "EditControl", "Value", screen="invoice_editor", note="shown once paid is ticked"),
    # selector dialogs (Select the address / Select a product)
    "dialog.select_address": Loc("window", "WindowControl", "Select the address", screen="select_dialog"),
    "dialog.select_product": Loc("window", "WindowControl", "Select a product", screen="select_dialog"),
    "dialog.search": Loc("label", "EditControl", "Search:", screen="select_dialog"),
    "dialog.results": Loc("grid", "PaneControl", "", screen="select_dialog",
                          note="NatTable: the largest pane with no input controls; OCR only (grid.py)"),
    "dialog.ok": Loc("name", "ButtonControl", "OK", screen="select_dialog"),
    "dialog.cancel": Loc("name", "ButtonControl", "Cancel", screen="select_dialog"),
}


def resolve(root, key: str):
    """The UIA element for a semantic name (for `grid`, the pane; its rect goes to OCR)."""
    loc = LOCATORS[key]
    match loc.strategy:
        case "name":
            return L.by_name(root, loc.control, loc.name)
        case "label":
            return L.by_label(root, loc.name, loc.control)
        case "image_after_label":
            return L.nth_image_after_label(root, loc.name, loc.index)
        case "grid":
            from order_bot.fakturama.grid import grid_pane

            return grid_pane(L.by_label(root, loc.name, "PaneControl") if loc.name else root)
        case "window":
            return L.find_window(loc.name, timeout=10)
        case "toolbar":
            return L.by_name_outside(root, loc.control, loc.name, "TabControl")
        case "after":
            return L.next_after(root, loc.name, loc.control)
    raise ValueError(f"unknown strategy {loc.strategy!r}")


def for_screen(screens: set[str]) -> dict[str, Loc]:
    return {k: v for k, v in LOCATORS.items() if v.screen in screens}
