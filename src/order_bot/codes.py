"""Comparing codes (SKUs, document numbers) read by OCR: no UI imports, used by flow and driver."""
from __future__ import annotations

_DASHES = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
                         "―": "-", "−": "-"})


def clean_code(text: str) -> str:
    """A code as OCR reads it, with typographic dashes made '-' and spaces dropped (codes have none):
    'PLT—ART— 14' -> 'PLT-ART-14' (live, 2026-12-08)."""
    return "".join(text.translate(_DASHES).split())


def fold_ocr(text: str) -> str:
    """Text up to the letters OCR confuses with digits (O/0, I/l/1), for comparing codes."""
    return clean_code(text).upper().translate(str.maketrans("OIL|", "0111"))
