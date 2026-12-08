"""Image → Order, by one of three interchangeable extractors, then `validate` (pure arithmetic and rules).

ocr      free and offline: Windows OCR + label anchoring (`ocr_extract`)
claude   Claude vision structured output (`llm`); needs ANTHROPIC_API_KEY
fixture  the hand-verified expected extraction stored next to the image (`<name>.expected.json`):
         ground truth for tests, and a way to run the whole pipeline with no OCR or LLM
auto     claude if ANTHROPIC_API_KEY is set, else ocr
"""
from __future__ import annotations

import os
from pathlib import Path

from order_bot.models import Order

EXTRACTORS = ("auto", "ocr", "claude", "fixture")


def fixture_path(image_path: Path) -> Path:
    """samples/00-sample-order-image.png → samples/00-sample-order.expected.json"""
    stem = image_path.stem.removesuffix("-image")
    return image_path.with_name(f"{stem}.expected.json")


def resolve(name: str) -> str:
    if name == "auto":
        return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "ocr"
    if name not in EXTRACTORS:
        raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")
    return name


def extract(image_path: Path, extractor: str = "auto", model: str | None = None) -> Order:
    match resolve(extractor):
        case "ocr":
            from order_bot.extract import ocr_extract

            return ocr_extract.extract(image_path)
        case "claude":
            from order_bot.extract import llm

            return llm.extract(image_path, model=model)
        case "fixture":
            path = fixture_path(image_path)
            if not path.exists():
                raise FileNotFoundError(f"no fixture for {image_path.name}: expected {path}")
            return Order.model_validate_json(path.read_text(encoding="utf-8"))
    raise AssertionError("unreachable")
