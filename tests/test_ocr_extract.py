"""OCR extractor: label anchoring on synthetic lines (any OS), and the real Windows OCR run on the
sample image compared field by field with the hand-verified fixture (Windows only)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from order_bot.extract import fixture_path, resolve
from order_bot.extract.ocr_extract import (ExtractionError, address_below, find_label, lines_below,
                                           parse_percent, value_below)
from order_bot.fakturama.ocr import Line, Word, group_rows

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
IMAGE = SAMPLES / "00-sample-order-image.png"


def line(text: str, left: int, top: int, height: int = 18) -> Line:
    words, x = [], left
    for part in text.split():
        words.append(Word(part, (x, top, x + 10 * len(part), top + height)))
        x += 10 * len(part) + 6
    return Line(tuple(words))


def page() -> list[Line]:
    # Two columns, like the sample's ADDRESSES section, shifted to odd positions: nothing is at fixed pixels.
    return [
        line("BILLING ADDRESS", 130, 900, 12), line("DELIVERY ADDRESS", 790, 900, 12),
        line("Northstar Office GmbH", 131, 940), line("Northstar Office Warehouse", 791, 940),
        line("Friedrichstrasse 88", 131, 975), line("Beusselstrasse 44", 791, 975),
        line("10117 Berlin", 131, 1010), line("10553 Berlin", 791, 1010),
        line("Germany", 131, 1045), line("Germany", 791, 1045),
        line("PAYMENT", 100, 1180), line("PAYMENT METHOD", 130, 1240, 12), line("Bank Transfer", 131, 1270),
    ]


def test_value_below_picks_the_same_column():
    lines = page()
    assert value_below(lines, find_label(lines, "PAYMENT METHOD")) == "Bank Transfer"


def test_address_block_stops_at_gap_and_label():
    lines = page()
    billing = address_below(lines, find_label(lines, "BILLING ADDRESS"))
    delivery = address_below(lines, find_label(lines, "DELIVERY ADDRESS"))
    assert (billing.street, billing.zip, billing.city) == ("Friedrichstrasse 88", "10117", "Berlin")
    assert (delivery.name_line, delivery.zip) == ("Northstar Office Warehouse", "10553")
    assert [ln.text for ln in lines_below(lines, find_label(lines, "BILLING ADDRESS"))][-1] == "Germany"


def test_duplicate_label_is_ambiguous():
    lines = page() + [line("PAYMENT METHOD", 900, 1500, 12)]
    with pytest.raises(ExtractionError):
        find_label(lines, "PAYMENT METHOD")


@pytest.mark.parametrize("text, value", [("10%", "10"), ("190/0", "19"), ("00/0", "0"), ("1096", "10"), ("7.5%", "7.5")])
def test_parse_percent_accepts_ocr_forms_of_the_sign(text, value):
    assert parse_percent(text) == value


@pytest.mark.parametrize("text", ["", "abc", "10", "1500/0"])
def test_parse_percent_refuses_the_rest(text):
    with pytest.raises(ExtractionError):
        parse_percent(text)


def test_group_rows():
    words = [Word("b", (50, 12, 60, 22)), Word("a", (0, 10, 10, 20)), Word("c", (0, 40, 10, 50))]
    assert [[w.text for w in r] for r in group_rows(words)] == [["a", "b"], ["c"]]


def test_fixture_path_and_auto(monkeypatch):
    assert fixture_path(IMAGE).name == "00-sample-order.expected.json"
    assert resolve("auto") == "consensus"  # Claude, when configured, joins the consensus as a vote


def _windows_ocr_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winrt.windows.media.ocr as ocr

        return ocr.OcrEngine.try_create_from_user_profile_languages() is not None
    except Exception:
        return False


@pytest.mark.skipif(not _windows_ocr_available(), reason="needs Windows OCR (Windows.Media.Ocr)")
def test_windows_ocr_reads_the_sample_exactly(sample_order):
    from order_bot.extract.ocr_extract import extract
    from order_bot.extract.validate import validate

    order = extract(IMAGE)
    got, want = order.model_dump(mode="json"), sample_order.model_dump(mode="json")

    def flat(d, prefix=""):
        if isinstance(d, dict):
            return {k: v for key, val in d.items() for k, v in flat(val, f"{prefix}{key}.").items()}
        if isinstance(d, list):
            return {k: v for i, val in enumerate(d) for k, v in flat(val, f"{prefix}{i}.").items()}
        return {prefix.rstrip("."): d}

    wrong = {k: (flat(got).get(k), v) for k, v in flat(want).items() if flat(got).get(k) != v}
    assert wrong == {}, f"fields OCR got wrong (got, want): {wrong}"
    assert validate(order) == []


def _rapid_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


@pytest.mark.skipif(not (_windows_ocr_available() and _rapid_available()), reason="needs both OCR engines")
def test_consensus_of_both_engines_on_the_sample(sample_order):
    from order_bot.extract import extract_full

    x = extract_full(IMAGE, "consensus")
    assert x.order == sample_order
    statuses = {f["status"] for f in x.report["fields"].values()}
    assert statuses <= {"agree", "single_source", "resolved_by_format", "resolved_by_arithmetic"}


LONG_IMAGE = SAMPLES / "01-long-order-image.png"


@pytest.mark.skipif(not (_windows_ocr_available() and _rapid_available()), reason="needs both OCR engines")
def test_consensus_reads_the_15_line_order_exactly():
    """The long-order fixture: Windows OCR misreads the 'SKU' header ('SW') and both engines drop the
    lone '1' in row 10's Qty. The header cell is re-read alone, the digit behind a known word."""
    import json

    from order_bot.extract import extract_full
    from order_bot.models import Order

    want = Order.model_validate(json.loads((SAMPLES / "01-long-order.expected.json").read_text(encoding="utf-8")))
    x = extract_full(LONG_IMAGE, "consensus")
    assert x.order == want and len(x.order.items) == 15
    assert "review" not in {f["status"] for f in x.report["fields"].values()}


@pytest.mark.skipif(not _windows_ocr_available(), reason="needs Windows OCR (Windows.Media.Ocr)")
def test_a_misread_header_title_is_read_again_from_its_cell():
    from PIL import Image

    from order_bot.extract.ocr_extract import read_header_cell

    gray = Image.open(LONG_IMAGE).convert("L")
    assert read_header_cell(gray, (148, 1402, 337, 1458)).upper() == "SKU"


@pytest.mark.skipif(not _windows_ocr_available(), reason="needs Windows OCR (Windows.Media.Ocr)")
def test_a_lone_one_is_read_behind_a_known_word():
    from PIL import Image

    from order_bot.extract.ocr_extract import read_cell_with_prefix

    gray = Image.open(LONG_IMAGE).convert("L")
    top = 1460 + 9 * 80  # row 10, Qty column
    assert read_cell_with_prefix(gray, (728, top + 20, 785, top + 60)).text == "1"
