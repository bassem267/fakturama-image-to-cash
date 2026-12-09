"""Two free, offline OCR engines behind one interface (no API key):

- "windows": the OCR built into Windows 10/11 (Windows.Media.Ocr); gives no confidence;
- "rapid":   RapidOCR (PaddleOCR models on ONNX Runtime, CPU); gives a confidence per line.

The consensus extractor runs both and compares them field by field.

Two uses:
- reading a whole order image (`ocr_image`), for the offline extractor in `extract/ocr_extract.py`;
- reading single cells of an opaque NatTable grid in Fakturama: `fakturama/grid.py` captures the
  grid's UIA rectangle, cuts it into cells and calls `ocr_image` on each (tier 4 of the locator).
"""
from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from pathlib import Path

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
    conf: float | None = None  # engine confidence 0..1, when the engine gives one

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def box(self) -> Box:
        return (min(w.box[0] for w in self.words), min(w.box[1] for w in self.words),
                max(w.box[2] for w in self.words), max(w.box[3] for w in self.words))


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


_rapid = None


def _recognize_rapid(image: Image.Image) -> list[Line]:
    """RapidOCR returns one box per text line; each becomes a Line with one Word."""
    global _rapid
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR

    if _rapid is None:
        _rapid = RapidOCR()
    result, _ = _rapid(np.asarray(image.convert("RGB")))
    lines = []
    for points, text, conf in result or []:
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        box = (round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)))
        lines.append(Line((Word(text.strip(), box),), float(conf)))
    return lines


ENGINES = ("windows", "rapid")


def ocr_image(image: Image.Image | Path | str, engine: str = "windows") -> list[Line]:
    """OCR a whole image. Boxes are in the original image's pixel coordinates."""
    img = Image.open(image) if isinstance(image, (str, Path)) else image
    if engine == "rapid":
        return _recognize_rapid(img)
    if engine != "windows":
        raise ValueError(f"unknown OCR engine {engine!r}; choose from {ENGINES}")
    scale = 2 if max(img.size) < UPSCALE_BELOW else 1
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
    lines = asyncio.run(_recognize(img))
    if scale == 1:
        return lines
    return [Line(tuple(Word(w.text, tuple(v // scale for v in w.box)) for w in ln.words)) for ln in lines]


def engine_available(engine: str) -> bool:
    try:
        if engine == "windows":
            from winrt.windows.media.ocr import OcrEngine as WinOcr

            return WinOcr.try_create_from_user_profile_languages() is not None
        if engine == "rapid":
            import rapidocr_onnxruntime  # noqa: F401

            return True
    except Exception:
        return False
    return False


def group_rows(words: list[Word], tolerance: int = 8) -> list[list[Word]]:
    """Group words into visual rows by their vertical centre, each row sorted left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.cy, w.box[0])):
        if rows and abs(w.cy - rows[-1][0].cy) <= tolerance:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.box[0]) for r in rows]
