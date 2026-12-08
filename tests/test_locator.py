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
