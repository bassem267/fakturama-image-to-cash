"""Read Fakturama's NatTable grids (opaque to UIA) by OCR inside the grid's UIA rectangle (tier 4).

The grid pane is found through UIA (the largest pane in a view or dialog that holds no input
controls), its rectangle is read now, and only that rectangle is captured. NatTable draws thin
grey gridlines, so the cells are found from the pixels: horizontal lines give the header and the
rows, vertical lines in the header give the columns. Each cell is then OCR'd on its own, padded
and upscaled. Whole-pane OCR was tried first and lost letters at cell borders ("Com an" for
"Company", the "First" of "First Name"); per-cell OCR reads them (live probe, 2026-12-08).

Columns are matched by their header text, so a reordered or resized column still reads correctly.
A grid longer than its pane is read view by view through the pane's own vertical scrollbar: its
parts are found by their fixed Win32 ids and clicked at their UIA rectangles, Page up to reach the
top and Line down to move on by whole rows (D-025). Overlapping views are merged.

The pure parts (`find_lines`, `match_columns`, `fix_code`, `matches_shown`, `merge_pages`, and
`read_all`/`scroll_to` over a fake pager) are unit-tested.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from order_bot.codes import fold_ocr

Box = tuple[int, int, int, int]
DARK = 215          # gridlines are 105-192 grey; header fill is 240, cells 255
MAX_LINE = 4        # a gridline is at most this thick; thicker dark runs are fills (selection)


@dataclass
class Row:
    cells: dict[str, str]
    box: Box  # screen rectangle of the row: its centre is where to click to select it
    cell_boxes: dict[str, Box] | None = None  # screen rectangle of each wanted cell (to edit it)
    page: int = 0  # read_all: which page it was read on; boxes are only valid while that page shows
    clipped: bool = False  # cut off by the header or the pane's bottom edge (a scrolled grid)

    @property
    def center(self) -> tuple[int, int]:
        return (self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _runs(flags: list[bool]) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(flags + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    return out


def _merge(lines: list[int], gap: int = 4) -> list[int]:
    """NatTable draws some separators double (1 px dark, 1 px light, 1 px dark): one line each."""
    out: list[int] = []
    for x in lines:
        if out and x - out[-1] <= gap:
            continue
        out.append(x)
    return out


def _thin_lines(flags: list[bool]) -> list[int]:
    """Centres of thin dark runs; a thick run (a selected row's fill) contributes its two edges."""
    out = []
    for a, b in _runs(flags):
        out += [(a + b - 1) // 2] if b - a <= MAX_LINE else [a, b - 1]
    return out


def _split_rows(hlines: list[int]) -> list[int]:
    """NatTable rows all have one height. A gap that is n row heights long is n rows whose lines
    were hidden (a selected row's focus rectangle is dotted, so its line isn't 90% dark)."""
    gaps = [b - a for a, b in zip(hlines, hlines[1:]) if b - a > 10]
    if not gaps:
        return hlines
    row_h = min(gaps, key=lambda g: (sum(abs(g - h) <= 2 for h in gaps) * -1, g))  # the most common gap
    out = hlines[:1]
    for b in hlines[1:]:
        a = out[-1]
        n = round((b - a) / row_h)
        if n >= 2 and abs((b - a) - n * row_h) <= 2 * n:
            out += [a + k * row_h for k in range(1, n)]
        out.append(b)
    return out


def find_lines(img) -> tuple[list[int], list[int]]:
    """Gridline positions in a grayscale PIL image of the pane: (horizontal ys, vertical xs).

    A horizontal line is a pixel row that is mostly dark. A vertical line is a thin dark run through
    the whole height of the header or of a row; every band is looked at and the results joined,
    because dialogs draw separators in the header and list views only in the rows, and a selected
    row or header (dark fill) hides them in that band."""
    w, h = img.size
    px = img.load()
    # a row of pixels is "dark" when most of it is: a gridline, or a filled band (a highlighted
    # header, a selected row). Text never covers most of a row. Thin dark runs are gridlines;
    # thick ones are filled bands and give their two edges (_thin_lines).
    xs_sample = range(0, w, 3)
    half = len(xs_sample) // 2
    hflags = [sorted(px[x, y] for x in xs_sample)[half] < DARK for y in range(h)]
    hlines = _split_rows(_merge(_thin_lines(hflags)))
    if not hlines:
        return [], []
    bounds = [0] + hlines
    hits: dict[int, int] = {}
    bands = 0
    for y0, y1 in zip(bounds, bounds[1:]):
        band = range(y0 + 3, y1 - 2)
        if len(band) < 6:
            continue
        mid = (y0 + y1) // 2
        if sorted(px[x, mid] for x in range(0, w, 7))[len(range(0, w, 7)) // 2] < DARK:
            continue  # a dark fill (selected row, highlighted header): gaps between letters look like lines
        bands += 1
        # a fill that covers only part of the band (Data views select a row only as wide as its
        # columns) is masked out: inside it, gaps between light letters look like dark lines. The
        # fill is found on the band's text-free top and bottom pixel rows.
        fill = [False] * w
        for y in (band[0], band[-1]):
            for a, b in _runs([px[x, y] < DARK for x in range(w)]):
                if b - a > MAX_LINE:
                    for x in range(max(0, a - 2), min(w, b + 2)):
                        fill[x] = True
        vflags = [not fill[x] and all(px[x, y] < DARK for y in band) for x in range(w)]
        for x in _merge([(a + b - 1) // 2 for a, b in _runs(vflags) if b - a <= MAX_LINE]):
            near = next((k for k in hits if abs(k - x) <= 4), x)
            hits[near] = hits.get(near, 0) + 1
    # Only light bands are looked at, and in a light band text never makes a dark run through the
    # whole height, so one band is enough (an empty dialog has separators in its header only).
    need = 1
    return hlines, sorted(x for x, n in hits.items() if n >= need)


def match_columns(headers: list[str], columns: list[str]) -> dict[str, int]:
    """Header texts as read (left to right) → index of each wanted column. Exact (normalised) match
    first; a header cut off by the pane edge ('additi') matches as a prefix. Missing → LookupError."""
    found: dict[str, int] = {}
    normed = [_norm(h) for h in headers]
    for col in columns:
        t = _norm(col)
        idx = [i for i, h in enumerate(normed) if h == t]
        if not idx:
            idx = [i for i, h in enumerate(normed) if len(h) >= 3 and t.startswith(h)]
        if len(idx) != 1:
            raise LookupError(f"grid column {col!r} not found once in header {headers}")
        found[col] = idx[0]
    return found


_CODE = re.compile(r"^([A-Z]*?[A-HJ-NP-Z][-_]?)([0-9OoIl|]+)$")  # prefix ends in a letter OCR does not confuse


def fix_code(text: str, prefix: str | None = None) -> str:
    """OCR of IDs like CUST000001 reads O for 0 and I for 1 in the digit part: fix that part only.
    Give the known `prefix` when it may itself contain O or I (e.g. an order number)."""
    t = text.strip()
    digits = str.maketrans("OoIl|", "00111")
    if prefix is not None:
        if t[:len(prefix)].upper().translate(str.maketrans("0", "O")) == prefix.upper().translate(str.maketrans("0", "O")):
            rest = t[len(prefix):]
            if re.fullmatch(r"[-_]?[0-9OoIl|]+", rest):
                return prefix + rest.translate(digits)
        return t
    m = _CODE.match(t)
    return m.group(1) + m.group(2).translate(digits) if m else t


def matches_shown(expected: str, shown: str) -> bool:
    """A cell matches when equal (case and spacing ignored), or when the cell is truncated with
    '...' and the expected value starts with what is visible."""
    e, s = " ".join(expected.split()).casefold(), " ".join(shown.split()).casefold()
    if s.endswith("...") or s.endswith("…"):
        visible = s.rstrip(".… ").strip()
        return len(visible) >= 3 and e.startswith(visible)
    return e == s


def matches_shown_code(expected: str, shown: str) -> bool:
    """`matches_shown` for a code such as a Cust.Ref.: also equal up to what OCR confuses in codes
    (O/0, I/l/1, typographic dashes, stray spaces). Without this, one misread character in the
    Documents list would hide a saved Order from the duplicate check."""
    if matches_shown(expected, shown):
        return True
    cut = shown.rstrip()
    truncated = cut.endswith(("...", "…"))
    e, s = fold_ocr(expected), fold_ocr(cut.rstrip(".… "))
    return (len(s) >= 3 and e.startswith(s)) if truncated else (bool(s) and e == s)


# --- live -------------------------------------------------------------------------------------------

def grid_pane(root):
    """The largest PaneControl under `root` with no input controls inside (the grid's own scrollbar
    buttons aside): the NatTable canvas."""
    from order_bot.fakturama import locator as L

    def leafy(p) -> bool:
        stack = [(c, 1) for c in p.GetChildren()]
        while stack:
            n, depth = stack.pop()
            if n.ControlTypeName == "ScrollBarControl":
                continue
            if n.ControlTypeName in ("EditControl", "ButtonControl", "ComboBoxControl"):
                return False
            if depth < 6:
                stack.extend((c, depth + 1) for c in n.GetChildren())
        return True

    best, area = None, 0
    for p in (p for p in L.walk(root) if p.ControlTypeName == "PaneControl"):
        left, top, right, bottom = L.rect(p)
        a = max(0, right - left) * max(0, bottom - top)
        if a > area and leafy(p):
            best, area = p, a
    if best is None:
        raise L.NotFound("no grid pane")
    return best


SCALES = (3, 1, 5, 2, 4)  # Windows OCR drops some short words at one scale and reads them at another


def _ocr_cell(img, box: Box) -> str:
    """OCR one cell: padded, upscaled, inverted if it has a dark fill. A cell with ink that reads
    as nothing is tried again at other scales (live: the 'VAT' header read only at 1x and 5x)."""
    from PIL import Image, ImageOps, ImageStat

    from order_bot.fakturama.ocr import ocr_image

    x0, y0, x1, y1 = box
    if x1 - x0 < 6 or y1 - y0 < 6:
        return ""
    c = img.crop((x0 + 3, y0 + 1, x1 - 1, y1 - 1)).convert("L")
    lo, hi = c.getextrema()
    if hi - lo < 60:
        return ""  # nothing drawn in the cell: skip the OCR call
    c = ImageOps.autocontrast(c)
    if ImageStat.Stat(c).median[0] < 128:
        c = ImageOps.invert(c)  # the fill is the darker side: light text on a selected row or header
    pad = Image.new("L", (c.width + 40, c.height + 40), 255)
    pad.paste(c, (20, 20))
    for k in SCALES:
        big = pad.resize((pad.width * k, pad.height * k), Image.LANCZOS) if k > 1 else pad
        text = " ".join(w.text for ln in ocr_image(big) for w in ln.words).strip()
        if text:
            return text
    return ""


def _mouse_away(pane) -> None:
    """A tooltip under the cursor covers cells: park the cursor on the window's title bar first."""
    from order_bot.fakturama import locator as L

    top = pane.GetTopLevelControl()
    if top is None:
        return
    left, t, right, _ = L.rect(top)
    x, y = (left + right) // 2, t + 12
    if L._auto().GetCursorPos() != (x, y):
        L._auto().SetCursorPos(x, y)
        time.sleep(0.3)


def capture(pane):
    """Screenshot of the pane's current UIA rectangle, and that rectangle (screen coordinates)."""
    import ctypes

    from PIL import ImageGrab

    from order_bot.fakturama import locator as L

    left, top, right, bottom = L.rect(pane)
    _mouse_away(pane)
    ox, oy = ctypes.windll.user32.GetSystemMetrics(76), ctypes.windll.user32.GetSystemMetrics(77)
    shot = ImageGrab.grab(all_screens=True).crop((left - ox, top - oy, right - ox, bottom - oy)).convert("RGB")
    return shot, (left, top, right, bottom)


def read_grid(pane, columns: list[str]) -> list[Row]:
    """Rows of the grid, keyed by the wanted column headers. Raises LookupError if the header
    or a wanted column isn't there."""
    img, (left, top, right, _) = capture(pane)
    hlines, vlines = find_lines(img.convert("L"))
    if len(hlines) < 1 or len(vlines) < 2:
        raise LookupError("grid lines not found")
    if hlines[0] < 8:
        hlines = hlines[1:]  # the grid's own top border: the header is the band under it
        top_y = 1
    else:
        top_y = 0
    if not hlines:
        raise LookupError("grid header not found")
    edges = [0] + vlines + [img.width]
    cells_x = [(edges[i], edges[i + 1]) for i in range(len(edges) - 1) if edges[i + 1] - edges[i] > 6]
    headers = [_ocr_cell(img, (x0, top_y, x1, hlines[0])) for x0, x1 in cells_x]
    where = match_columns(headers, columns)
    rows: list[Row] = []
    full = max((b - a for a, b in zip(hlines, hlines[1:])), default=0)  # rows are all one height
    for y0, y1 in zip(hlines, hlines[1:]):
        if y1 - y0 < 12:
            continue  # border lines under the last row
        cells = {col: _ocr_cell(img, (cells_x[i][0], y0 + 2, cells_x[i][1], y1)) for col, i in where.items()}
        if not any(cells.values()):
            continue  # list views draw empty rows down to the bottom
        boxes = {col: (left + cells_x[i][0], top + y0, left + cells_x[i][1], top + y1) for col, i in where.items()}
        rows.append(Row(cells, (left + cells_x[0][0], top + y0, left + vlines[-1], top + y1), boxes,  # drawn columns only
                        clipped=y1 - y0 < 0.85 * full))
    return rows


def read_stable(pane, columns: list[str], timeout: float = 10.0, interval: float = 0.6) -> list[Row]:
    """2.2: 'wait for the list to stabilise': the same rows on two reads in a row."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        try:
            rows = read_grid(pane, columns)
            cells = [r.cells for r in rows]
        except LookupError:
            rows, cells = None, None
        if cells is not None and cells == last:
            return rows
        last = cells
        if time.monotonic() > deadline:
            raise TimeoutError(f"grid did not stabilise in {timeout}s")
        time.sleep(interval)


def click_row(row: Row, double: bool = False) -> None:
    from order_bot.fakturama import locator as L

    x, y = row.center
    if double:
        auto = L._auto()
        auto.Click(x, y, waitTime=0)  # second click well inside the system double-click time
        auto.Click(x, y, waitTime=0.5)
    else:
        L._auto().Click(x, y, waitTime=0.3)


# --- grids longer than their pane -------------------------------------------------------------------

PAGE_UP, PAGE_DOWN = "UpPageButton", "DownPageButton"  # Win32 scrollbar part ids (fixed, not runtime ids)
LINE_DOWN = "DownButton"
MAX_PAGES = 50


def merge_pages(acc: list[dict], page: list[dict]) -> list[dict]:
    """The rows of `page` not already read: a page-down usually leaves a row or more of the previous
    page in view, so the longest tail of `acc` that equals the head of `page` is dropped. An empty
    result means the grid didn't move (the end). Two identical adjacent rows at a page edge would be
    read as one: for item lines that means one SKU twice in a row, which ensure_line stops on anyway."""
    for k in range(min(len(acc), len(page)), 0, -1):
        if acc[-k:] == page[:k]:
            return page[k:]
    return page


def page(pane, part: str) -> bool:
    """Press a part of the pane's vertical scrollbar (PAGE_UP, LINE_DOWN). False if the grid has no
    vertical scrollbar, or the part isn't shown (Windows hides it when the thumb is at that end).
    The part is clicked at the centre of its runtime rectangle: NatTable's scrollbar accepts UIA
    Invoke without moving (checked live on 2.2.1), like the fields that ignore Value writes."""
    from order_bot.fakturama import locator as L

    bars = [n for n in L.walk(pane) if n.ControlTypeName == "ScrollBarControl" and n.Name == "Vertical"]
    if len(bars) != 1:
        return False
    parts = [c for c in bars[0].GetChildren() if c.AutomationId == part]
    if len(parts) != 1:
        return False
    L.rect_click(parts[0])
    time.sleep(0.4)
    return True


def _to_top(pane, pager) -> None:
    for _ in range(MAX_PAGES):
        if not pager(pane, PAGE_UP):
            return
    raise LookupError(f"grid still scrolling up after {MAX_PAGES} pages")


def _whole(rows: list[Row]) -> list[Row]:
    return [r for r in rows if not r.clipped]


def _advance(pane, pager, shown: int) -> bool:
    """Scroll down by `shown - 1` rows with the Line down button, so the last whole row stays in
    view. Page down isn't used: NatTable pages by pixels, so a row can end up cut off at the
    bottom of one page and at the top of the next, and never be read whole (seen live). From the
    top, line steps keep the view aligned to rows."""
    for i in range(max(1, shown - 1)):
        if not pager(pane, LINE_DOWN):
            return i > 0
    return True


def read_all(pane, columns: list[str], read=read_stable, pager=page) -> list[Row]:
    """Every row of the grid: from the top, one view at a time, until scrolling shows nothing new.
    Rows keep the view they were read on (`Row.page`); to click one, use `scroll_to`. A row the
    pane cuts off is skipped: its text is half drawn, and a later view shows it whole (the last
    view ends on the last row, so it cuts the top row instead)."""
    _to_top(pane, pager)
    rows = _whole(read(pane, columns))
    shown = len(rows)
    for n in range(1, MAX_PAGES + 1):
        if not _advance(pane, pager, shown):
            return rows
        view = _whole(read(pane, columns))
        fresh = merge_pages([r.cells for r in rows], [r.cells for r in view])
        if not fresh:
            return rows
        for r in view[len(view) - len(fresh):]:
            r.page = n
            rows.append(r)
        shown = len(view)
    raise LookupError(f"grid still scrolling down after {MAX_PAGES} pages")


def scroll_to(pane, columns: list[str], want, read=read_stable, pager=page) -> Row:
    """Bring the one row where `want(row)` holds into view and return it (boxes valid now). The
    current view is tried first. LookupError if no row, or more than one, matches."""
    rows = _whole(read(pane, columns))
    hits = [r for r in rows if want(r)]
    if not hits:
        _to_top(pane, pager)
        last = None
        for _ in range(MAX_PAGES + 1):
            rows = _whole(read(pane, columns))
            hits = [r for r in rows if want(r)]
            cells = [r.cells for r in rows]
            if hits or cells == last or not _advance(pane, pager, len(rows)):
                break  # found, at the end (the view didn't move), or no scrollbar
            last = cells
    if len(hits) != 1:
        raise LookupError(f"{len(hits)} matching rows in view")
    return hits[0]
