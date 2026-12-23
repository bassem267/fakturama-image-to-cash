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

Only the logs are kept here: `summary.md`, the masked `run.jsonl` and `preflight.txt`, with the local folder path
shortened to `<work>`. The step screenshots of the first live run are in [`../2026-12-08-e2e/`](../2026-12-08-e2e/README.md).
