# Testing

Three levels. Only the first runs by default; the other two need Fakturama 2.2.1 on screen and an explicit flag.

| Level | Command | Needs | What it proves |
|---|---|---|---|
| 1. Unit | `python -m pytest` | nothing (Windows for the OCR tests) | Extraction and consensus on the sample, validation, gates, fail-safes, and every ensure-step state transition on the in-memory Fakturama (`flow/fake.py`): fresh database, pre-populated database, crash at any point then re-run, two matching Debtors, a near-duplicate Debtor, two Orders with one Cust.Ref., wrong currency, unpaid order, PII masking |
| 2. Locator smoke | `python -m pytest --live` | Fakturama open with a New Order editor | `doctor` read-only: every locator in `fakturama/locators.py` that the screen can show resolves; version, dialogs, date format. Nothing is clicked or typed |
| 3. End to end | `python -m pytest --e2e` | Fakturama open, set to EUR, `FAKTURAMA_DATA` set | The sample image becomes a saved Order and a paid Invoice; a second run writes nothing |

`python -m order_bot doctor` is the same check as level 2, for a person.

## End-to-end procedure (level 3)

The bot writes real documents. Never leave test documents in a data folder someone uses.

1. **Back up** the data folder. Close Fakturama first (the embedded database holds a lock), then:
   ```powershell
   $stamp = Get-Date -Format yyyyMMdd-HHmmss
   Copy-Item -Recurse "$env:FAKTURAMA_DATA" "$env:FAKTURAMA_DATA-backups\$stamp"
   ```
   (`run --backup` also copies the data folder into the run folder, but a backup taken with Fakturama closed is the one to restore from.)
2. **Prepare** the database:
   - *clean*: a fresh data folder (Fakturama's first-start dialog, `docs/setup-windows.md` §3), currency set to EUR. Set `ORDER_BOT_E2E_DATABASE=clean`.
   - *pre-populated*: the clean folder after one successful run, so the Debtor, products, VAT and payment method exist. Set `ORDER_BOT_E2E_DATABASE=prepopulated`.
3. Start Fakturama, open it in front, nothing else on top, then `python -m order_bot run samples\00-sample-order-image.png`. Don't touch the mouse or keyboard while it runs: the guard stops the run if another window comes to the front (Alt+Tab included). Run it a second time on the same database: nothing may be written. Only three steps run again, and they only read (reopening the saved Order, the totals check, the final check); every other step must report `already_satisfied`.
4. **Check** by hand in Data › Documents: one Order and one Invoice with Cust.Ref. `WEB-2026-0714-A17`, total 678.30, the Invoice paid on 2026-07-18.
5. **Restore**: close Fakturama, delete the data folder, copy the backup back to its place.

Evidence of each run is in `runs/<run_id>/` (`summary.md`, `run.jsonl`, screenshots). The final clean run and re-run of 2026-12-08 are kept in `docs/evidence/2026-12-08-e2e/`.

`--e2e` runs steps 3 and the re-run from `tests/live/test_live_fakturama.py`; the restore stays manual. The kept evidence comes from the CLI command above, checked by hand.
