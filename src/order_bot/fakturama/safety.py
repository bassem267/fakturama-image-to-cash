"""UI fail-safes: read-back after every write, pre-save totals check, foreground/dialog guard,
and a backup of the Fakturama data folder. Pure parsing helpers are unit-tested; the UIA parts
need the live app.
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from order_bot.flow.engine import ManualReview

CURRENCY_SYMBOLS = {"EUR": "€", "GBP": "£", "USD": "$"}
DATE_FORMATS = ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%y")


# --- normalisation of what the UI shows (pure) ---------------------------------------------------

def parse_display_money(text: str) -> Decimal:
    """'€570.00', '570,00 €', '£1,234.50', '1.234,50' → Decimal. Refuses anything else."""
    t = re.sub(r"[^\d.,\-]", "", text.replace(" ", ""))
    if not t:
        raise ValueError(f"no amount in {text!r}")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        t = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else t.replace(",", "")
    try:
        return Decimal(t)
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {text!r}") from e


def parse_display_date(text: str) -> date:
    t = text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unknown date format: {text!r}")


def same_value(kind: str, expected: str, actual: str) -> bool:
    """Compare what we typed with what the control shows, after the formatting the UI applies."""
    try:
        if kind == "money":
            return abs(parse_display_money(expected) - parse_display_money(actual)) < Decimal("0.005")
        if kind == "date":
            return parse_display_date(expected) == parse_display_date(actual)
        if kind == "percent":
            return Decimal(expected.strip(" %")) == Decimal(actual.strip(" %"))
    except (ValueError, InvalidOperation):
        return False
    return expected.strip() == actual.strip()


def totals_mismatches(shown: dict[str, str], expected: dict[str, Decimal], currency: str) -> list[str]:
    """Pre-save check: every expected total equals what the UI shows within 0.01, in the right currency."""
    problems = []
    symbol = CURRENCY_SYMBOLS.get(currency)
    for name, want in expected.items():
        text = shown.get(name)
        if text is None:
            problems.append(f"{name}: field not found")
            continue
        try:
            got = parse_display_money(text)
        except ValueError as e:
            problems.append(f"{name}: {e}")
            continue
        if abs(got - want) > Decimal("0.01"):
            problems.append(f"{name}: Fakturama shows {text}, the order says {want}")
        other = [s for c, s in CURRENCY_SYMBOLS.items() if c != currency and s in text]
        if symbol and other:
            problems.append(f"{name}: shown in {other[0]}, the order is in {currency} (check Fakturama's currency)")
    return problems


# --- live UIA ------------------------------------------------------------------------------------

def write_and_verify(node, text: str, field: str, kind: str = "text") -> str:
    """Write through ValuePattern, read it back, and stop for review if the UI shows something else."""
    from order_bot.fakturama import locator as L

    actual = L.set_value(node, text)
    if not same_value(kind, text, actual):
        raise ManualReview(f"read-back mismatch in {field}",
                           {"field": field, "expected": text, "actual": actual, "kind": kind})
    return actual


def check_totals(win, order) -> None:
    """4.3 before Save: Fakturama's VAT and Total (and Total Net when shown) equal the source totals."""
    from order_bot.fakturama import locator as L

    shown = {}
    for name in ("Total Net", "VAT", "Total"):
        try:
            shown[name] = L.get_value(L.by_name(win, "EditControl", name))
        except L.NotFound:
            pass
    expected = {"VAT": order.vat_total, "Total": order.gross_total}
    if "Total Net" in shown:
        expected["Total Net"] = order.net_total
    problems = totals_mismatches(shown, expected, order.currency)
    if problems:
        raise ManualReview("totals in Fakturama don't match the order", {"problems": problems, "shown": shown,
                                                                          "expected": {k: str(v) for k, v in expected.items()}})


def make_guard(expected_dialogs: Callable[[str], tuple[str, ...]] = lambda step: ()):
    """Before each step: Fakturama must be the foreground window and show no unexpected dialog."""
    from order_bot.fakturama import locator as L

    def guard(step) -> str | None:
        import uiautomation as auto

        try:
            main = L.main_window(timeout=2)
        except L.NotFound:
            return "Fakturama's main window is not open"
        fg = auto.GetForegroundControl()
        top = fg.GetTopLevelControl() if fg else None
        title = (top.Name if top else "") or ""
        if L.MAIN_WINDOW_MARK not in title:
            return f"Fakturama is not the foreground window (foreground: {title!r})"
        allowed = tuple(step.expect_dialogs) + tuple(expected_dialogs(step.name))
        for child in main.GetChildren():
            if child.ControlTypeName == "WindowControl":
                name = child.Name or ""
                if not any(a in name for a in allowed):
                    return f"unexpected dialog {name!r}"
        return None

    return guard


def backup_data_folder(data_dir: Path, out_dir: Path) -> Path:
    """Copy Fakturama's data folder into the run folder before anything is written."""
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Fakturama data folder not found: {data_dir}")
    target = out_dir / "backup" / data_dir.name
    shutil.copytree(data_dir, target, ignore=shutil.ignore_patterns("*.lck", "*.lock"))
    return target
