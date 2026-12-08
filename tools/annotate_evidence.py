"""Annotate the final run's screenshots for the submission: boxes, arrows and captions.

    python tools/annotate_evidence.py [RUN_DIR] [OUT_DIR]

defaults: docs/evidence/2026-12-08-e2e/clean-run → docs/evidence/annotated. The boxes are drawn
by hand on those screenshots (positions in a 1200×720 preview of the 3000×1800 shot); they are
illustrations only, the bot itself never uses screen positions.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PREVIEW = (1200, 720)
OUT_SIZE = (1500, 900)
RED = (211, 47, 47)
INK = (255, 255, 255)
CAPTION_BG = (18, 53, 36)  # dark green bar

# name: (source screenshot, caption, [(box, label, label_xy)]), in preview coordinates
SHOTS = {
    "1-order-and-debtor": (
        "04-ensure_debtor_selected.png",
        "Stages 1-2: New Order header set and read back; the Debtor picked as one exact row; "
        "payment method checked in Data › terms of payment",
        [((272, 119, 440, 139), "1.4 proposed No. kept", (250, 40)),
         ((582, 119, 707, 139), "1.5 Date = order date", (470, 70)),
         ((725, 119, 917, 139), "1.7 Net", (790, 70)),
         ((298, 172, 629, 189), "1.6 Cust.Ref.", (660, 165)),
         ((300, 209, 614, 248), "2.3 exact Debtor selected, addresses checked (2.4)", (640, 290)),
         ((270, 510, 752, 528), "2.10 Bank Transfer = Credit transfer, 0 / 0 / 0", (420, 580))]),
    "2-product": (
        "06-ensure_product_1.png",
        "Stage 3: VAT 19% (code S) and product CHR-ERG-01 created, then found by exact SKU in "
        "Data › Products (D-017)",
        [((1060, 471, 1184, 489), "3.3 exact SKU search", (880, 410)),
         ((270, 510, 752, 528), "3.9 gross 297.50 = 250.00 × 1.19; 3.10 VAT 19%", (330, 590))]),
    "3-lines-and-totals": (
        "09-ensure_line_2.png",
        "Stages 3-4: both lines read cell by cell by OCR inside the grid's UIA rectangle; "
        "totals compared with the source before Save",
        [((276, 307, 1027, 340), "3.13-3.16 Qty., U.Price, Discount; Price = qty × price × (1 − disc)",
          (330, 420)),
         ((978, 514, 1174, 610), "4.3 570.00 / 108.30 / 678.30 = source", (660, 640))]),
    "4-order-saved": (
        "11-ensure_order_saved.png",
        "Stage 4: Order saved once as PO000001 and checked in Data › Documents; "
        "the follow-up Invoice comes from the Order, not the toolbar",
        [((328, 93, 392, 108), "4.4 saved: PO000001", (420, 140)),
         ((490, 510, 1092, 528), "4.5 one Order row: 14 Jul 2026, WEB-2026-0714-A17, open, €678.30", (420, 590)),
         ((975, 234, 1012, 276), "4.6 follow-up Invoice", (1000, 300))]),
    "5-invoice-paid": (
        "13-ensure_invoice_payment.png",
        "Stage 5: the linked New Invoice INV000001: copied fields checked, payment applied",
        [((300, 172, 632, 276), "5.1 Cust.Ref. and addresses copied from the Order", (660, 290)),
         ((246, 402, 573, 420), "5.3 paid, Bank Transfer, at 18 Jul 2026, Value €678.30", (300, 445))]),
    "6-final-check": (
        "15-final_check.png",
        "Final check (5.5): the Invoice saved and paid in Data › Documents; the Order stays open "
        "(previous screenshot)",
        [((393, 93, 460, 108), "5.4 saved once: INV000001", (480, 140)),
         ((490, 510, 1092, 528), "5.5 Invoice row: paid, €678.30", (560, 590))]),
}


def _font(size: int):
    for name in ("segoeuib.ttf", "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def annotate(src: Path, caption: str, marks, out: Path) -> None:
    img = Image.open(src).convert("RGB").resize(OUT_SIZE, Image.LANCZOS)
    k = OUT_SIZE[0] / PREVIEW[0]
    d = ImageDraw.Draw(img)
    f = _font(20)
    for box, label, (lx, ly) in marks:
        x0, y0, x1, y1 = (round(v * k) for v in box)
        d.rectangle((x0 - 3, y0 - 3, x1 + 3, y1 + 3), outline=RED, width=4)
        tx, ty = round(lx * k), round(ly * k)
        tw, th = d.textbbox((0, 0), label, font=f)[2:]
        tx = min(tx, OUT_SIZE[0] - tw - 16)
        # arrow from the label to the nearest point of the box
        ax, ay = min(max(tx + tw // 2, x0), x1), (y0 - 3 if ty + th < y0 else y1 + 3)
        sx, sy = tx + tw // 2, (ty + th + 10 if ty + th < y0 else ty - 2)
        d.line((sx, sy, ax, ay), fill=RED, width=4)
        d.ellipse((ax - 6, ay - 6, ax + 6, ay + 6), fill=RED)
        d.rounded_rectangle((tx - 8, ty - 5, tx + tw + 8, ty + th + 8), radius=6, fill=RED)
        d.text((tx, ty), label, font=f, fill=INK)
    bar = 56
    framed = Image.new("RGB", (OUT_SIZE[0], OUT_SIZE[1] + bar), CAPTION_BG)
    framed.paste(img, (0, bar))
    ImageDraw.Draw(framed).text((16, 14), caption, font=_font(22), fill=INK)
    framed.save(out, optimize=True)


def main(argv: list[str]) -> None:
    run = Path(argv[0]) if argv else Path("docs/evidence/2026-12-08-e2e/clean-run")
    out = Path(argv[1]) if len(argv) > 1 else Path("docs/evidence/annotated")
    out.mkdir(parents=True, exist_ok=True)
    for name, (src, caption, marks) in SHOTS.items():
        annotate(run / src, caption, marks, out / f"{name}.png")
        print(out / f"{name}.png")


if __name__ == "__main__":
    main(sys.argv[1:])
