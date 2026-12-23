"""`python -m order_bot doctor`: is this machine and this Fakturama ready for a run? (D-013)

Checks, each OK / WARN / FAIL with a fix:
  fakturama_running   the main window exists
  version             the installed Fakturama is 2.2.1 (the version the locators were built on), read from
                      the version of its com.sebulli.fakturama.rcp plugin next to Fakturama.exe
  foreground          Fakturama is the window in front (the bot clicks and types into it); it is
                      brought to the front first, once
  no_dialog           no modal dialog is open
  dpi                 display scaling (informational: locators don't depend on it)
  currency            the totals show € (an order in EUR can't be checked against £ or $)
  date_format         the Date field's display format is one the bot can read back
  locator:<name>      every entry of the locator map that the current screen can show resolves

`run` calls the same checks first, without the locator pass, and stops with the failures before
touching anything.
The pure parts (version compare, currency and date detection, report) are unit-tested.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from order_bot.fakturama.safety import CURRENCY_SYMBOLS, DATE_FORMATS

EXPECTED_VERSION = "2.2.1"
EUR_FIX = ("Fakturama shows amounts in {found}; the order is in EUR. In Fakturama: File > Preferences > "
           "General > Currency locale = Ireland (example shown: €-1,234.57), OK, then restart Fakturama. "
           "Steps: docs/setup-windows.md.")


@dataclass
class Check:
    name: str
    status: str  # OK | WARN | FAIL | SKIP
    detail: str = ""


def version_ok(file_version: str | None, expected: str = EXPECTED_VERSION) -> bool:
    if not file_version:
        return False
    parts = re.findall(r"\d+", file_version)
    want = expected.split(".")
    return parts[: len(want)] == want


def currency_symbol(shown: str) -> str | None:
    for code, sym in CURRENCY_SYMBOLS.items():
        if sym in shown:
            return code
    m = re.search(r"\b([A-Z]{3})\b", shown)
    return m.group(1) if m else None


def date_format(shown: str) -> str | None:
    from datetime import datetime

    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(shown.strip(), fmt)
            return fmt
        except ValueError:
            continue
    return None


def currency_check(shown_total: str | None, want: str = "EUR") -> Check:
    if shown_total is None:
        return Check("currency", "SKIP", "no document editor open: open any Order to check the currency")
    found = currency_symbol(shown_total)
    if found == want:
        return Check("currency", "OK", f"totals shown as {shown_total!r}")
    sym = CURRENCY_SYMBOLS.get(found or "", found or "no currency symbol")
    return Check("currency", "FAIL", EUR_FIX.format(found=f"{found} ({sym})" if found else sym))


def screens_shown(document_kind: str | None, dialogs: list[str], editor_open: bool = True) -> set[str]:
    """Which screens of the locator map the window can show now. The document in front decides: only
    an Order has the follow-up Invoice button, only an Invoice has an Order Date and a payment row."""
    screens = {"main"}
    if editor_open:
        screens.add("order_editor")
        if document_kind in ("Order", "Invoice"):
            screens.add("order_only" if document_kind == "Order" else "invoice_editor")
    if any("Select" in d for d in dialogs):
        screens.add("select_dialog")
    return screens


def failed(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.status == "FAIL"]


def report(checks: list[Check]) -> str:
    width = max(len(c.name) for c in checks)
    lines = [f"{c.status:<4}  {c.name:<{width}}  {c.detail}".rstrip() for c in checks]
    bad = failed(checks)
    lines.append("")
    lines.append(f"{len(bad)} problem(s): fix them before a run." if bad else "Ready: every check passed.")
    return "\n".join(lines)


# --- live ------------------------------------------------------------------------------------------

def plugin_version(names: list[str]) -> str | None:
    """'com.sebulli.fakturama.rcp_2.2.1.202611170817.jar' → '2.2.1.202611170817'."""
    for n in names:
        m = re.match(r"com\.sebulli\.fakturama\.rcp_(\d+\.\d+\.\d+[\w.]*?)(\.jar)?$", n)
        if m:
            return m.group(1)
    return None


def _installed_version(exe_path: str) -> str | None:
    from pathlib import Path

    plugins = Path(exe_path).parent / "plugins"
    return plugin_version([p.name for p in plugins.iterdir()]) if plugins.is_dir() else None


def _file_version(path: str) -> str | None:
    """Windows file version of an exe, through the version-info API (no extra dependency)."""
    import ctypes
    from ctypes import wintypes

    ver = ctypes.WinDLL("version", use_last_error=True)
    size = ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(path, 0, size, buf):
        return None
    ptr, length = ctypes.c_void_p(), wintypes.UINT()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
        return None

    class FixedFileInfo(ctypes.Structure):
        _fields_ = [("sig", wintypes.DWORD), ("struc", wintypes.DWORD), ("ms", wintypes.DWORD),
                    ("ls", wintypes.DWORD)]

    info = ctypes.cast(ptr, ctypes.POINTER(FixedFileInfo)).contents
    return f"{info.ms >> 16}.{info.ms & 0xFFFF}.{info.ls >> 16}.{info.ls & 0xFFFF}"


def _process_path(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buf.value if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else None
    finally:
        k32.CloseHandle(handle)


def run_checks(locators: bool = True) -> list[Check]:
    import ctypes

    import uiautomation as auto

    from order_bot.fakturama import locator as L
    from order_bot.fakturama.locators import DOC_KIND_LABELS, LOCATORS, resolve

    checks: list[Check] = []
    try:
        win = L.main_window(timeout=3)
    except L.NotFound:
        return [Check("fakturama_running", "FAIL", "Fakturama's main window is not open: start Fakturama 2.2.1")]
    checks.append(Check("fakturama_running", "OK", win.Name))
    L.bring_to_front(win)  # started from a terminal, the terminal is in front

    path = _process_path(win.ProcessId)
    version = (_installed_version(path) or _file_version(path)) if path else None
    checks.append(Check("version", "OK" if version_ok(version) else "WARN",
                        f"{version or 'unknown'} at {path or '?'}" +
                        ("" if version_ok(version) else f"; the locators were built on {EXPECTED_VERSION}")))

    fg = auto.GetForegroundControl()
    top = fg.GetTopLevelControl().Name if fg and fg.GetTopLevelControl() else ""
    checks.append(Check("foreground", "OK" if L.MAIN_WINDOW_MARK in (top or "") else "FAIL",
                        f"in front: {top!r}" + ("" if L.MAIN_WINDOW_MARK in (top or "")
                                                 else "; bring Fakturama to the front, nothing else on top")))

    dialogs = [c.Name for c in win.GetChildren() if c.ControlTypeName == "WindowControl"]
    checks.append(Check("no_dialog", "FAIL" if dialogs else "OK",
                        f"open: {dialogs}; close it first" if dialogs else "none open"))

    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(win.NativeWindowHandle)
        checks.append(Check("dpi", "OK", f"{dpi} dpi ({round(dpi / 96 * 100)}% scaling); locators don't depend on it"))
    except Exception as e:
        checks.append(Check("dpi", "WARN", f"unreadable: {e}"))

    def value(key: str) -> str | None:
        try:
            return L.get_value(resolve(win, key))
        except Exception:
            return None

    checks.append(currency_check(value("editor.total")))
    shown_date = value("editor.date")
    if shown_date is None:
        checks.append(Check("date_format", "SKIP", "no document editor open"))
    else:
        fmt = date_format(shown_date)
        checks.append(Check("date_format", "OK" if fmt else "FAIL",
                            f"{shown_date!r} = {fmt}" if fmt else f"{shown_date!r}: unknown format; add it to "
                                                                  "safety.DATE_FORMATS"))

    if locators:
        kinds = [k for k in DOC_KIND_LABELS if L.find_all(win, "TextControl", k)]  # the label beside the price mode
        screens = screens_shown(kinds[0] if len(kinds) == 1 else None, dialogs, editor_open=shown_date is not None)
        for key, loc in LOCATORS.items():
            if loc.screen not in screens:
                checks.append(Check(f"locator:{key}", "SKIP", f"needs the {loc.screen} screen"))
                continue
            try:
                resolve(win, key)
                checks.append(Check(f"locator:{key}", "OK", f"{loc.strategy} {loc.name!r}"))
            except L.NotFound as e:
                checks.append(Check(f"locator:{key}", "FAIL", f"{loc.strategy} {loc.name!r}: {e}"))
    return checks
