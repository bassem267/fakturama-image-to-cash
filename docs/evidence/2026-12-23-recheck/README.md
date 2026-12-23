# Live re-check, 2026-12-23

The review of 9 December changed the code after the recorded runs, so the sample order was run again on the live
Fakturama 2.2.1 (Windows 11, 200 % scaling, EUR), from a clean database:

```powershell
$env:FAKTURAMA_DATA = "<work>\setup\fakturama-data"
python -m order_bot doctor
python -m order_bot run samples\00-sample-order-image.png --backup
python -m order_bot run samples\00-sample-order-image.png
```

Each command was started with another window in front; the bot brought Fakturama forward itself (D-028).

| Folder | What |
|---|---|
| `clean-run/` | Run `20261223-165323-0a7d`: 13 of 13 steps in 5 min 23 s, with `--backup`. Order PO000001 (open, €678.30) and Invoice INV000001 (paid by Bank Transfer on 18 Jul 2026) |
| `rerun/` | Run `20261223-165856-7917`: the same image again. 3 read-only steps, 10 already satisfied, nothing written, 2 min |

`doctor` reported "Ready: every check passed" twice: on the idle app, and with the Order and Invoice open, where it also
checks the currency, the date format and the editor's locators.

## The same evening: the Invoice's copied fields (the brief's 5.1)

The payment step now first confirms what the linked Invoice copied from the Order (D-029), so the sample was run
again from a clean database with that code:

| Folder | What |
|---|---|
| `invoice-check/clean-run/` | Run `20261223-191833-646c`: 13 of 13 steps in 5 min 37 s, with `--backup`. The line of `ensure_invoice_payment` in `run.jsonl` has what was read from the Invoice: Cust.Ref., Order Date 2026-07-14, Net, With VAT, 2 lines, VAT €108.30, Total €678.30 |
| `invoice-check/rerun/` | Run `20261223-192411-738f`: the same image again. 3 read-only steps, 10 already satisfied, nothing written, 2 min |

Read-only, against the saved Invoice of that run: the comparison reported nothing for the sample, and for an order
changed in two places (its date, one quantity) it reported exactly those two. `doctor` reported "Ready" with the
Invoice in front and with the Order in front; getting there took two fixes (D-030).

Only the logs are kept here: `summary.md`, the masked `run.jsonl` and `preflight.txt`, with the local folder path
shortened to `<work>`. The step screenshots of the first live run are in [`../2026-12-08-e2e/`](../2026-12-08-e2e/README.md).
