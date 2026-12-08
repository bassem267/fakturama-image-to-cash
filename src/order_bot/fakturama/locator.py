"""Tiered UIA locator for Fakturama 2.2.1 (design §3). No hardcoded coordinates anywhere.

Tier 1  by_name               Name + control type, e.g. Button "Save the current contents"
Tier 2  by_label              the Text label, then the next control of the expected type (No., Date, Search:)
Tier 3  nth_image_after_label picker icons are unnamed Static images; click the centre of their runtime rect
Tier 4  grid_rect             NatTable panes have no UIA children: hand their rect to OCR (see ocr.py)

The tree-walking functions only use ControlTypeName, Name, GetChildren() and GetParentControl(),
so tests can run them on a fake tree without Windows.
"""
from __future__ import annotations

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

    def probe():
        for w in auto.GetRootControl().GetChildren():
            if title_part in (w.Name or ""):
                return w
            if MAIN_WINDOW_MARK in (w.Name or ""):
                for c in w.GetChildren():
                    if c.ControlTypeName == "WindowControl" and title_part in (c.Name or ""):
                        return c
        return None

    return wait_until(probe, timeout, what=f"window {title_part!r}")


def main_window(timeout: float = 15.0) -> Node:
    return find_window(f"{MAIN_WINDOW_MARK} - ", timeout)


def invoke(node: Node) -> None:
    pattern = node.GetPattern(_auto().PatternId.InvokePattern)
    if not pattern:
        raise NotFound(f"{node.ControlTypeName} {node.Name!r} has no Invoke pattern")
    pattern.Invoke()


def get_value(node: Node) -> str:
    return node.GetPattern(_auto().PatternId.ValuePattern).Value


def set_value(node: Node, text: str) -> str:
    """Set through ValuePattern and return what the control reports back (callers verify it)."""
    node.GetPattern(_auto().PatternId.ValuePattern).SetValue(text)
    return get_value(node)


def rect(node: Node) -> tuple[int, int, int, int]:
    r = node.BoundingRectangle
    return (r.left, r.top, r.right, r.bottom)


def rect_click(node: Node) -> None:
    """Tier 3 click: the centre of the element's own rectangle, read now, never a stored coordinate."""
    left, top, right, bottom = rect(node)
    if right <= left or bottom <= top:
        raise NotFound(f"{node.ControlTypeName} has an empty rectangle (off screen or hidden)")
    _auto().Click((left + right) // 2, (top + bottom) // 2, waitTime=0.2)


def grid_rect(root: Node, near_label: str) -> tuple[int, int, int, int]:
    """Tier 4: the rectangle of the opaque NatTable pane next to a label, for OCR to read."""
    pane = by_label(root, near_label, "PaneControl")
    return rect(pane)
