"""The locator's tree logic on a fake tree shaped like the probe dump of the New Order editor."""
from __future__ import annotations

import pytest

from order_bot.fakturama.locator import NotFound, by_label, by_name, nth_image_after_label, wait_until


class Fake:
    def __init__(self, ctype: str, name: str = "", *children: Fake, value: str = ""):
        self.ControlTypeName, self.Name, self.value = ctype, name, value
        self._children = list(children)
        self._parent = None
        for c in self._children:
            c._parent = self

    def GetChildren(self):
        return self._children

    def GetParentControl(self):
        return self._parent


def new_order_tree() -> Fake:
    # Mirrors setup/probe/dump_new_order.txt: unnamed No./Date edits sit in a sibling pane after their labels.
    return Fake("WindowControl", "Fakturama - data",
        Fake("ToolBarControl", "",
             Fake("ButtonControl", "Create: New Order"),
             Fake("ButtonControl", "Save the current contents")),
        Fake("PaneControl", "",
             Fake("TextControl", "No."),
             Fake("PaneControl", "",
                  Fake("EditControl", "", value="PO000001"),
                  Fake("TextControl", "Date"),
                  Fake("PaneControl", "", Fake("EditControl", "", value="8 Dec 2026")),
                  Fake("ComboBoxControl", "", value="Gross"))),
        Fake("PaneControl", "",
             Fake("TextControl", "Cust.Ref."),
             Fake("EditControl", "Cust.Ref."),
             Fake("PaneControl", "",
                  Fake("TextControl", "Addresses"),
                  Fake("ImageControl", "", value="select-contact"),
                  Fake("ImageControl", "", value="new-contact"))),
        Fake("PaneControl", "",
             Fake("TextControl", "Items"),
             *[Fake("ImageControl", "", value=f"icon{i}") for i in range(4)]),
        Fake("PaneControl", "", Fake("PaneControl", "", value="nattable")),
    )


def test_by_name_finds_toolbar_button():
    assert by_name(new_order_tree(), "ButtonControl", "Create: New Order").Name == "Create: New Order"


def test_by_name_refuses_ambiguity():
    tree = Fake("WindowControl", "w", Fake("ButtonControl", "OK"), Fake("ButtonControl", "OK"))
    with pytest.raises(NotFound, match="2 matches"):
        by_name(tree, "ButtonControl", "OK")


def test_by_label_finds_unnamed_edits_in_sibling_pane():
    tree = new_order_tree()
    assert by_label(tree, "No.", "EditControl").value == "PO000001"
    assert by_label(tree, "Date", "EditControl").value == "8 Dec 2026"
    assert by_label(tree, "Date", "ComboBoxControl").value == "Gross"


def test_by_label_named_field():
    assert by_label(new_order_tree(), "Cust.Ref.", "EditControl").Name == "Cust.Ref."


def test_by_label_missing_label():
    with pytest.raises(NotFound):
        by_label(new_order_tree(), "Consultant", "EditControl")


def test_picker_icons():
    tree = new_order_tree()
    assert nth_image_after_label(tree, "Addresses", 0).value == "select-contact"
    assert nth_image_after_label(tree, "Items", 0).value == "icon0"
    with pytest.raises(NotFound):
        nth_image_after_label(tree, "Addresses", 2)


def test_wait_until_returns_when_ready():
    calls = iter([None, None, "ready"])
    assert wait_until(lambda: next(calls), timeout=2, interval=0.01) == "ready"


def test_wait_until_times_out():
    with pytest.raises(NotFound, match="timed out"):
        wait_until(lambda: None, timeout=0.05, interval=0.01, what="nothing")


def test_same_element_uses_runtime_ids_for_fresh_wrappers():
    from order_bot.fakturama.locator import same_element

    class Wrapper:
        def __init__(self, rid):
            self.rid = rid

        def GetRuntimeId(self):
            return self.rid

    assert same_element(Wrapper([42, 1]), Wrapper([42, 1]))
    assert not same_element(Wrapper([42, 1]), Wrapper([42, 2]))


def test_rect_click_scrolls_a_control_below_the_form_into_view(monkeypatch):
    """Live, 2026-12-09: in a short window the Debtor's address type button sat under the docked
    Documents view; the click must scroll the form first, with the form's own scrollbar."""
    from types import SimpleNamespace as NS

    from order_bot.fakturama import locator

    def r(l, t, rr, b):
        return NS(left=l, top=t, right=rr, bottom=b)

    class N:
        def __init__(self, ctype, name="", aid="", box=(0, 0, 0, 0), kids=()):
            self.ControlTypeName, self.Name, self.AutomationId = ctype, name, aid
            self.box, self.kids, self.parent = list(box), list(kids), None
            for k in self.kids:
                k.parent = self

        @property
        def BoundingRectangle(self):
            return r(*self.box)

        def GetChildren(self):
            return self.kids

        def GetParentControl(self):
            return self.parent

    button = N("ButtonControl", box=(1700, 1000, 1740, 1040))
    down = N("ButtonControl", "Line down", "DownButton", box=(2747, 880, 2781, 920))
    bar = N("ScrollBarControl", "Vertical", box=(2747, 275, 2781, 921), kids=[down])
    N("PaneControl", kids=[N("PaneControl", kids=[button]), bar])
    clicks = []

    def click(x, y, waitTime=0):
        clicks.append((x, y))
        if (x, y) == (2764, 900):  # Line down: the form moves up one step
            button.box[1] -= 40
            button.box[3] -= 40

    monkeypatch.setattr(locator, "_auto", lambda: NS(Click=click))
    locator.rect_click(button)
    assert clicks[:-1] == [(2764, 900)] * 3 and button.box[3] <= 921
    assert clicks[-1] == (1720, (button.box[1] + button.box[3]) // 2)


def test_braces_are_escaped_once_for_sendkeys():
    from order_bot.fakturama.locator import escape_keys

    assert escape_keys("Northstar Office GmbH") == "Northstar Office GmbH"
    assert escape_keys("a{b}c") == "a{{}b{}}c"
    assert escape_keys("{}") == "{{}{}}"


def invoice_payment_row(*more) -> Fake:
    return Fake("WindowControl", "Fakturama - data",
                Fake("PaneControl", "", Fake("PaneControl", "",
                     Fake("CheckBoxControl", "paid"), Fake("ComboBoxControl", "", value="Bank Transfer"))),
                *more)


def test_next_after_ignores_a_same_named_control_with_no_such_neighbour():
    """Live, 2026-12-23: once an Invoice exists, the Data › Documents tree has an item 'paid' too."""
    from order_bot.fakturama.locator import next_after

    tree = Fake("TreeControl", "", Fake("TreeItemControl", "Invoices",
                                        Fake("TreeItemControl", "unpaid"), Fake("TreeItemControl", "paid")))
    assert next_after(invoice_payment_row(), "paid", "ComboBoxControl").value == "Bank Transfer"
    assert next_after(invoice_payment_row(tree), "paid", "ComboBoxControl").value == "Bank Transfer"


def test_next_after_refuses_two_candidates_and_none():
    from order_bot.fakturama.locator import next_after

    twice = invoice_payment_row(Fake("PaneControl", "", Fake("PaneControl", "",
                                Fake("CheckBoxControl", "paid"), Fake("ComboBoxControl", "", value="Cash"))))
    with pytest.raises(NotFound, match="2 matches"):
        next_after(twice, "paid", "ComboBoxControl")
    with pytest.raises(NotFound, match="0 matches"):
        next_after(invoice_payment_row(), "shipped", "ComboBoxControl")
