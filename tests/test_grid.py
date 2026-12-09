"""Pure parts of the grid reader and the live driver's parsers (no Fakturama needed)."""
from decimal import Decimal

import pytest
from PIL import Image, ImageDraw

from order_bot.fakturama.driver import _num, fix_percent, fold_ocr, parse_address_box
from order_bot.fakturama.grid import _split_rows, find_lines, fix_code, match_columns, matches_shown
from order_bot.flow.ensure import same_no

GRID = 160  # gridline grey


def _grid(width=600, header=36, row_h=40, rows=4, cols=(100, 250, 400), selected=None, dark_header=False,
          header_seps=True, row_seps=True):
    """A synthetic NatTable: header band, thin grey gridlines, optional selected (blue) row."""
    h = header + rows * row_h + 2
    img = Image.new("L", (width, h), 255)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, width - 1, header - 1), fill=110 if dark_header else 240)
    d.line((0, header, width, header), fill=GRID)
    for r in range(rows):
        y0 = header + r * row_h
        if selected == r:
            d.rectangle((0, y0 + 1, width - 1, y0 + row_h - 1), fill=100)
        d.line((0, y0 + row_h, width, y0 + row_h), fill=GRID)
        d.text((cols[0] + 10, y0 + 12), "CHR-ERG-01  Ergonomic", fill=0 if selected != r else 255)
    for x in cols:
        if header_seps:
            d.line((x, 0, x, header - 1), fill=GRID)
        if row_seps:
            d.line((x, header, x, h), fill=GRID)
    return img


def test_find_lines_plain_grid():
    hlines, vlines = find_lines(_grid())
    assert hlines[:5] == [36, 76, 116, 156, 196]
    assert vlines == [100, 250, 400]


def test_find_lines_with_selected_row_and_dark_header():
    hlines, vlines = find_lines(_grid(selected=1, dark_header=True))
    assert vlines == [100, 250, 400]  # gaps between light letters on dark fills are not columns
    assert all(any(abs(y - h) <= 4 for h in hlines) for y in (36, 76, 116, 156))


def test_find_lines_with_a_row_selected_only_as_wide_as_its_columns():
    """Data › VATs selects a row only up to its last column (live, 2026-12-08: 28 'columns' found)."""
    img = _grid(width=900)
    d = ImageDraw.Draw(img)
    y0 = 36 + 40
    d.rectangle((0, y0 + 1, 399, y0 + 39), fill=95)
    for x in (100, 250):
        d.line((x, y0 + 1, x, y0 + 39), fill=250)  # light separators inside the selection
    d.text((110, y0 + 12), "VAT 19%   VAT 19%   19.00 %", fill=255)
    _, vlines = find_lines(img)
    assert vlines == [100, 250, 400]


def test_find_lines_dialog_with_separators_in_header_only():
    _, vlines = find_lines(_grid(rows=1, row_seps=False))
    assert vlines == [100, 250, 400]


def test_split_rows_restores_hidden_lines():
    assert _split_rows([0, 40, 120, 160]) == [0, 40, 80, 120, 160]
    assert _split_rows([0, 40, 80]) == [0, 40, 80]


def test_match_columns():
    headers = ["", "No.", "First Name", "Name", "Company", "ZIP", "City", "address type", "additi"]
    assert match_columns(headers, ["Name", "ZIP", "additional name"]) == {"Name": 3, "ZIP": 5, "additional name": 8}
    with pytest.raises(LookupError):
        match_columns(["Name", "Name"], ["Name"])
    with pytest.raises(LookupError):
        match_columns(["", ""], ["VAT"])


def test_fix_code():
    assert fix_code("CUSTOOOOOI") == "CUST000001"
    assert fix_code("PO0000I2", prefix="PO") == "PO000012"
    assert fix_code("Marta") == "Marta"


def test_matches_shown_truncated_cells():
    assert matches_shown("Northstar Office GmbH", "Northstar Office ...")
    assert matches_shown("WEB-2026-0714-A17", "WEB-2026-0714-A...")
    assert not matches_shown("Southstar GmbH", "Northstar Office ...")
    assert not matches_shown("Northstar Office GmbH", "Northstar Office")
    assert not matches_shown("anything", "...")


def test_ocr_number_and_percent_fixes():
    assert fix_percent("0.00 0/0") == "0.00%" and fix_percent("VAT 190/0") == "VAT 19%"
    assert _num("€40.OO") == Decimal("40.00") and _num("-10.00%") == Decimal("-10.00")
    assert _num("€1,234.50") == Decimal("1234.50")
    with pytest.raises(ValueError):
        _num("open")


def test_fold_ocr_and_document_numbers():
    assert fold_ocr("CHR-ERG-OI") == fold_ocr("CHR-ERG-01")
    assert same_no("POOOOOOI", "PO000001") and not same_no("PO000002", "PO000001")
    assert same_no(None, None) and not same_no(None, "PO000001")


def test_parse_address_box():
    company, first, last, a = parse_address_box(
        "Northstar Office GmbH\r\nMarta Klein\r\nFriedrichstrasse 88\r\nDE-10117 Berlin\r\nGermany")
    assert (company, first, last) == ("Northstar Office GmbH", "Marta", "Klein")
    assert (a.street, a.zip, a.city, a.country) == ("Friedrichstrasse 88", "10117", "Berlin", "Germany")
    assert parse_address_box("") is None


def test_canonical_no_undoes_ocr_swaps_in_the_digit_tail():
    from order_bot.fakturama.driver import canonical_no
    known = {"PO000001"}
    assert canonical_no("INVOOOOOI", known) == "INV000001"
    assert canonical_no("INV000001", known) == "INV000001"
    assert canonical_no("INVOOOOOI", set()) == "INVOOOOOI"  # no width known: as read
    assert canonical_no("INVOICE", known) == "INVOICE"  # tail isn't number-shaped: as read


def test_codes_read_with_typographic_dashes_and_spaces():
    """Live, 2026-12-08: the Items grid read 'PLT—ART— 14' for PLT-ART-14 on line 14."""
    from order_bot.codes import clean_code
    from order_bot.flow.ensure import same_no

    assert clean_code("PLT\u2014ART\u2014 14") == "PLT-ART-14"
    assert fold_ocr("PLT\u2013ART-I4") == fold_ocr("PLT-ART-14")
    assert same_no("PLT\u2014ART\u2014 14", "PLT-ART-14") and not same_no("PLT-ART-15", "PLT-ART-14")


def test_page_clicks_the_scrollbar_part_instead_of_invoking_it(monkeypatch):
    """NatTable's scrollbar ignores UIA Invoke (seen live), so a page is a click on the part."""
    from order_bot.fakturama import grid, locator

    class N:
        def __init__(self, ctype="", name="", aid="", kids=()):
            self.ControlTypeName, self.Name, self.AutomationId, self.kids = ctype, name, aid, list(kids)

        def GetChildren(self):
            return self.kids

    part = N("ButtonControl", "Page up", grid.PAGE_UP)
    pane = N("PaneControl", kids=[N("ScrollBarControl", "Vertical", kids=[part])])
    clicked, invoked = [], []
    monkeypatch.setattr(locator, "rect_click", clicked.append)
    monkeypatch.setattr(locator, "invoke", invoked.append)
    monkeypatch.setattr(grid.time, "sleep", lambda s: None)
    assert grid.page(pane, grid.PAGE_UP) is True
    assert clicked == [part] and invoked == []
    assert grid.page(pane, grid.PAGE_DOWN) is False


def test_a_cust_ref_matches_up_to_ocr_confusions():
    from order_bot.fakturama.grid import matches_shown_code

    assert matches_shown_code("WEB-2026-0714-A17", "WEB-2026-0714-A17")
    assert matches_shown_code("WEB-2026-0714-A17", "WEB-2O26-0714-AI7")      # O for 0, I for 1
    assert matches_shown_code("WEB-2026-0714-A17", "WEB—2026—0714— A17")     # typographic dashes, a stray space
    assert matches_shown_code("WEB-2026-0714-A17", "WEB-2O26-0714-A...")     # truncated and misread
    assert not matches_shown_code("WEB-2026-0714-A17", "WEB-2026-0715-A17")
    assert not matches_shown_code("WEB-2026-0714-A17", "...")
    assert not matches_shown_code("WEB-2026-0714-A17", "")
