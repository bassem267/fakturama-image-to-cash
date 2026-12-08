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

`read_fields` is lenient: it returns every field it could read (raw text, with the engine's
confidence where it has one) plus a list of problems, so the consensus extractor can compare two
engines field by field. `extract` is strict: any problem raises.

The OCR text then goes through the same normalisation (`order_bot.extract.llm.normalize`) and the
same arithmetic validation as the Claude extractor.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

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


def key(text: str) -> str:
    """Compare labels ignoring spacing and punctuation: engines differ ('ORDERDATE', 'Line.net')."""
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"\(.*?\)", "", text).upper())


LABEL_KEYS = {key(t) for t in LABELS.values()} | {key(t) for t in SECTION_TITLES}


def find_label(lines: list[Line], label: str) -> Line | None:
    hits = [ln for ln in lines if key(ln.text) == key(label)]
    if len(hits) > 1:
        raise ExtractionError(f"label {label!r} appears {len(hits)} times")
    return hits[0] if hits else None


def is_label(line: Line) -> bool:
    return key(line.text) in LABEL_KEYS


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


def address_lines(lines: list[Line], label: Line) -> dict[str, Line]:
    """name_line, street, zip, city, country from the 4-line block under an address label."""
    block = lines_below(lines, label)
    if len(block) != 4:
        raise ExtractionError(
            f"{label.text}: expected 4 lines (name, street, ZIP city, country), got {[b.text for b in block]}")
    name, street, zip_city, country = block
    m = re.fullmatch(r"(\d{4,5})\s*(.+)", zip_city.text)
    if not m:
        raise ExtractionError(f"{label.text}: can't split ZIP and city in {zip_city.text!r}")
    part = lambda text: Line((zip_city.words[0].__class__(text, zip_city.box),), zip_city.conf)  # noqa: E731
    return {"name_line": name, "street": street, "zip": part(m[1]), "city": part(m[2]), "country": country}


def address_below(lines: list[Line], label: Line) -> RawAddress:
    return RawAddress(**{k: v.text for k, v in address_lines(lines, label).items()})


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


def _column_title(text: str) -> str | None:
    return next((name for title, name in COLUMNS.items() if key(text) == key(title)), None)  # "Unit net (EUR)" → UNITNET


def read_header_cell(gray: Image.Image, box: Box, engine: str = "windows") -> str:
    """Re-read one header cell alone: light text on a dark band is inverted first."""
    cell = gray.crop(box)
    if sum(cell.resize((1, 1), Image.BOX).tobytes()) < 128:
        cell = ImageOps.invert(cell)
    big = ImageOps.expand(cell.resize((cell.width * 3, cell.height * 3), Image.LANCZOS), border=40, fill=255)
    return " ".join(ln.text for ln in ocr_image(big, engine)).strip()


def table_columns(gray: Image.Image, header: list[Line], body_top: int, body_bottom: int,
                  engine: str = "windows") -> list[Column]:
    rules = vertical_rules(gray, body_top, body_bottom)
    if len(rules) < 2:
        raise ExtractionError("items table: no column rules found")
    top, bottom = min(ln.box[1] for ln in header) - 8, max(ln.box[3] for ln in header) + 8
    columns = []
    for left, right in zip(rules, rules[1:]):
        words = [ln for ln in header if left < (ln.box[0] + ln.box[2]) / 2 < right]
        text = " ".join(ln.text for ln in sorted(words, key=lambda ln: ln.box[1]))
        name = _column_title(text)
        if name is None and right - left > 20:  # a misread title ('SW' for 'SKU'): read the cell alone
            name = _column_title(read_header_cell(gray, (left + 3, top, right - 3, bottom), engine))
        if name is not None:
            columns.append(Column(name, left, right))
    missing = set(COLUMNS.values()) - {c.field for c in columns}
    if missing:
        raise ExtractionError(f"items table: columns not found: {sorted(missing)}")
    return columns


@dataclass(frozen=True)
class Value:
    text: str
    conf: float | None = None  # None: the engine gives no confidence


@dataclass
class Reading:
    """What one OCR engine read: flat field paths ('billing.zip', 'items.0.sku') → raw text."""
    engine: str
    fields: dict[str, Value] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def _enlarge(gray: Image.Image, box: Box) -> Image.Image:
    cell = gray.crop(box)
    return ImageOps.expand(cell.resize((cell.width * 3, cell.height * 3), Image.LANCZOS), border=40, fill=255)


def read_cell(gray: Image.Image, box: Box, engine: str = "windows") -> Value:
    """Re-read one cell alone, enlarged 3× on a white margin."""
    lines = ocr_image(_enlarge(gray, box), engine)
    confs = [ln.conf for ln in lines if ln.conf is not None]
    return Value(" ".join(ln.text for ln in lines).strip(), min(confs) if confs else None)


PREFIX = "Qty"


def read_cell_with_prefix(gray: Image.Image, box: Box, engine: str = "windows") -> Value:
    """Last try for a cell no engine reads alone: a lone thin glyph ('1') is dropped by both OCR
    engines, but read once a known word is drawn in front of it on the same line. The word is
    then removed from the result. A few crop heights and word sizes are tried, first read wins."""
    for grow in (0, 10, -4, 20):
        x0, y0, x1, y1 = box
        cell = gray.crop((x0, y0 - grow, x1, y1 + grow))
        h = cell.height
        for size in (0.45, 0.6, 0.35):
            try:
                f = ImageFont.truetype("segoeui.ttf", max(10, int(h * size)))
            except OSError:
                f = ImageFont.load_default()
            w = int(f.getlength(PREFIX + "  ")) + 10
            im = Image.new("L", (w + cell.width, h), 255)
            ImageDraw.Draw(im).text((5, h / 2), PREFIX, font=f, fill=0, anchor="lm")
            im.paste(cell, (w, 0))
            big = ImageOps.expand(im.resize((im.width * 3, im.height * 3), Image.LANCZOS), border=40, fill=255)
            lines = ocr_image(big, engine)
            words = [x for x in " ".join(ln.text for ln in lines).split() if key(x) != key(PREFIX)]
            if words:
                confs = [ln.conf for ln in lines if ln.conf is not None]
                return Value(" ".join(words), min(confs) if confs else None)
    return Value("")


def fix_identifier(gray: Image.Image, box: Box, text: str, engine: str = "windows") -> str:
    """Second read for identifier segments that contain letters OCR confuses with digits
    ('CHR-ERG-OI' for 'CHR-ERG-01'). Each such segment after a dash is re-read from a crop that
    starts one character before its dash; if that read gives the digit form, it wins."""
    segments = text.split("-")
    if len(segments) < 2:
        return text
    words = ocr_image(_enlarge(gray, box), engine)
    if not words:
        return text
    l, _, r, _ = words[0].box
    char_w = (r - l) / max(len(text), 1) / 3
    start = 0
    for i, seg in enumerate(segments):
        if i and seg.translate(CONFUSABLE) != seg:
            x0 = box[0] + max(0, int((l / 3 - 40 / 3) + (start - 2) * char_w))
            reread = read_cell(gray, (x0, box[1], box[2], box[3]), engine).text.split("-")[-1]
            if reread == seg.translate(CONFUSABLE):
                segments[i] = reread
        start += len(seg) + 1
    return "-".join(segments)


def read_items(image: Image.Image, lines: list[Line], totals_top: int, engine: str = "windows") -> list[dict[str, Value]]:
    """One dict per item row: column name → cell value (raw text)."""
    gray = image.convert("L")
    # the header row is found from any title read right; a misread one is re-read in table_columns
    anchor = find_label(lines, "SKU") or find_label(lines, "Description")
    if anchor is None:
        raise ExtractionError("items table: header 'SKU' not found")
    band = (anchor.box[1] + anchor.box[3]) / 2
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

    columns = table_columns(gray, header, header_bottom + 10, max(ln.box[3] for ln in rows[-1]) + 5, engine)
    items = []
    for row in rows:
        top, bottom = min(ln.box[1] for ln in row) - 10, max(ln.box[3] for ln in row) + 10
        cells: dict[str, Value] = {}
        for col in columns:
            box = (col.left + 3, top, col.right - 3, bottom)
            value = read_cell(gray, box, engine)
            if not value.text:  # lone characters ("2") often come back empty when read alone
                page = [ln for ln in row if box[0] <= (ln.box[0] + ln.box[2]) / 2 <= box[2]]
                value = Value(" ".join(ln.text for ln in page), min((ln.conf for ln in page if ln.conf is not None),
                                                                     default=None))
            if not value.text:  # a lone '1' is dropped even then: read it behind a known word
                value = read_cell_with_prefix(gray, box, engine)
            if col.field == "sku" and value.text:
                value = Value(fix_identifier(gray, box, value.text, engine), value.conf)
            cells[col.field] = value
        items.append(cells)
    return items


# --- whole document ----------------------------------------------------------------------------

SINGLE = ("external_reference", "order_date", "customer_id", "currency", "company", "customer_alias",
          "contact_name", "email", "phone", "payment_method", "paid_status", "payment_date",
          "net_total", "vat_total", "gross_total")


def read_fields(image_path: Path, engine: str = "windows") -> Reading:
    """Lenient read: every field this engine could find, plus the problems it hit."""
    image = Image.open(image_path)
    lines = ocr_image(image, engine)
    reading = Reading(engine)
    labels = {}
    for name, text in LABELS.items():
        try:
            labels[name] = find_label(lines, text)
        except ExtractionError as e:
            reading.problems.append(str(e))
            labels[name] = None
        if labels[name] is None and name not in OPTIONAL:
            reading.problems.append(f"label {text!r} not found")

    for name in SINGLE:
        if labels[name] is None:
            continue
        below = lines_below(lines, labels[name])
        if below:
            reading.fields[name] = Value(below[0].text, below[0].conf)
        elif name not in OPTIONAL:
            reading.problems.append(f"no value under {LABELS[name]!r}")

    for name in ("billing", "delivery"):
        if labels[name] is None:
            continue
        try:
            for part, ln in address_lines(lines, labels[name]).items():
                reading.fields[f"{name}.{part}"] = Value(ln.text, ln.conf)
        except ExtractionError as e:
            reading.problems.append(str(e))

    totals = [labels[k] for k in ("net_total", "vat_total", "gross_total") if labels[k] is not None]
    try:
        if not totals:
            raise ExtractionError("totals labels not found, so the items table has no lower bound")
        for n, cells in enumerate(read_items(image, lines, min(t.box[1] for t in totals), engine)):
            for col, value in cells.items():
                if value.text:
                    reading.fields[f"items.{n}.{col}"] = value
    except ExtractionError as e:
        reading.problems.append(str(e))
    return reading


def item_count(fields: dict[str, object]) -> int:
    idx = [int(k.split(".")[1]) for k in fields if k.startswith("items.")]
    return max(idx) + 1 if idx else 0


def to_raw_order(fields: dict[str, str]) -> RawOrder:
    """Flat field texts → RawOrder. Raises ExtractionError if a required field is missing."""
    def get(name: str, required: bool = True) -> str | None:
        value = fields.get(name)
        if required and not value:
            raise ExtractionError(f"missing field {name}")
        return value or None

    def address(prefix: str) -> RawAddress:
        return RawAddress(**{p: get(f"{prefix}.{p}") for p in ("name_line", "street", "zip", "city", "country")})

    items = []
    for n in range(item_count(fields)):
        g = lambda c, req=True: get(f"items.{n}.{c}", req)  # noqa: E731
        items.append(RawItem(sku=g("sku"), description=g("description"), quantity=g("quantity"),
                             unit=g("unit", False), unit_net=g("unit_net"),
                             discount=parse_percent(g("discount")) + "%", vat=parse_percent(g("vat")) + "%",
                             line_net=g("line_net")))
    if not items:
        raise ExtractionError("no item rows")
    return RawOrder(
        external_reference=get("external_reference"), order_date=get("order_date"),
        customer_id=get("customer_id", False), currency=get("currency", False), company=get("company"),
        customer_alias=get("customer_alias", False), contact_name=get("contact_name"),
        email=get("email", False), phone=get("phone", False),
        billing_address=address("billing"), delivery_address=address("delivery"),
        payment_method=get("payment_method"), paid_status=get("paid_status"),
        payment_date=get("payment_date", False), items=items,
        net_total=get("net_total"), vat_total=get("vat_total"), gross_total=get("gross_total"),
    )


def extract_raw(image_path: Path, engine: str = "windows") -> RawOrder:
    reading = read_fields(image_path, engine)
    if reading.problems:
        raise ExtractionError(f"{engine} OCR: " + "; ".join(reading.problems))
    return to_raw_order({k: v.text for k, v in reading.fields.items()})


def extract(image_path: Path, engine: str = "windows") -> Order:
    return normalize(extract_raw(image_path, engine))
