"""OCR with the built-in Windows OCR engine (Windows.Media.Ocr): free, offline, no API key.

Two uses:
- reading a whole order image (`ocr_image`), for the offline extractor in `extract/ocr_extract.py`;
- reading an opaque NatTable grid in Fakturama (`ocr_region` / `WindowsOcr.read`): capture the
  screen, crop to the grid's UIA rectangle, OCR only that, and shift the boxes back to screen
  coordinates (tier 4 of the locator).
"""
from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image

Box = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Word:
    text: str
    box: Box

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2


@dataclass(frozen=True)
class Line:
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def box(self) -> Box:
        return (min(w.box[0] for w in self.words), min(w.box[1] for w in self.words),
                max(w.box[2] for w in self.words), max(w.box[3] for w in self.words))


class OcrEngine(Protocol):
    def read(self, screen_rect: Box) -> list[Word]: ...


# --- Windows OCR -------------------------------------------------------------------------------

UPSCALE_BELOW = 1800  # small text OCRs better when the image is enlarged first


async def _recognize(image: Image.Image) -> list[Line]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine as WinOcr
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    engine = WinOcr.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows OCR has no language pack installed for the user profile")

    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(buf.getvalue())
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)
    bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()

    result = await engine.recognize_async(bitmap)
    lines = []
    for line in result.lines:
        words = []
        for w in line.words:
            r = w.bounding_rect
            words.append(Word(w.text, (round(r.x), round(r.y), round(r.x + r.width), round(r.y + r.height))))
        if words:
            lines.append(Line(tuple(words)))
    return lines


def ocr_image(image: Image.Image | Path | str) -> list[Line]:
    """OCR a whole image. Boxes are in the original image's pixel coordinates."""
    img = Image.open(image) if isinstance(image, (str, Path)) else image
    scale = 2 if max(img.size) < UPSCALE_BELOW else 1
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
    lines = asyncio.run(_recognize(img))
    if scale == 1:
        return lines
    return [Line(tuple(Word(w.text, tuple(v // scale for v in w.box)) for w in ln.words)) for ln in lines]


def ocr_region(image: Image.Image, rect: Box) -> list[Line]:
    """OCR only `rect` of `image` (e.g. a NatTable pane's UIA rectangle); boxes come back in
    `image` coordinates, so a screen capture gives screen coordinates."""
    left, top = rect[0], rect[1]
    lines = ocr_image(image.crop(rect))
    return [Line(tuple(Word(w.text, (w.box[0] + left, w.box[1] + top, w.box[2] + left, w.box[3] + top))
                       for w in ln.words)) for ln in lines]


class WindowsOcr:
    """Reads a screen rectangle (a UIA-reported grid rect) with Windows OCR."""

    def read(self, screen_rect: Box) -> list[Word]:
        from PIL import ImageGrab

        shot = ImageGrab.grab(all_screens=True)
        # ImageGrab with all_screens puts the virtual-desktop origin at (0, 0); offset if it is negative
        import ctypes

        ox = ctypes.windll.user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        oy = ctypes.windll.user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        local = (screen_rect[0] - ox, screen_rect[1] - oy, screen_rect[2] - ox, screen_rect[3] - oy)
        lines = ocr_region(shot, local)
        return [Word(w.text, (w.box[0] + ox, w.box[1] + oy, w.box[2] + ox, w.box[3] + oy))
                for ln in lines for w in ln.words]


def group_rows(words: list[Word], tolerance: int = 8) -> list[list[Word]]:
    """Group words into visual rows by their vertical centre, each row sorted left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.cy, w.box[0])):
        if rows and abs(w.cy - rows[-1][0].cy) <= tolerance:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.box[0]) for r in rows]
