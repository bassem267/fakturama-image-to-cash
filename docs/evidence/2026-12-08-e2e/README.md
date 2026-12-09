# End-to-end run, 2026-12-08

Fakturama 2.2.1 on Windows 11 (200 % scaling), currency EUR (locale Ireland), input `samples/00-sample-order-image.png`, extractor `consensus`. Command:

```powershell
python -m order_bot run samples\00-sample-order-image.png
```

| Folder | What |
|---|---|
| `clean-run/` | Run `20261208-194530-8efa` on a clean database, on the brief's click path: 13/13 steps OK. A screenshot after every step (`01-…` to `13-…`), `run.jsonl` (one line per step, e-mail/phone/street masked), `summary.md`, `preflight.txt` (the `doctor` checks) |
| `rerun/` | Run `20261208-195457-1722`: the same image again on the database the clean run left. 10 steps `already_satisfied`, 3 read-only checks, nothing written |
| `fakturama-database/` | Fakturama's database files (HSQLDB) after both runs: open them by copying into a data folder's `Database/` with Fakturama closed |

Result in Fakturama (Data › Documents, `clean-run/13-final_check.png`):
- Order **PO000001**, 14 Jul 2026, Cust.Ref. WEB-2026-0714-A17, open, €678.30.
- Invoice **INV000001**, follow-up of PO000001, paid with Bank Transfer on 18 Jul 2026, Value €678.30. Net 570.00, VAT 108.30.
- Master data created: Debtor Northstar Office GmbH (Main address = Invoice role, a second address = Delivery role), payment method Bank Transfer (Credit transfer), VAT 19% (code S), products CHR-ERG-01 (gross 297.50) and MAT-DESK-02 (gross 47.60).

The data is the synthetic sample order. The database holds Fakturama's own default placeholders (the embedded database's default admin entry and webshop placeholder) with "modified by" set to `bot`; nothing else. Kept by decision D-024. `summary.md` names `order.json` and `extraction.json`; those stay in the run folder and aren't copied here. The extracted order equals `samples/00-sample-order.expected.json`. In `preflight.txt` the local folder path is shortened to `<work>`.

Fakturama's blockers on the brief's click path, with the run that hit them, are in [`../blockers/`](../blockers/) (D-018, D-026).
