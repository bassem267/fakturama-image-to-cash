# Long-order run, 2026-12-09

This run shows that a 15-line order goes through when the Items grid has to scroll. Setup:
- Fakturama 2.2.1 on Windows 11 (200 % scaling), currency EUR.
- The window was set to 2800×1500 so that only about 7 lines show at once. That is test setup only; the bot uses no positions.
- Input: `samples/01-long-order-image.png`, a synthetic order made by `tools/make_long_order.py`, read with the `consensus` extractor.
- Start data: the database the 2026-12-08 run left (`../2026-12-08-e2e/`). So Northstar Office GmbH, Bank Transfer, VAT 19 %, CHR-ERG-01 and MAT-DESK-02 already exist, and the other 13 products are new.

```powershell
python -m order_bot run samples\01-long-order-image.png
```

| Folder | What |
|---|---|
| `clean-run/` | Run `20261209-152453-9869`: 38 steps OK and 1 already satisfied. `ensure_line_10` is the already-satisfied one: WBD-MAG-10 is 1 × 160.00 with no discount, which is what Fakturama fills in when the product is added. There is a screenshot after every step that acted (38), plus `run.jsonl` (masked), `summary.md` and `preflight.txt` |
| `rerun/` | Run `20261209-161518-df11`: the same image again. 36 steps `already_satisfied` and 3 read-only checks; nothing written |
| `fakturama-database/` | The HSQLDB files after both runs. The PC user's name in "modified by" is replaced with `bot`. In `preflight.txt` the local folder path is shortened to `<work>` |

Result (Data › Documents, `clean-run/38-final_check.png`):
- Order **PO000002**, 15 Jul 2026, Cust.Ref. WEB-2026-0715-L15, 15 lines, net €4,735.00, VAT €899.65, total €5,634.65.
- Invoice **INV000002**, follow-up of PO000002, paid by Bank Transfer on 20 Jul 2026, value €5,634.65.
- The Debtor was found, not created (`CUST000001`). Lines 1 and 2 were picked from the existing products, and the other 13 products were created, so the database holds 15.

Getting here took three fixes to how the bot scrolls the grid. Each was found on a live try and is covered by a unit test (D-025, revised):
1. The grid's scrollbar ignores UIA Invoke, so its parts are clicked at their UIA rectangle.
2. A row half-hidden under the header was read as garbage, so rows the pane cuts off are skipped.
3. Page down moves by pixels and can leave a row cut off on every view. The bot now moves down by whole rows with Line down.
