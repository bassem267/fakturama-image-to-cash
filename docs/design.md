# Design: Fakturama image-to-cash automation

Bassem Ismail, December 2026

I wrote this before building and revised it afterwards with what the live app taught me. The first commit has the original.

## 1. Goal and shape
The bot takes one order image and produces one saved Order and one linked, correctly paid Invoice in Fakturama 2.2.1. It creates master data (Debtor, payment method, VAT, Product) only when the Order's own selectors can't find an exact match. Every step is checked before the next one starts. When something that matters is ambiguous, the bot stops and says why.

```
image -> 1. Extract -> order.json -> 2. Validate -> 3. Drive Fakturama (UIA) -> verified records + run log
           (2 free OCR engines,      (arithmetic,       (Order-first steps,
            Claude optional)          formats, rules)     read back after each write)
```

Extraction and validation finish before Fakturama is touched, so a bad read never reaches the app.

## 2. Reading the image
Every extractor fills the same typed model: the order's date and reference; the Debtor's company, contact, alias, e-mail, phone and two addresses; the payment method, status and date; each item's SKU, description, quantity, unit net, discount, VAT and line net; and the three totals. Values are captured as printed and normalised in code.

The default extractor is a consensus of two free OCR engines, compared field by field:

- **Windows OCR.** Built into Windows: no key, no cost, offline. Each value is found relative to the OCR box of its printed label, so no pixel positions are stored. Every cell of the items table is read again alone at 3x, because a whole-page read garbled 3 of the 16 item cells. On the sample, the result equals the hand-checked fixture.
- **RapidOCR.** A second, independent engine (PaddleOCR models on ONNX Runtime, CPU, free), read with the same anchors. On the sample the two agree on 39 of the 41 printed fields. RapidOCR misses the 2 quantities, which are accepted from Windows OCR alone because they pass their format check and the arithmetic.
- **Claude vision (optional).** It fills the same schema and joins as a third vote when `ANTHROPIC_API_KEY` is set. It should handle unseen layouts and photos better than label anchoring, but it costs an API call and isn't deterministic.

**Consensus rules,** per field:
1. If the readers agree, the value is accepted.
2. If they differ, I take the one value that passes the field's format check (SKU pattern, ZIP, date, money, a country name).
3. Failing that, the majority, when there are 3 or more readers.
4. Failing that, the one combination that makes the order's arithmetic add up.

An unresolved critical field stops the run before Fakturama opens, with every reader's value in the report. Critical fields are the ones the brief matches exactly or computes with: the reference, both dates, company, contact name, ZIP and city, the payment method and status, the totals, and each line's SKU, quantity, price, discount, VAT and line net. A disputed non-critical field, such as a street or a phone number, keeps Windows OCR's reading and is flagged in the report. Two engines can still agree on the same wrong character in a name, which arithmetic can't check. That is what the third vote is for.

**Validation.** The same checks run for every extractor, and any failure stops the run: each line is `qty x unit net x (1 - disc/100) = line net`; the lines sum to the net total; VAT by rate sums to the VAT total; net + VAT = gross; the dates parse; and a payment date is present when the order is PAID. The typed model itself accepts only the three payment methods the brief maps.

## 3. Finding the controls
Fakturama is an Eclipse RCP / SWT Java application. SWT wraps native Win32 controls, so most of them show up in the Windows UI Automation (UIA) tree. Before building, I probed the New Order editor and both selectors (`docs/probe/`).

| Element | What UIA exposes | How the bot reaches it |
|---|---|---|
| Toolbar buttons, selector OK/Cancel, follow-up Invoice | Named `Button` with Invoke | Name and control type, Invoke |
| Cust.Ref., Total, VAT, Discount | Named `Edit` with Value | Name and control type |
| No., Date, the Net/Gross combo | `Edit` / `ComboBox` with an empty Name, right after a `Text` label | The label, then the next control of the expected type |
| Address and Items picker icons | Unnamed `Image`, no Invoke | The nth image after the label, clicked at the centre of its runtime rectangle |
| Items table and both selector lists | An opaque `Pane` (custom-drawn NatTable): no rows, cells or headers | OCR inside the pane's UIA rectangle; edited by keyboard |
| Dialogs | A child `Window` of the main window | Searched under the main window |

The controls' AutomationIds are window handles that change every run, so I never use them. The one exception is the scrollbar's parts, whose ids are fixed by Win32.

**The locator, strongest tier first:**
1. **UIA Name and control type**, inside a known ancestor.
2. **Label-anchored:** the `Text` label, then the next sibling of the expected type.
3. **Click at a runtime rectangle**, for elements with no pattern. The click point is the centre of the element's UIA rectangle, read just before the click.
4. **OCR inside a NatTable pane's UIA rectangle.** The brief's exact-match rules compare visible row text, so the rows have to be read: gridlines are found from pixels, each cell is OCR'd alone, and columns are matched by header text. A cell is edited by clicking the centre of its box and typing.

Every click point comes from a UIA rectangle at run time, so window size, position and DPI don't matter. No screen coordinates are stored.

**Fakturama quirks found while building against 2.2.1:**
- Fields ignore UIA Value writes, so I type into them.
- Select a product picks a lone search result by itself, so every pick is read back from the new line.
- The left panel's New product fails depending on which view is active, so I use the toolbar's (D-018).
- The Debtor editor fills its Payment list when it opens. If I create a payment method while it's open, I close the unsaved Debtor and open it again (D-026).

**Waiting.** Waits for the app's state poll a condition: an editor tab with the expected title exists, a dialog opens or closes, or a list shows the same rows on two reads in a row (the brief's "wait for the list to stabilise"). A few short fixed pauses of up to a second remain where SWT gives nothing to poll, such as after a tree click or a scrollbar click.

## 4. The Order-first flow as ensure-steps
Each step is "ensure X": check whether X already holds, act only if it doesn't, then verify by reading back. A failed check stops the run with a screenshot and the step name. Steps talk to a small `Driver` interface. One implementation drives the live app over UIA; the other is an in-memory Fakturama for tests.

| Stage | Key steps (brief section) | Verified by |
|---|---|---|
| Open Order | Toolbar Order; keep the proposed No.; set Date and Cust.Ref.; Net price mode (1.3-1.7) | The values read back from the fields |
| Debtor | Existing-contact icon, search the company, exact match on Company, First Name, Name, ZIP and City. No rows: create. More than one, or a conflict: stop (2.1-2.4) | The addresses on the Order match the source |
| Create Debtor | New Contact and its fields. Main address with the Invoice role, plus a second address with the Delivery role when they differ. If the payment method is missing, create it in Data › terms of payment and reopen the unsaved Debtor (D-026). Save once, then reselect from the Order (2.5-2.13) | The reselection works and the addresses match |
| Products, one per line | Product icon, exact SKU. Otherwise check or create the VAT (name, value, code S), then New product with gross = net x (1 + VAT/100), rounded to 2 places; save; reselect (3.1-3.12) | The added line's SKU is the one asked for |
| Line | Qty, U.Price, VAT, Discount (3.13-3.16) | Line price = qty x unit x (1 - disc) |
| Save Order | Totals equal the source; save once; Data › Documents shows one Order row (4.1-4.5) | One Order row with this Cust.Ref. and the source total |
| Invoice | Follow-up Invoice from the saved Order, not the toolbar. Confirm what it copied: Cust.Ref., Order Date, price mode, VAT, both addresses, lines and totals. If PAID, set paid, the date and the full total; save (4.6-5.4) | The copied fields equal the source; one Invoice row with the source total and paid state, and still one Order row |

**Exact matches are code, not judgement.** The Debtor match compares Company, First Name, Name, ZIP and City as extracted. Addresses are compared ignoring case and repeated spaces. Codes read by OCR get one tolerance: O/0 and I/1 swaps, typographic dashes and stray spaces. For a SKU it applies only when no other known SKU could match the same way; if two could, the run stops (D-027).

**Idempotency.** Cust.Ref. is the key. A re-run finds the saved Order with it and resumes. Steps that already hold are skipped, and master data is searched before it is created. Two Orders with the same Cust.Ref. stop the run.

## 5. Verification, fail-safes and evidence
- Every write is read back and compared after Fakturama's own formatting: typed fields and dropdowns at once, grid cells and the payment fields in the step's verify. A mismatch stops the run with the expected and actual values.
- Before Save, Fakturama's VAT and Total must match the source within 0.01 and be in the order's currency.
- `doctor` checks the foreground window, open dialogs, the currency and date format when a document is open, and every locator the current screen can show. It warns when Fakturama isn't version 2.2.1. `run` repeats the quick checks, without the locator pass, and refuses to start if one fails.
- Before every step, a guard checks that Fakturama is the foreground window with no unexpected dialog. Retries are bounded, a step that overruns its time limit counts as failed, and saves are never retried.
- A `STOP` file in the run folder, or Ctrl+C, stops the run before the next step. `--dry-run` runs only the read-only steps, and `--backup` copies the data folder first.
- Any stop writes `manual_review.json` with the step, the reason, expected versus actual, and screenshots.
- Each run writes `runs/<run_id>/`: `order.json`, a `run.jsonl` with one line per step (personal data masked), `summary.md` and a screenshot after each step that acted. These are also the evidence the brief asks for.

## 6. Tradeoffs and risks
| Choice | What I get | What it costs |
|---|---|---|
| UIA first, OCR only to read | Window size, position, DPI and theme don't matter | NatTable grids are opaque to UIA, so rows and cells need OCR and the keyboard |
| Two free OCR engines, Claude optional, arithmetic always | Runs with no key and no cost; misreads are caught before the UI | Label anchoring is tied to labelled layouts; about 14 s per image on CPU |
| Stop on ambiguity | Master data is never corrupted | More manual stops on messy real data |
| Python with `uiautomation` | The role asks for strong Python, and the UIA bindings are good | Windows only, but so is the app |

**Gaps in the brief, and what I decided** (`docs/DECISIONS.md`):
- **Billing and delivery addresses differ:** the Main address takes the Invoice role, and a second address takes the Delivery role.
- **An existing Debtor has a different delivery address:** manual review. The bot never edits master data.
- **Customer ID:** Fakturama's proposed ID is kept; the image's CUST-1007 is only logged.

**Not built on purpose:** a job queue and workers across machines, metrics and alerting, a review screen for `manual_review.json`, and locator maps versioned per Fakturama release.
