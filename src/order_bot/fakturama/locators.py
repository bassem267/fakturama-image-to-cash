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
  nth_after_label    the n-th control of that type after a label ("ZIP - City": ZIP, then City)

`screen` says where the target exists, so doctor only checks what the current screen can show:
  main          the main window, always
  order_editor  a document editor (New Order / Order / Invoice) is the active tab
  order_only    the active document is an Order: only an Order offers a follow-up Invoice
  invoice_editor  the active document is an Invoice: its Order Date and its payment row
  invoice_paid  the Invoice's payment date and Value, shown only while paid is ticked
  select_dialog the "Select ..." contact or product dialog is open
  prompt        a dialog Fakturama raises by itself (Save Parts, Information); never there at rest
  editor_folder a button of one tab folder (Maximize, Restore): every folder has its own, so the driver
                looks inside the active editor's folder, and Restore exists only while it is maximised
  view          a Data list view (Documents, terms of payment, VATs, Products) is open
  contact_editor / payment_editor / vat_editor / product_editor   that master-data editor is open
doctor checks main and select_dialog, and for the document in front order_editor plus order_only or
invoice_editor (`doctor.screens_shown`); the master-data editor and view entries were checked in the
live runs (an editor opened only to check locators would leave a dirty tab).

Values come from the UIA probe of Fakturama 2.2.1 (docs/probe/dump_*.txt).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from order_bot.fakturama import locator as L

Strategy = Literal["name", "label", "image_after_label", "grid", "window", "after", "toolbar", "nth_after_label"]
Screen = Literal["main", "order_editor", "order_only", "editor_folder", "invoice_editor", "invoice_paid",
                 "select_dialog", "prompt", "view", "contact_editor", "payment_editor", "vat_editor", "product_editor"]


@dataclass(frozen=True)
class Loc:
    strategy: Strategy
    control: str              # UIA control type; for image_after_label/grid it's informational
    name: str                 # the element's Name, or the label's text
    index: int = 0            # image_after_label / nth_after_label: which one after the label
    screen: Screen = "main"
    note: str = ""


LOCATORS: dict[str, Loc] = {
    # main window toolbar
    "toolbar.new_order": Loc("name", "ButtonControl", "Create: New Order"),
    "toolbar.new_invoice": Loc("name", "ButtonControl", "Create: New Invoice", note="not used: the brief wants a follow-up Invoice"),
    "toolbar.save": Loc("name", "ButtonControl", "Save the current contents"),
    "toolbar.new_product": Loc("toolbar", "ButtonControl", "Create a new product",
                               note="3.7 New product. Data › Products has a second button with this name. The left "
                                    "panel's New product fails in 2.2.1 after the Order editor or Data › VATs was "
                                    "active (callEditor error, D-018)"),
    "toolbar.new_contact": Loc("name", "SplitButtonControl", "Create a new contact",
                               note="not used: the brief says New Contact in the left panel (nav.new_contact)"),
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
    "editor.follow_up_invoice": Loc("name", "ButtonControl", "Invoice", screen="order_only",
                                    note="follow-up document, next to the VAT combo; an Invoice has none"),
    "editor.vat_mode": Loc("name", "ComboBoxControl", "VAT", screen="order_editor",
                           note="'With VAT': kept as proposed (1.7), confirmed on the Invoice (5.1)"),
    # document editor: totals
    "editor.vat_total": Loc("name", "EditControl", "VAT", screen="order_editor"),
    "editor.total": Loc("name", "EditControl", "Total", screen="order_editor"),
    # invoice editor: the Order's date as copied (5.1), then payment (5.2-5.3)
    "invoice.order_date": Loc("label", "EditControl", "Order Date", screen="invoice_editor",
                              note="only on an Invoice; its 'Date' is the Invoice Date"),
    "invoice.paid": Loc("name", "CheckBoxControl", "paid", screen="invoice_editor"),
    "invoice.payment_method": Loc("after", "ComboBoxControl", "paid", screen="invoice_editor",
                                  note="unnamed combo right of the paid box"),
    "invoice.paid_on": Loc("label", "EditControl", "at", screen="invoice_paid",
                           note="shown once paid is ticked; a CDateTime field (locator.type_date)"),
    "invoice.value": Loc("name", "EditControl", "Value", screen="invoice_paid", note="shown once paid is ticked"),
    # selector dialogs (Select the address / Select a product)
    "dialog.select_address": Loc("window", "WindowControl", "Select the address", screen="select_dialog"),
    "dialog.select_product": Loc("window", "WindowControl", "Select a product", screen="select_dialog"),
    "dialog.search": Loc("label", "EditControl", "Search:", screen="select_dialog"),
    "dialog.results": Loc("grid", "PaneControl", "", screen="select_dialog",
                          note="NatTable: the largest pane with no input controls; OCR only (grid.py)"),
    "dialog.ok": Loc("name", "ButtonControl", "OK", screen="select_dialog"),
    "dialog.cancel": Loc("name", "ButtonControl", "Cancel", screen="select_dialog"),
    "dialog.save_parts": Loc("name", "WindowControl", "Save Parts", screen="prompt",
                             note="shown when a changed editor is closed; one checkbox row per editor (D-026)"),
    "dialog.information": Loc("name", "WindowControl", "Information", screen="prompt",
                              note="'<customer> has already ordered n times': closed with its OK (D-023)"),
    # editor folder (the tab folder of the active editor)
    "folder.maximize": Loc("name", "ButtonControl", "Maximize", screen="editor_folder",
                           note="maximised, the Items grid shows ~12 lines instead of 1.5 (D-021)"),
    "folder.restore": Loc("name", "ButtonControl", "Restore", screen="editor_folder",
                          note="only there while the folder is maximised"),
    # left panel › Data, and the list views it opens (the view's pane is named like the entry)
    "nav.documents": Loc("name", "TextControl", "Documents"),
    "nav.new_contact": Loc("name", "TextControl", "New Contact", note="left New panel (2.5)"),
    "nav.new_product": Loc("name", "TextControl", "New product",
                           note="not used: fails in 2.2.1 after the Order editor or Data › VATs was active "
                                "(callEditor error); toolbar.new_product instead (D-018)"),
    "nav.payment_terms": Loc("name", "TextControl", "terms of payment"),
    "nav.vats": Loc("name", "TextControl", "VATs"),
    "nav.products": Loc("name", "TextControl", "Products"),
    "view.search": Loc("label", "EditControl", "Search:", screen="view"),
    "view.new_payment_method": Loc("name", "ButtonControl", "Create a new term of payment", screen="view",
                                   note="the green + of Data › terms of payment"),
    "view.new_vat": Loc("name", "ButtonControl", "Create a new tax rate", screen="view",
                        note="the green + of Data › VATs"),
    # New Debtor editor (2.5-2.11)
    "contact.customer_id": Loc("name", "EditControl", "Customer ID", screen="contact_editor"),
    "contact.company": Loc("name", "EditControl", "Company", screen="contact_editor"),
    "contact.first_name": Loc("nth_after_label", "EditControl", "First Name Last Name", 0, "contact_editor"),
    "contact.last_name": Loc("nth_after_label", "EditControl", "First Name Last Name", 1, "contact_editor"),
    "contact.add_address": Loc("name", "ButtonControl", "+", screen="contact_editor"),
    "contact.second_address_tab": Loc("name", "TabItemControl", "additional address #1", screen="contact_editor"),
    "contact.misc_tab": Loc("name", "TabItemControl", "Miscellaneous", screen="contact_editor"),
    "contact.alias": Loc("name", "EditControl", "Alias name", screen="contact_editor"),
    "contact.discount": Loc("name", "EditControl", "Discount", screen="contact_editor"),
    "contact.net_gross": Loc("name", "ComboBoxControl", "Net or Gross", screen="contact_editor"),
    "contact.payment": Loc("name", "ComboBoxControl", "Payment", screen="contact_editor"),
    "address.additional_name": Loc("name", "EditControl", "additional name", screen="contact_editor"),
    "address.street": Loc("name", "EditControl", "Street", screen="contact_editor"),
    "address.zip": Loc("nth_after_label", "EditControl", "ZIP - City", 0, "contact_editor"),
    "address.city": Loc("nth_after_label", "EditControl", "ZIP - City", 1, "contact_editor"),
    "address.country": Loc("name", "ComboBoxControl", "Country", screen="contact_editor"),
    "address.email": Loc("name", "EditControl", "E-Mail", screen="contact_editor"),
    "address.phone": Loc("name", "EditControl", "Telephone", screen="contact_editor"),
    "address.type": Loc("label", "EditControl", "address type", screen="contact_editor"),
    "address.type_button": Loc("label", "ButtonControl", "address type", screen="contact_editor",
                               note="opens the two role checkboxes below"),
    "address.role_invoice": Loc("name", "CheckBoxControl", "Invoice addr.", screen="contact_editor"),
    "address.role_delivery": Loc("name", "CheckBoxControl", "Delivery addr.", screen="contact_editor"),
    # New Term of Payment editor (2.10.3-2.10.5)
    "payment.name": Loc("name", "EditControl", "Name", screen="payment_editor"),
    "payment.description": Loc("name", "EditControl", "Description", screen="payment_editor"),
    "payment.code": Loc("name", "ComboBoxControl", "!editorPaymentPaymentcode!", screen="payment_editor",
                        note="2.2.1 shows the untranslated resource key as the combo's name"),
    "payment.cash_discount": Loc("name", "EditControl", "Cash discount", screen="payment_editor"),
    "payment.discount_days": Loc("name", "EditControl", "Discount Days", screen="payment_editor"),
    "payment.net_days": Loc("name", "EditControl", "Net Days", screen="payment_editor"),
    # New TAX Rate editor (3.6)
    "vat.name": Loc("name", "EditControl", "Name", screen="vat_editor"),
    "vat.description": Loc("name", "EditControl", "Description", screen="vat_editor"),
    "vat.value": Loc("name", "EditControl", "Value", screen="vat_editor"),
    "vat.code": Loc("name", "ComboBoxControl", "VAT code (E-Invoice)", screen="vat_editor"),
    # New product editor (3.8-3.10)
    "product.item_number": Loc("name", "EditControl", "Item Number", screen="product_editor"),
    "product.name": Loc("name", "EditControl", "Name", screen="product_editor"),
    "product.description": Loc("name", "EditControl", "Description", screen="product_editor"),
    "product.price_gross": Loc("label", "EditControl", "Price (gross)", screen="product_editor"),
    "product.cost_price": Loc("label", "EditControl", "cost price (net)", screen="product_editor"),
    "product.vat": Loc("name", "ComboBoxControl", "VAT", screen="product_editor"),
    "product.stock": Loc("name", "EditControl", "Stock", screen="product_editor"),
}

# Editor tab titles the bot waits for (a new editor's title until it is saved)
TITLES = {
    "order": "New Order",
    "invoice": "New Invoice",
    "contact": "New Debtor",
    "payment": "New Term of Payment",
    "vat": "New TAX Rate",
    "product": "New product",
}
# Labels that tell an opened document's kind (beside the price mode)
DOC_KIND_LABELS = ("Order", "Invoice")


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
        case "nth_after_label":
            return L.nth_after_label(root, loc.name, loc.control, loc.index)
    raise ValueError(f"unknown strategy {loc.strategy!r}")
