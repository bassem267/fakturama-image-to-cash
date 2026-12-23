"""Tiered UIA locator for Fakturama 2.2.1 (design §3). No hardcoded coordinates anywhere.

Tier 1  by_name               Name + control type, e.g. Button "Save the current contents"
Tier 2  by_label              the Text label, then the next control of the expected type (No., Date, Search:)
Tier 3  nth_image_after_label picker icons are unnamed Static images; click the centre of their runtime rect
Tier 4  (grid.py)             NatTable panes have no UIA children: their rectangle is captured and read by OCR

The tree-walking functions only use ControlTypeName, Name, GetChildren() and GetParentControl(),
so tests can run them on a fake tree without Windows.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol, TypeVar

T = TypeVar("T")

MAX_DEPTH = 30
MAIN_WINDOW_MARK = "Fakturama"


class Node(Protocol):
    ControlTypeName: str
    Name: str

    def GetChildren(self) -> list[Any]: ...
    def GetParentControl(self) -> Any: ...


class NotFound(LookupError):
    pass


# --- pure tree logic (unit-tested) -----------------------------------------------------------

def walk(root: Node, max_depth: int = MAX_DEPTH) -> Iterator[Node]:
    """Depth-first, document order: the order controls appear on screen top-to-bottom, left-to-right."""
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        yield node
        if depth < max_depth:
            stack.extend((c, depth + 1) for c in reversed(node.GetChildren()))


def same_element(a: Node, b: Node) -> bool:
    """uiautomation returns a new wrapper object on every GetChildren() call, so `is` is not enough:
    compare UIA runtime ids when the objects have them."""
    if a is b:
        return True
    get_a, get_b = getattr(a, "GetRuntimeId", None), getattr(b, "GetRuntimeId", None)
    return bool(get_a and get_b and get_a() == get_b())


def find_all(root: Node, control_type: str, name: str | None = None) -> list[Node]:
    return [n for n in walk(root) if n.ControlTypeName == control_type and (name is None or (n.Name or "") == name)]


def by_name(root: Node, control_type: str, name: str) -> Node:
    """Tier 1. Exactly one match, or NotFound: two equal names is ambiguity, not a guess."""
    hits = find_all(root, control_type, name)
    if len(hits) != 1:
        raise NotFound(f"{control_type} named {name!r}: {len(hits)} matches")
    return hits[0]


def by_label(root: Node, label: str, control_type: str, within_levels: int = 2) -> Node:
    """Tier 2. The first `control_type` after the Text `label`, searched in document order inside the
    label's ancestor `within_levels` up. Covers SWT layouts where the field sits in a sibling pane."""
    labels = find_all(root, "TextControl", label)
    if len(labels) != 1:
        raise NotFound(f"label {label!r}: {len(labels)} matches")
    anchor = labels[0]
    scope = anchor
    for _ in range(within_levels):
        parent = scope.GetParentControl()
        if parent is None:
            break
        scope = parent
    seen_label = False
    for node in walk(scope):
        if same_element(node, anchor):
            seen_label = True
        elif seen_label and node.ControlTypeName == control_type:
            return node
    raise NotFound(f"no {control_type} after label {label!r}")


def nth_image_after_label(root: Node, label: str, n: int) -> Node:
    """Tier 3. The n-th (0-based) ImageControl among the label's siblings. In the New Order editor the
    Addresses select-contact icon is n=0 of 2 and the Items select-product icon is n=0 of 4."""
    anchor = by_name(root, "TextControl", label)
    images = [c for c in anchor.GetParentControl().GetChildren() if c.ControlTypeName == "ImageControl"]
    if n >= len(images):
        raise NotFound(f"label {label!r} has {len(images)} icons, wanted index {n}")
    return images[n]


def wait_until(probe: Callable[[], T | None], timeout: float = 15.0, interval: float = 0.25, what: str = "") -> T:
    """Poll instead of sleeping. `probe` returns a value when ready, None (or raises NotFound) when not."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = probe()
            if value is not None:
                return value
        except NotFound:
            pass
        except Exception as e:  # COMError: UIA elements vanish while windows open and close
            if type(e).__name__ != "COMError":
                raise
        if time.monotonic() >= deadline:
            raise NotFound(f"timed out after {timeout}s waiting for {what or probe}")
        time.sleep(interval)


# --- live UIA (needs Windows + uiautomation) -------------------------------------------------

def _auto():
    import uiautomation as auto  # Windows only

    return auto


def find_window(title_part: str, timeout: float = 15.0) -> Node:
    """A top-level window, or a dialog owned by the main window: Fakturama's selectors and message
    boxes are WindowControl children of the main window, not top-level windows (probe finding)."""
    auto = _auto()

    def name(el) -> str:
        try:
            return el.Name or ""
        except Exception:  # COMError: a window that is closing or still starting
            return ""

    def probe():
        for w in auto.GetRootControl().GetChildren():
            if title_part in name(w):
                return w
            if MAIN_WINDOW_MARK in name(w):
                for c in w.GetChildren():
                    if c.ControlTypeName == "WindowControl" and title_part in name(c):
                        return c
        return None

    return wait_until(probe, timeout, what=f"window {title_part!r}")


def main_window(timeout: float = 15.0) -> Node:
    return find_window(f"{MAIN_WINDOW_MARK} - ", timeout)


def bring_to_front(win: Node, timeout: float = 3.0) -> bool:
    """Make Fakturama the window in front, once, before the preflight: a run started from a terminal
    leaves the terminal in front. Windows only lets a process take the foreground right after input,
    hence the Alt tap. After this the bot never takes focus again: the guard only checks it."""
    import ctypes

    user32 = ctypes.windll.user32
    handle = win.NativeWindowHandle
    if user32.GetForegroundWindow() == handle:
        return True
    user32.keybd_event(0x12, 0, 0, 0)  # Alt down
    user32.keybd_event(0x12, 0, 2, 0)  # Alt up
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)   # SW_RESTORE
    user32.SetForegroundWindow(handle)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if user32.GetForegroundWindow() == handle:
            return True
        time.sleep(0.1)
    return False


def invoke(node: Node) -> None:
    pattern = node.GetPattern(_auto().PatternId.InvokePattern)
    if not pattern:
        raise NotFound(f"{node.ControlTypeName} {node.Name!r} has no Invoke pattern")
    pattern.Invoke()


def get_value(node: Node) -> str:
    return node.GetPattern(_auto().PatternId.ValuePattern).Value


def rect(node: Node) -> tuple[int, int, int, int]:
    r = node.BoundingRectangle
    return (r.left, r.top, r.right, r.bottom)


def _vertical_bar(node: Node, levels: int = 12):
    """The vertical scrollbar of the nearest scrolled ancestor (an editor's form), if any."""
    p = node.GetParentControl()
    for _ in range(levels):
        if p is None:
            return None
        bars = [c for c in p.GetChildren() if c.ControlTypeName == "ScrollBarControl" and c.Name == "Vertical"]
        if len(bars) == 1:
            return bars[0]
        p = p.GetParentControl()
    return None


def scroll_into_view(node: Node, max_steps: int = 60, pause: float = 0.15) -> None:
    """Scroll the nearest scrolled ancestor until the element is inside its visible band. SWT
    forms don't scroll to a control that gets focus, and a click must land on the control itself:
    in a short window the Debtor's address type button sits under the docked Documents view."""
    bar = _vertical_bar(node)
    if bar is None:
        return
    _, view_top, _, view_bottom = rect(bar)
    for _ in range(max_steps):
        _, top, _, bottom = rect(node)
        if bottom > view_bottom:
            part = "DownButton"
        elif top < view_top:
            part = "UpButton"
        else:
            return
        buttons = [c for c in bar.GetChildren() if c.AutomationId == part]
        if len(buttons) != 1:
            return
        left, t, right, b = rect(buttons[0])
        _auto().Click((left + right) // 2, (t + b) // 2, waitTime=pause)


def rect_click(node: Node) -> None:
    """Tier 3 click: the centre of the element's own rectangle, read now, never a stored coordinate.
    An element outside its form's visible band is scrolled into view first."""
    scroll_into_view(node)
    left, top, right, bottom = rect(node)
    if right <= left or bottom <= top:
        raise NotFound(f"{node.ControlTypeName} has an empty rectangle (off screen or hidden)")
    _auto().Click((left + right) // 2, (top + bottom) // 2, waitTime=0.2)


def _dpi_scale(node: Node) -> float:
    import ctypes

    top = node.GetTopLevelControl()
    return ctypes.windll.user32.GetDpiForWindow(top.NativeWindowHandle) / 96


def tab_click(item: Node) -> None:
    """Select a tab. SWT CTabFolder items report their UIA rectangle in 96-dpi units on a scaled
    display (probe: 'Miscellaneous' at 595,315 inside a folder at 1041,629 on a 200% screen) and
    SelectionItem.Select fails, so the click point is the item's rectangle, scaled by the window's
    DPI when the unscaled one lies outside its tab folder. Still read at runtime, never stored."""
    left, top, right, bottom = rect(item)
    folder = item.GetParentControl()
    fl, ft, fr, fb = rect(folder)

    def inside(l, t, r, b):
        return fl - 2 <= l and r <= fr + 2 and ft - 2 <= t and b <= fb + 2

    if not inside(left, top, right, bottom):
        s = _dpi_scale(item)
        left, top, right, bottom = (round(v * s) for v in (left, top, right, bottom))
        if not inside(left, top, right, bottom):
            raise NotFound(f"tab {item.Name!r}: rectangle outside its folder even after DPI scaling")
    _auto().Click((left + right) // 2, (top + bottom) // 2, waitTime=0.3)


def escape_keys(text: str) -> str:
    """Literal text for SendKeys, where braces start a key name: "{" is sent as "{{}", "}" as "{}}"."""
    return re.sub(r"[{}]", lambda m: "{" + m.group() + "}", text)


def type_text(node: Node, text: str) -> str:
    """Focus the control, replace its content by typing (SWT only registers keyboard edits: a
    ValuePattern write changes the text but not the editor's model), return what it shows."""
    auto = _auto()
    node.SetFocus()
    if not same_element(auto.GetFocusedControl(), node):
        rect_click(node)  # some SWT edits (a view's Search box) ignore UIA SetFocus
        if not same_element(auto.GetFocusedControl(), node):
            raise NotFound(f"could not focus {node.ControlTypeName} {node.Name!r}; not typing")
    auto.SendKeys("{Ctrl}a{Delete}", waitTime=0.05)
    if text:
        auto.SendKeys(escape_keys(text), interval=0.005, waitTime=0.1)
    return get_value(node)


def combo_items(node: Node) -> list[str]:
    """The names a combo's drop-down lists (expanded and collapsed again; nothing is selected)."""
    ec = node.GetExpandCollapsePattern()
    ec.Expand()
    time.sleep(0.4)
    try:
        return [(n.Name or "").strip() for n in walk(node, 4) if n.ControlTypeName == "ListItemControl"]
    finally:
        ec.Collapse()


def select_combo(node: Node, item: str, max_steps: int = 400) -> str:
    """Choose a combo item so SWT sees a selection event: select it through UIA, then nudge with
    the keyboard (Down/Up or Up/Down) so the widget fires its event; returns the value shown."""
    auto = _auto()
    ec = node.GetExpandCollapsePattern()
    ec.Expand()
    time.sleep(0.4)
    items = [n for n in walk(node, 4) if n.ControlTypeName == "ListItemControl" and (n.Name or "").strip() == item.strip()]
    if len(items) != 1:
        ec.Collapse()
        raise NotFound(f"combo item {item!r}: {len(items)} matches")
    items[0].GetSelectionItemPattern().Select()
    ec.Collapse()
    node.SetFocus()
    def shown() -> str:
        return get_value(node).strip()

    for first, second in (("{Down}", "{Up}"), ("{Up}", "{Down}")):
        auto.SendKeys(first, waitTime=0.15)
        if shown() != item.strip():
            auto.SendKeys(second, waitTime=0.2)
            if shown() == item.strip():
                return shown()
        # else: first/last item, the key didn't move; try the other direction
    return shown()


def nth_after_label(root: Node, label: str, control_type: str, n: int, within_levels: int = 2) -> Node:
    """Like by_label, but the n-th (0-based) control of that type after the label: the Last Name
    edit after 'First Name Last Name', the City edit after 'ZIP - City'."""
    labels = find_all(root, "TextControl", label)
    if len(labels) != 1:
        raise NotFound(f"label {label!r}: {len(labels)} matches")
    anchor = scope = labels[0]
    for _ in range(within_levels):
        parent = scope.GetParentControl()
        if parent is None:
            break
        scope = parent
    seen, count = False, -1
    for node in walk(scope):
        if same_element(node, anchor):
            seen = True
        elif seen and node.ControlTypeName == control_type:
            count += 1
            if count == n:
                return node
    raise NotFound(f"no {control_type} #{n} after label {label!r}")


def editor_tab(root: Node, title: str) -> Node:
    """The editor TabControl whose title is `title` (a leading '*' marks unsaved changes)."""
    hits = [t for t in find_all(root, "TabControl") if (t.Name or "").lstrip("*") == title]
    if len(hits) != 1:
        raise NotFound(f"editor {title!r}: {len(hits)} open")
    return hits[0]


def is_dirty(tab: Node) -> bool:
    return (tab.Name or "").startswith("*")


def type_date(node: Node, day: int, month: int, year: int) -> str:
    """Set Fakturama's date field (a Nebula CDateTime: one Win32 Edit showing e.g. '8 Dec 2026').

    Ctrl+A and a ValuePattern write don't work on it (the write is lost on the next redraw; live
    probe 2026-12-08). It edits one field at a time: Right moves to the next field, Up/Down step the
    active one, digits replace it. Which field is active is found by stepping Up and back Down and
    seeing which part of the text changed; the part's role comes from its text (letters = month,
    four digits = year, else day). Returns the text shown afterwards."""
    import calendar

    auto = _auto()
    node.SetFocus()
    time.sleep(0.2)

    def parts() -> list[str]:
        return get_value(node).split()

    def key(k: str) -> None:
        auto.SendKeys(k, interval=0.03, waitTime=0.2)

    def role(token: str) -> str:
        return "month" if token.isalpha() else "year" if len(token) == 4 else "day"

    def active() -> str | None:
        before = parts()
        key("{Up}")
        after = parts()
        if after != before:
            key("{Down}")
        changed = [i for i in range(min(len(before), len(after))) if before[i] != after[i]]
        if not changed:
            return None
        # a day stepping over a month end changes the month too: the first changed part is the field
        return role(before[changed[-1]] if role(before[changed[0]]) == "month" and len(changed) > 1 else before[changed[0]])

    def goto(target: str) -> None:
        for _ in range(5):
            if active() == target:
                return
            key("{Right}")
        raise NotFound(f"date field: could not reach the {target} part")

    months = [m.lower() for m in calendar.month_abbr]
    goto("day")
    key("01")  # a day that exists in every month while the month changes
    goto("month")
    now = next(t for t in parts() if t.isalpha())
    delta = month - months.index(now.lower()[:3])
    key(("{Up}" if delta > 0 else "{Down}") * abs(delta)) if delta else None
    goto("year")
    key(f"{year:04d}")
    goto("day")
    key(f"{day:02d}")
    auto.SendKeys("{Tab}", waitTime=0.3)
    return get_value(node)


def next_after(root: Node, name: str, control_type: str, within_levels: int = 2) -> Node:
    """The first control of `control_type` after the control named `name` (of any type), in document
    order within its parent's parent: the combo right of the 'paid' checkbox. A control with that name
    and no such neighbour is not a candidate (Data › Documents has a tree item 'paid' once an Invoice
    exists); two that have one is ambiguity."""
    hits = []
    for anchor in [n for n in walk(root) if (n.Name or "") == name and n.ControlTypeName != control_type]:
        scope = anchor
        for _ in range(within_levels):
            parent = scope.GetParentControl()
            if parent is None:
                break
            scope = parent
        seen = False
        for node in walk(scope):
            if same_element(node, anchor):
                seen = True
            elif seen and node.ControlTypeName == control_type:
                hits.append(node)
                break
    if len(hits) != 1:
        raise NotFound(f"{control_type} after {name!r}: {len(hits)} matches")
    return hits[0]


def paste_text(node: Node, text: str) -> None:
    """Replace a field's content in one edit (clipboard paste), so a search filters once on the
    whole text. Fakturama's Select a product takes the product by itself as soon as the filter
    leaves one row, so typing an SKU letter by letter can pick a different product on the way
    (live: typing 'C' picked CHR-ERG-01). The user's clipboard text is put back afterwards."""
    auto = _auto()
    node.SetFocus()
    if not same_element(auto.GetFocusedControl(), node):
        rect_click(node)
    try:
        saved = auto.GetClipboardText()
    except Exception:
        saved = None
    auto.SendKeys("{Ctrl}a{Delete}", waitTime=0.05)
    auto.SetClipboardText(text)
    auto.SendKeys("{Ctrl}v", waitTime=0.3)
    if saved is not None:
        auto.SetClipboardText(saved)


def by_name_outside(root: Node, control_type: str, name: str, outside: str) -> Node:
    """Like by_name, ignoring matches inside a control of type `outside` (e.g. the main toolbar's
    button when an open view has a button with the same name)."""
    def inside(n: Node) -> bool:
        p = n.GetParentControl()
        while p is not None and not same_element(p, root):
            if p.ControlTypeName == outside:
                return True
            p = p.GetParentControl()
        return False

    hits = [n for n in find_all(root, control_type, name) if not inside(n)]
    if len(hits) != 1:
        raise NotFound(f"{control_type} named {name!r} outside {outside}: {len(hits)} matches")
    return hits[0]
