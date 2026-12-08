"""Order image → Order with free, offline Windows OCR. No API key.

Layout-tolerant: every value is found relative to the OCR box of its printed label, never at a
fixed pixel position.
- Single fields: the nearest line *below* the label whose x-range overlaps the label's.
- Address blocks: the consecutive lines below the label, until a gap or the next label.
- Items table: column boundaries are the table's own vertical rule lines (detected in the image),
  each column is named by the header word inside it, rows are clusters of OCR words between the
  header and the totals. Every cell is then re-read alone at 3× scale, because short tokens such
  as "10%" are often lost or merged in a whole-page read; a cell that comes back empty alone (a
  lone digit) falls back to the whole-page read.

The OCR text then goes through the same normalisation (`order_bot.extract.llm.normalize`) and the
same arithmetic validation as the Claude extractor.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageOps

from order_bot.extract.llm import RawAddress, RawItem, RawOrder, normalize
from order_bot.fakturama.ocr import Box, Line, ocr_image
from order_bot.models import Order


class ExtractionError(ValueError):
    pass


LABELS = {
    "external_reference": "EXTERNAL REFERENCE", "order_date": "ORDER DATE", "customer_id": "CUSTOMER ID",
    "currency": "CURRENCY", "company": "COMPANY", "customer_alias": "CUSTOMER ALIAS",
    "contact_name": "CONTACT NAME", "email": "EMAIL", "phone": "PHONE",
    "billing": "BILLING ADDRESS", "delivery": "DELIVERY ADDRESS",
    "payment_method": "PAYMENT METHOD", "paid_status": "PAID STATUS", "payment_date": "PAYMENT DATE",
    "net_total": "NET TOTAL", "vat_total": "VAT TOTAL", "gross_total": "GROSS TOTAL",
}
OPTIONAL = {"customer_id", "currency", "customer_alias", "email", "phone", "payment_date"}
SECTION_TITLES = {"ORDER", "CUSTOMER AND CONTACT", "ADDRESSES", "PAYMENT", "ITEMS"}
COLUMNS = {"SKU": "sku", "Description": "description", "Qty": "quantity", "Unit": "unit",
           "Unit net": "unit_net", "Disc.": "discount", "VAT": "vat", "Line net": "line_net"}

# Characters Windows OCR confuses inside identifiers, letter → digit.
CONFUSABLE = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5", "B": "8", "Z": "2"})


# --- label anchoring (pure; unit-tested on synthetic lines) ------------------------------------

def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2]


def find_label(lines: list[Line], label: str) -> Line | None:
    hits = [ln for ln in lines if ln.text.strip() == label]
    if len(hits) > 1:
        raise ExtractionError(f"label {label!r} appears {len(hits)} times")
    return hits[0] if hits else None


def is_label(line: Line) -> bool:
    return line.text in LABELS.values() or line.text in SECTION_TITLES


def lines_below(lines: list[Line], label: Line, max_gap_factor: float = 2.5) -> list[Line]:
    """Consecutive lines under `label` in the same column, stopping at a big gap or another label."""
    height = label.box[3] - label.box[1]
    column = sorted((ln for ln in lines if ln.box[1] > label.box[1] and _overlaps(ln.box, label.box)),
                    key=lambda ln: ln.box[1])
    out: list[Line] = []
    bottom = label.box[3]
    for ln in column:
        if is_label(ln) or ln.box[1] - bottom > max_gap_factor * max(height, ln.box[3] - ln.box[1]):
            break
        out.append(ln)
        bottom = ln.box[3]
    return out


def value_below(lines: list[Line], label: Line) -> str | None:
    below = lines_below(lines, label)
    return below[0].text if below else None


def address_below(lines: list[Line], label: Line) -> RawAddress:
    block = [ln.text for ln in lines_below(lines, label)]
    if len(block) != 4:
        raise ExtractionError(f"{label.text}: expected 4 lines (name, street, ZIP city, country), got {block}")
    name, street, zip_city, country = block
    m = re.fullmatch(r"(\d{4,5})\s+(.+)", zip_city)
    if not m:
        raise ExtractionError(f"{label.text}: can't split ZIP and city in {zip_city!r}")
    return RawAddress(name_line=name, street=street, zip=m[1], city=m[2], country=country)


def parse_percent(text: str) -> str:
    """'10%' → '10'. Windows OCR often reads '%' as '0/0' or '96'; in a percent column the sign is
    always printed, so those endings are taken as the sign. Anything else is refused."""
    t = text.replace(" ", "")
    for sign in ("%", "0/0", "o/o", "°/o", "96"):
        if t.endswith(sign) and len(t) > len(sign):
            number = t[: -len(sign)]
            if re.fullmatch(r"\d+(\.\d+)?", number) and Decimal(number) <= 100:
                return number
    raise ExtractionError(f"not a percentage: {text!r}")


# --- the items table ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Column:
    field: str
    left: int
    right: int


def vertical_rules(gray: Image.Image, top: int, bottom: int, dark: int = 235, coverage: float = 0.9) -> list[int]:
    """x positions of vertical lines spanning `top`..`bottom`: columns of pixels that are darker
    than `dark` over at least `coverage` of that height."""
    band = gray.crop((0, top, gray.width, bottom)).point(lambda v: 255 if v < dark else 0)
    profile = list(band.resize((gray.width, 1), Image.BOX).tobytes())  # mode L: one byte per pixel
    xs = [x for x, v in enumerate(profile) if v >= coverage * 255]
    rules: list[int] = []
    for x in xs:  # merge runs of adjacent pixels into one rule
        if rules and x - rules[-1][-1] <= 2:
            rules[-1].append(x)
        else:
            rules.append([x])
    return [round(sum(r) / len(r)) for r in rules]


def table_columns(gray: Image.Image, header: list[Line], body_top: int, body_bottom: int) -> list[Column]:
    rules = vertical_rules(gray, body_top, body_bottom)
    if len(rules) < 2:
        raise ExtractionError("items table: no column rules found")
    columns = []
    for left, right in zip(rules, rules[1:]):
        words = [ln for ln in header if left < (ln.box[0] + ln.box[2]) / 2 < right]
        text = " ".join(ln.text for ln in sorted(words, key=lambda ln: ln.box[1]))
        for title, field in COLUMNS.items():
            if text == title or text.startswith(title + " ("):  # "Unit net (EUR)"
                columns.append(Column(field, left, right))
    missing = set(COLUMNS.values()) - {c.field for c in columns}
    if missing:
        raise ExtractionError(f"items table: columns not found: {sorted(missing)}")
    return columns


def read_cell(gray: Image.Image, box: Box) -> str:
    """Re-read one cell alone, enlarged 3× on a white margin."""
    cell = gray.crop(box)
    big = ImageOps.expand(cell.resize((cell.width * 3, cell.height * 3), Image.LANCZOS), border=40, fill=255)
    return " ".join(ln.text for ln in ocr_image(big)).strip()


def fix_identifier(gray: Image.Image, box: Box, text: str) -> str:
    """Second read for identifier segments that contain letters OCR confuses with digits
    ('CHR-ERG-OI' for 'CHR-ERG-01'). Each such segment after a dash is re-read from a crop that
    starts one character before its dash; if that read gives the digit form, it wins."""
    segments = text.split("-")
    if len(segments) < 2:
        return text
    cell = gray.crop(box)
    words = ocr_image(ImageOps.expand(cell.resize((cell.width * 3, cell.height * 3), Image.LANCZOS),
                                      border=40, fill=255))
    if not words:
        return text
    l, _, r, _ = words[0].box
    char_w = (r - l) / max(len(text), 1) / 3
    start = 0
    for i, seg in enumerate(segments):
        if i and seg.translate(CONFUSABLE) != seg:
            x0 = box[0] + max(0, int((l / 3 - 40 / 3) + (start - 2) * char_w))
            reread = read_cell(gray, (x0, box[1], box[2], box[3])).split("-")[-1]
            if reread == seg.translate(CONFUSABLE):
                segments[i] = reread
        start += len(seg) + 1
    return "-".join(segments)


def read_items(image: Image.Image, lines: list[Line], totals_top: int) -> list[RawItem]:
    gray = image.convert("L")
    sku_header = next((ln for ln in lines if ln.text == "SKU"), None)
    if sku_header is None:
        raise ExtractionError("items table: header 'SKU' not found")
    band = (sku_header.box[1] + sku_header.box[3]) / 2
    header = [ln for ln in lines if abs((ln.box[1] + ln.box[3]) / 2 - band) <= 20]
    header_bottom = max(ln.box[3] for ln in header)

    body = sorted((ln for ln in lines if ln.box[1] > header_bottom + 10 and ln.box[3] < totals_top),
                  key=lambda ln: (ln.box[1] + ln.box[3]) / 2)
    rows: list[list[Line]] = []
    for ln in body:
        cy = (ln.box[1] + ln.box[3]) / 2
        if rows and abs(cy - (rows[-1][0].box[1] + rows[-1][0].box[3]) / 2) <= 12:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    if not rows:
        raise ExtractionError("items table: no item rows found")

    columns = table_columns(gray, header, header_bottom + 10, max(ln.box[3] for ln in rows[-1]) + 5)
    items = []
    for row in rows:
        top, bottom = min(ln.box[1] for ln in row) - 10, max(ln.box[3] for ln in row) + 10
        cells = {}
        for col in columns:
            box = (col.left + 3, top, col.right - 3, bottom)
            # Lone characters ("2") often come back empty when read alone; then use the page read.
            text = read_cell(gray, box) or " ".join(
                w.text for ln in row for w in ln.words if box[0] <= (w.box[0] + w.box[2]) / 2 <= box[2])
            cells[col.field] = fix_identifier(gray, box, text) if col.field == "sku" else text
        try:
            items.append(RawItem(
                sku=cells["sku"], description=cells["description"], quantity=cells["quantity"],
                unit=cells["unit"] or None, unit_net=cells["unit_net"],
                discount=parse_percent(cells["discount"]) + "%", vat=parse_percent(cells["vat"]) + "%",
                line_net=cells["line_net"],
            ))
        except ExtractionError as e:
            raise ExtractionError(f"item row {len(items) + 1} {cells}: {e}") from e
    return items


# --- whole document ----------------------------------------------------------------------------

def extract_raw(image_path: Path) -> RawOrder:
    image = Image.open(image_path)
    lines = ocr_image(image)
    labels = {key: find_label(lines, text) for key, text in LABELS.items()}
    missing = [LABELS[k] for k, v in labels.items() if v is None and k not in OPTIONAL]
    if missing:
        raise ExtractionError(f"labels not found: {missing}")

    def value(key: str) -> str | None:
        label = labels[key]
        if label is None:
            return None
        text = value_below(lines, label)
        if text is None and key not in OPTIONAL:
            raise ExtractionError(f"no value under {label.text!r}")
        return text

    totals_top = min(labels[k].box[1] for k in ("net_total", "vat_total", "gross_total"))
    return RawOrder(
        external_reference=value("external_reference"), order_date=value("order_date"),
        customer_id=value("customer_id"), currency=value("currency"), company=value("company"),
        customer_alias=value("customer_alias"), contact_name=value("contact_name"),
        email=value("email"), phone=value("phone"),
        billing_address=address_below(lines, labels["billing"]),
        delivery_address=address_below(lines, labels["delivery"]),
        payment_method=value("payment_method"), paid_status=value("paid_status"),
        payment_date=value("payment_date"),
        items=read_items(image, lines, totals_top),
        net_total=value("net_total"), vat_total=value("vat_total"), gross_total=value("gross_total"),
    )


def extract(image_path: Path) -> Order:
    return normalize(extract_raw(image_path))
