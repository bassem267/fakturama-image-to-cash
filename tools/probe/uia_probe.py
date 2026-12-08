"""Dump the UI Automation tree of every top-level window whose Name contains "Fakturama".

Usage: python uia_probe.py [output_path] [--title SUBSTRING]
Writes one line per element: indentation, ControlTypeName, Name, AutomationId,
ClassName, BoundingRectangle, supported patterns, and the Value pattern's value.
"""
import argparse
import sys

import uiautomation as auto

MAX_DEPTH = 30

PATTERNS = [
    ("Invoke", auto.PatternId.InvokePattern),
    ("Value", auto.PatternId.ValuePattern),
    ("Toggle", auto.PatternId.TogglePattern),
    ("Selection", auto.PatternId.SelectionPattern),
    ("SelectionItem", auto.PatternId.SelectionItemPattern),
    ("ExpandCollapse", auto.PatternId.ExpandCollapsePattern),
    ("Grid", auto.PatternId.GridPattern),
    ("Table", auto.PatternId.TablePattern),
    ("LegacyIAccessible", auto.PatternId.LegacyIAccessiblePattern),
]


def safe(fn, default=""):
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def clean(s):
    return str(s).replace("\r", "\\r").replace("\n", "\\n")


def describe(ctrl):
    patterns = []
    value = None
    for name, pid in PATTERNS:
        p = safe(lambda: ctrl.GetPattern(pid), None)
        if p:
            patterns.append(name)
            if name == "Value":
                value = safe(lambda: p.Value, None)
    rect = safe(lambda: ctrl.BoundingRectangle, None)
    rect_s = f"({rect.left},{rect.top},{rect.right},{rect.bottom})" if rect else "()"
    parts = [
        safe(lambda: ctrl.ControlTypeName, "?"),
        f'Name="{clean(safe(lambda: ctrl.Name))}"',
        f'AutomationId="{clean(safe(lambda: ctrl.AutomationId))}"',
        f'Class="{clean(safe(lambda: ctrl.ClassName))}"',
        f"Rect={rect_s}",
        f"Patterns=[{','.join(patterns)}]",
    ]
    if value is not None:
        parts.append(f'Value="{clean(value)}"')
    return " ".join(parts)


def walk(ctrl, depth, out, counts):
    counts["total"] += 1
    t = safe(lambda: ctrl.ControlTypeName, "?")
    counts[t] = counts.get(t, 0) + 1
    out.write("  " * depth + describe(ctrl) + "\n")
    if depth >= MAX_DEPTH:
        return
    for child in safe(lambda: ctrl.GetChildren(), []):
        walk(child, depth + 1, out, counts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output", nargs="?", help="output file (default: stdout)")
    ap.add_argument("--title", default="Fakturama", help="substring of top-level window Name")
    args = ap.parse_args()

    root = auto.GetRootControl()
    # SWT dialogs are owned windows: UIA shows them as WindowControl children of
    # the main window, not as top-level windows, so look one level down too.
    windows = []
    for w in root.GetChildren():
        if args.title.lower() in (w.Name or "").lower():
            windows.append(w)
        elif "fakturama" in (w.Name or "").lower():
            windows += [c for c in w.GetChildren()
                        if c.ControlTypeName == "WindowControl" and args.title.lower() in (c.Name or "").lower()]
    out = open(args.output, "w", encoding="utf-8") if args.output else sys.stdout
    counts = {"total": 0}
    try:
        if not windows:
            out.write(f'No top-level window with Name containing "{args.title}"\n')
        for w in windows:
            out.write(f"=== Window: {w.Name} ===\n")
            walk(w, 0, out, counts)
        summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
        out.write(f"\n=== Counts: {summary}\n")
    finally:
        if out is not sys.stdout:
            out.close()
    print(f"windows={len(windows)} " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
