"""Image → Order, by one of several interchangeable extractors, then `validate` (arithmetic and rules).

consensus  default: both free OCR engines (Windows OCR + RapidOCR) read the image and are compared
           field by field (`consensus.py`); Claude joins as a third vote when ANTHROPIC_API_KEY is set
ocr        Windows OCR only;  rapid: RapidOCR only
claude     Claude vision structured output (`llm`); needs ANTHROPIC_API_KEY
fixture    the hand-verified extraction next to the image (`<name>.expected.json`): ground truth for
           tests, and a way to run the whole pipeline with no OCR or LLM
auto       = consensus
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from order_bot.models import Order

EXTRACTORS = ("auto", "consensus", "ocr", "rapid", "claude", "fixture")


class NeedsReview(Exception):
    """Extraction could not settle one or more fields; carries the consensus report."""

    def __init__(self, message: str, report: dict | None = None):
        super().__init__(message)
        self.report = report or {}


@dataclass
class Extraction:
    order: Order
    extractor: str
    report: dict | None = None  # per-field sources and agreement (consensus only)


def fixture_path(image_path: Path) -> Path:
    """samples/00-sample-order-image.png → samples/00-sample-order.expected.json"""
    stem = image_path.stem.removesuffix("-image")
    return image_path.with_name(f"{stem}.expected.json")


def resolve(name: str) -> str:
    if name == "auto":
        return "consensus"
    if name not in EXTRACTORS:
        raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")
    return name


def run_consensus(image_path: Path, model: str | None = None) -> Extraction:
    from order_bot.extract import consensus, ocr_extract
    from order_bot.extract.llm import normalize
    from order_bot.extract.validate import validate
    from order_bot.fakturama.ocr import engine_available

    readings: dict[str, dict[str, consensus.Candidate]] = {}
    problems: dict[str, list[str]] = {}
    for engine in ("windows", "rapid"):
        if not engine_available(engine):
            problems[engine] = ["engine not available on this machine"]
            continue
        r = ocr_extract.read_fields(image_path, engine)
        readings[engine] = {k: consensus.Candidate(engine, v.text, v.conf) for k, v in r.fields.items()}
        problems[engine] = r.problems

    extra = ["claude"] if os.environ.get("ANTHROPIC_API_KEY") else []
    for name in extra:
        try:
            if name == "claude":
                from order_bot.extract import llm

                raw = llm.extract_raw(image_path, model=model)
            else:
                raise ValueError(f"unknown reader {name!r}")
            readings[name] = {k: consensus.Candidate(name, str(v)) for k, v in consensus.flatten_raw(raw).items()}
        except Exception as e:  # an optional reader failing never blocks the free path
            problems[name] = [f"{type(e).__name__}: {e}"]

    if not readings:
        raise NeedsReview("no reader is available (install the Windows OCR language or rapidocr-onnxruntime)")
    result = consensus.combine(readings, problems)
    report = result.to_json()
    if result.review:
        lines = [f"{k}: {f.reason} (read: {f.sources or 'nothing'})" for k, f in result.review.items()]
        raise NeedsReview("readers could not settle: " + "; ".join(lines), report)
    order = normalize(ocr_extract.to_raw_order(result.texts()))
    issues = validate(order)
    if issues:
        raise NeedsReview("the agreed order doesn't add up: " + "; ".join(map(str, issues)), report)
    return Extraction(order, "consensus", report)


def extract_full(image_path: Path, extractor: str = "auto", model: str | None = None) -> Extraction:
    match resolve(extractor):
        case "consensus":
            return run_consensus(image_path, model)
        case "ocr" | "rapid" as name:
            from order_bot.extract import ocr_extract

            return Extraction(ocr_extract.extract(image_path, "windows" if name == "ocr" else "rapid"), name)
        case "claude":
            from order_bot.extract import llm

            return Extraction(llm.extract(image_path, model=model), "claude")
        case "fixture":
            path = fixture_path(image_path)
            if not path.exists():
                raise FileNotFoundError(f"no fixture for {image_path.name}: expected {path}")
            return Extraction(Order.model_validate_json(path.read_text(encoding="utf-8")), "fixture")
    raise AssertionError("unreachable")


def extract(image_path: Path, extractor: str = "auto", model: str | None = None) -> Order:
    return extract_full(image_path, extractor, model).order
