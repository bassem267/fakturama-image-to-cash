# Project status

_Last updated: 2026-12-23_

## What works
- **Image to validated order.** Windows OCR and RapidOCR in consensus, then format and arithmetic checks. The sample matches its hand-checked fixture, and the generated 15-line order matches the fixture generated with it.
- **The full flow on live Fakturama 2.2.1**, stages 1 to 5 of the brief: Order, Debtor, products, totals, Invoice and payment.
  - Sample order on a clean database: 13 of 13 steps. The re-run wrote nothing. [Evidence](../docs/evidence/2026-12-08-e2e/README.md)
  - 15-line order with a scrolling grid: 38 steps, 1 already satisfied. The re-run wrote nothing. [Evidence](../docs/evidence/long-order/README.md)
  - Sample order again on 2026-12-23, after the review fixes: 13 of 13 on a clean database, the re-run wrote nothing, `doctor` passes idle and with an Order open. Run once more that evening with the Invoice's copied fields checked (brief 5.1): 13 of 13, the re-run wrote nothing. [Evidence](../docs/evidence/2026-12-23-recheck/README.md)
- **Resuming after a crash** without duplicates. Unit-tested on the in-memory Fakturama.
- **Fail-safes:** `doctor` preflight, foreground and dialog guard, read-back, totals check, `STOP` file, `manual_review.json`.
- **Demo video:** [`docs/demo/demo.mp4`](../docs/demo/demo.mp4).
- **Tests:** 205 unit tests pass. 3 opt-in live tests are skipped by default.

## Known limits
- Two departures from the brief's clicks, both forced by Fakturama 2.2.1: D-018 and D-026 in [`docs/DECISIONS.md`](../docs/DECISIONS.md).
- Unpaid orders and an existing Debtor with a different delivery address are unit-tested, not run live.
- The Invoice's copied fields (brief 5.1) are confirmed when it is created; a saved Invoice found on a re-run is judged by its Documents row.
- OCR is tuned on one labelled layout.
- Claude vision is written but has not been run against the API.
- Tested on one machine: Windows 11, 200 % scaling, English UI.
- A live run needs the PC to itself. The guard stops it if another window comes to the front.

## Next steps
1. Run the unpaid order and the existing-Debtor-with-a-different-address variant live.
2. Collect order images in other layouts as fixtures.
3. Run the Claude vision path with a key.

The README's "If I had 3 more hours" has the longer list.
