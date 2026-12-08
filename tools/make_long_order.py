"""Render a synthetic 15-line order image in the sample's visual style, plus its fixture.

    python tools/make_long_order.py

Writes samples/01-long-order-image.png and samples/01-long-order.expected.json. All data is
synthetic. Prices are whole euros, so a product's gross price (net x 1.19) and each line's VAT are
exact to the cent, the same way Fakturama computes them. The customer is the sample's (Northstar),
so a run after the sample order exercises the "existing Debtor" branch.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REF, DATE, PAID_ON = "WEB-2026-0715-L15", "2026-07-15", "2026-07-20"
# (sku, description, qty, unit net EUR, discount %); the first two are the sample's products
ITEMS = [
    ("CHR-ERG-01", "Ergonomic Desk Chair", 4, 250, 10),
    ("MAT-DESK-02", "Anti-Fatigue Desk Mat", 5, 40, 0),
    ("DSK-STD-03", "Standing Desk Frame", 2, 480, 5),
    ("LMP-LED-04", "LED Desk Lamp", 6, 35, 0),
    ("MON-ARM-05", "Dual Monitor Arm", 3, 120, 10),
    ("KBD-WRL-06", "Wireless Keyboard", 10, 45, 20),
    ("MSE-WRL-07", "Wireless Mouse", 10, 25, 20),
    ("CAB-DRW-08", "Mobile Drawer Cabinet", 2, 190, 0),
    ("SHF-WAL-09", "Wall Shelf Set", 4, 55, 5),
    ("WBD-MAG-10", "Magnetic Whiteboard", 1, 160, 0),
    ("FTR-ADJ-11", "Adjustable Footrest", 5, 30, 10),
    ("HDS-USB-12", "USB Headset", 8, 65, 15),
    ("CBL-MGT-13", "Cable Management Tray", 6, 20, 0),
    ("PLT-ART-14", "Artificial Desk Plant", 4, 15, 5),
    ("BIN-REC-15", "Recycling Bin Set", 2, 70, 10),
]

NAVY, BLUE, INK, GREY, RULE = (18, 43, 71), (37, 99, 165), (22, 32, 51), (90, 99, 112), (205, 213, 224)
PANEL, ALT, GREEN_BG, GREEN = (234, 241, 248), (246, 248, 251), (226, 243, 233), (37, 110, 64)
W, ROW_H = 1489, 80


def font(size: int, bold: bool = False):
    return ImageFont.truetype("segoeuib.ttf" if bold else "segoeui.ttf", size)


def line_net(qty: int, unit: int, disc: int) -> Decimal:
    v = Decimal(qty * unit) * (100 - disc) / 100
    assert v == v.to_integral(), f"line net {v} isn't whole euros"
    return v.quantize(Decimal("0.01"))


def render(out: Path) -> None:
    table_top = 1400
    table_bottom = table_top + 60 + ROW_H * len(ITEMS)
    H = table_bottom + 340
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    def text(xy, s, size, bold=False, fill=INK, anchor="la"):
        d.text(xy, s, font=font(size, bold), fill=fill, anchor=anchor)

    def panel(box, fill=PANEL):
        d.rounded_rectangle(box, radius=14, fill=fill, outline=RULE, width=2)

    d.rectangle((0, 0, W, 112), fill=NAVY)
    text((93, 56), "Order bot  |  Long-order test fixture", 26, True, "white", "lm")
    text((1396, 56), "SYNTHETIC TEST DATA", 20, True, (220, 228, 238), "rm")
    text((93, 160), "SALES ORDER INPUT", 56, True)
    text((93, 233), "Source document - extract all transaction values from this image", 22, False, GREY)
    d.rounded_rectangle((1233, 160, 1396, 208), radius=24, fill=GREEN_BG, outline=(150, 200, 170), width=2)
    text((1314, 184), "PAID", 22, True, GREEN, "mm")

    text((93, 290), "ORDER", 24, True, BLUE)
    panel((93, 322, 1396, 470))
    for x, label, value, bold in ((121, "EXTERNAL REFERENCE", REF, True), (484, "ORDER DATE", DATE, False),
                                  (800, "CUSTOMER ID", "CUST-1007", False), (1079, "CURRENCY", "EUR", True)):
        text((x, 352), label, 17, True, GREY)
        text((x, 383), value, 27, bold)

    text((93, 514), "CUSTOMER AND CONTACT", 24, True, BLUE)
    panel((93, 545, 1396, 768), "white")
    d.line((745, 568, 745, 745), fill=RULE, width=2)
    text((121, 576), "COMPANY", 17, True, GREY)
    text((121, 606), "Northstar Office GmbH", 27, True)
    text((121, 660), "CUSTOMER ALIAS", 17, True, GREY)
    text((121, 690), "NORTHSTAR-BERLIN", 26)
    text((782, 567), "CONTACT NAME", 17, True, GREY)
    text((782, 597), "Marta Klein", 26)
    text((782, 637), "EMAIL", 17, True, GREY)
    text((782, 667), "marta.klein@example.test", 26)
    text((782, 707), "PHONE", 17, True, GREY)
    text((782, 737), "+49 30 5550 1420", 26)

    text((93, 812), "ADDRESSES", 24, True, BLUE)
    panel((93, 843, 1396, 1112), "white")
    d.line((745, 866, 745, 1089), fill=RULE, width=2)
    for x, label, block in ((121, "BILLING ADDRESS", ("Northstar Office GmbH", "Friedrichstrasse 88", "10117 Berlin", "Germany")),
                            (782, "DELIVERY ADDRESS", ("Northstar Office Warehouse", "Beusselstrasse 44", "10553 Berlin", "Germany"))):
        text((x, 874), label, 17, True, GREY)
        for i, s in enumerate(block):
            text((x, 917 + 34 * i), s, 24)

    text((93, 1156), "PAYMENT", 24, True, BLUE)
    panel((93, 1188, 1396, 1326))
    for x, label, value, bold in ((121, "PAYMENT METHOD", "Bank Transfer", True), (666, "PAID STATUS", "PAID", True),
                                  (987, "PAYMENT DATE", PAID_ON, False)):
        text((x, 1214), label, 17, True, GREY)
        text((x, 1244), value, 27, bold)

    text((93, 1370), "ITEMS", 24, True, BLUE)
    cols = [93, 145, 340, 722, 791, 876, 1025, 1131, 1215, 1396]
    heads = ["#", "SKU", "Description", "Qty", "Unit", "Unit net\n(EUR)", "Disc.", "VAT", "Line net\n(EUR)"]
    d.rectangle((93, table_top, 1396, table_top + 60), fill=NAVY)
    for i, h in enumerate(heads):
        cx = (cols[i] + cols[i + 1]) / 2
        text((cx, table_top + 30), h, 17, True, "white", "mm") if "\n" not in h else \
            d.multiline_text((cx, table_top + 30), h, font=font(16, True), fill="white", anchor="mm", align="center", spacing=-4)
    for r, (sku, desc, qty, unit, disc) in enumerate(ITEMS):
        top = table_top + 60 + r * ROW_H
        if r % 2:
            d.rectangle((93, top, 1396, top + ROW_H), fill=ALT)
        cy = top + ROW_H / 2
        cells = [str(r + 1), sku, desc, str(qty), "pcs", f"{unit:.2f}", f"{disc}%", "19%", f"{line_net(qty, unit, disc):,.2f}"]
        for i, s in enumerate(cells):
            cx = (cols[i] + cols[i + 1]) / 2
            if i == 2:
                text((cols[i] + 12, cy), s, 21, False, INK, "lm")
            else:
                text((cx, cy), s, 21, i in (1, 8), INK, "mm")
    for x in cols:
        d.line((x, table_top, x, table_bottom), fill=RULE if x not in (93, 1396) else (190, 198, 210), width=2)
    d.line((93, table_bottom, 1396, table_bottom), fill=(190, 198, 210), width=2)

    net = sum(line_net(q, u, dd) for _, _, q, u, dd in ITEMS)
    vat = (net * Decimal("0.19")).quantize(Decimal("0.01"))
    top = table_bottom + 24
    panel((93, top, 1396, top + 134), ALT)
    for i, (label, value) in enumerate((("NET TOTAL", net), ("VAT TOTAL", vat), ("GROSS TOTAL", net + vat))):
        cx = 93 + (1303 / 3) * (i + 0.5)
        if i:
            d.line((93 + 1303 / 3 * i, top + 18, 93 + 1303 / 3 * i, top + 116), fill=RULE, width=2)
        text((cx, top + 36), label, 18, True, BLUE if i == 2 else GREY, "mm")
        text((cx, top + 88), f"EUR {value:,.2f}", 30, True, INK, "mm")
    d.line((93, H - 80, 1396, H - 80), fill=RULE, width=2)
    text((93, H - 45), "All data is synthetic  |  Prices are net  |  Dates: YYYY-MM-DD  |  Currency: EUR", 17, False, GREY, "lm")
    text((1396, H - 45), REF, 17, False, GREY, "rm")
    img.save(out, optimize=True)


def fixture() -> dict:
    sample = json.loads(Path("samples/00-sample-order.expected.json").read_text(encoding="utf-8"))
    items = [{"sku": s, "description": desc, "quantity": str(q), "unit": "pcs", "unit_net": f"{u:.2f}",
              "discount_pct": str(dd), "vat_pct": "19", "line_net": str(line_net(q, u, dd))}
             for s, desc, q, u, dd in ITEMS]
    net = sum(line_net(q, u, dd) for _, _, q, u, dd in ITEMS)
    vat = (net * Decimal("0.19")).quantize(Decimal("0.01"))
    return {**sample, "external_ref": REF, "order_date": DATE,
            "payment": {**sample["payment"], "paid_on": PAID_ON},
            "items": items, "net_total": str(net), "vat_total": str(vat), "gross_total": str(net + vat)}


if __name__ == "__main__":
    render(Path("samples/01-long-order-image.png"))
    Path("samples/01-long-order.expected.json").write_text(json.dumps(fixture(), indent=2) + "\n", encoding="utf-8")
    print("samples/01-long-order-image.png", "samples/01-long-order.expected.json")
