"""OCR inside a UIA rectangle (tier 4). Interface only: no engine is wired in yet.

Fakturama's NatTable grids (Items table, selector result lists) expose no rows or cells to UIA.
To apply the exact-match rules (brief 2.3 and 3.3) the bot must read the visible rows, so it
captures the grid's UIA rectangle and OCRs only that image.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Word:
    text: str
    box: tuple[int, int, int, int]  # screen coordinates, derived from the grid's UIA rect + image offset


class OcrEngine(Protocol):
    def read(self, screen_rect: tuple[int, int, int, int]) -> list[Word]: ...


class NotImplementedOcr:
    """Placeholder until an engine is chosen (Windows.Media.Ocr via winrt, or Tesseract)."""

    def read(self, screen_rect: tuple[int, int, int, int]) -> list[Word]:
        raise NotImplementedError("OCR engine not wired in yet; see README 'What's left'")


def group_rows(words: list[Word], tolerance: int = 8) -> list[list[Word]]:
    """Group words into visual rows by their vertical centre, each row sorted left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: ((w.box[1] + w.box[3]) / 2, w.box[0])):
        centre = (w.box[1] + w.box[3]) / 2
        if rows and abs(centre - (rows[-1][0].box[1] + rows[-1][0].box[3]) / 2) <= tolerance:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.box[0]) for r in rows]
