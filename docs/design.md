# Design: Fakturama image-to-cash automation

Bassem Ismail, December 2026

## 1. Goal and shape
The bot takes one order image and produces one saved Order and one linked, correctly paid Invoice in Fakturama 2.2.1. It creates master data (Debtor, payment method, VAT, Product) only when the Order's own selectors can't find an exact match. Every step is checked before the next one starts. When something is ambiguous, the bot stops and says why. It never guesses.

The bot runs in three parts, in this order:

```
image -> 1. Extract -> order.json -> 2. Validate -> 3. Drive Fakturama (UIA) -> verified records + run log
           (2 free OCR engines,      (arithmetic,       (Order-first steps,
            Claude optional)          formats, rules)     read back after each write)
```

Extraction and validation finish before Fakturama is touched, so a bad read never reaches the app.

## 2. Reading the image
Every extractor fills the same typed (pydantic) model:
- the order date and external reference;
- company, contact, alias, e-mail and phone;
- billing and delivery address;
- payment method, paid status and payment date;
- for each item: SKU, description, quantity, unit, unit net, discount %, VAT % and line net;
- net, VAT and gross totals.

Values are captured as printed. Normalisation happens in code: dates to ISO, amounts to `Decimal`, "10%" to 10.

The extractor is chosen with `--extractor`. The default, consensus, runs two free OCR engines and compares them field by field:

- **Windows OCR.** It is built into Windows: no key, no cost, offline.
  - I find each value relative to the OCR box of its printed label (the nearest line below it whose x-range overlaps), so no pixel positions are stored.
  - I split the items table by its own vertical rule lines and name each column by its header. Then I re-read every cell alone at 3x scale. A whole-page read garbled 3 of the 16 item cells.
  - SKU letters that look like digits get a second read.
  - A header title it misreads is read again from its own cell.
  - A lone "1", which neither engine reads on its own, is read with a known word drawn in front of it.
  - On the sample, all 42 fields match the hand-checked fixture. On a synthetic 15-line order (`samples/01-long-order-image.png`) every field matches its fixture too.
- **RapidOCR.** A second, independent engine (PaddleOCR models on ONNX Runtime, CPU, free), read with the same anchors. On the sample the two engines agree on 39 fields. RapidOCR misses the 2 quantities, so those come from Windows OCR alone and are accepted because they pass their format check and the arithmetic.
- **Claude vision (optional).** It fills the same schema through structured output and is used when `ANTHROPIC_API_KEY` is set. It handles unseen layouts, photos and scans much better than label anchoring, but costs an API call and isn't deterministic.
- **Fixture.** The hand-checked extraction stored next to the image. Tests compare against it, and it can run the whole pipeline with no OCR or LLM.

**Validation.** The same checks run for every extractor, and any failure stops the run before Fakturama opens:
- each line: `qty x unit net x (1 - disc/100) = line net`;
- the lines sum to the net total;
- VAT by rate sums to the VAT total;
- net + VAT = gross;
- the dates parse;
- a payment date is present when the order is PAID;
- the payment method is one of the three the brief maps.

On the sample: 2 x 250.00 x 0.90 = 450.00 and 3 x 40.00 = 120.00, so net 570.00, VAT 108.30, gross 678.30.

**Consensus rules.** For each field:
1. If the readers agree, the value is accepted.
2. If they differ, I take the one value that passes the field's format check (SKU pattern, ISO country, ZIP, date, money).
3. Failing that, the majority, when there are 3 or more readers.
4. Failing that, the one combination that makes the order's arithmetic add up.

An unresolved critical field stops the run before Fakturama opens, with every reader's value in the report. Critical fields are the reference, SKU, quantity, price, VAT, totals, company and payment. A required field that nobody read stops it too. Claude joins as an extra vote when a key is set. That covers what the arithmetic can't catch: a misread SKU or name.

I considered a local vision model (Ollama) as another vote and dropped it. A reviewer can't be expected to run a 6 GB GPU model.

## 3. Finding the controls
Fakturama is an Eclipse RCP / SWT Java application. SWT wraps native Win32 controls, so most of them show up in the Windows UI Automation (UIA) tree. Java Access Bridge doesn't apply, because SWT isn't Swing. Before building, I probed the New Order editor and both selectors (dumps and screenshots in `docs/probe/`).

| Element | What UIA exposes | How the bot reaches it |
|---|---|---|
| Toolbar buttons, selector OK/Cancel, follow-up Invoice | Named `Button` with Invoke ("Create: New Order", "Save the current contents") | Name and control type, Invoke |
| Cust.Ref., Consultant, Total, VAT, Total Gross, Discount | Named `Edit` with Value | Name and control type |
| No., Date, the Net/Gross combo | `Edit` / `ComboBox` with an empty Name, right after a `Text` label | The label, then the next control of the expected type |
| Address and Items picker icons | Unnamed `Image`, no Invoke | The nth image after the label (Addresses: 1st of 2, Items: 1st of 4), clicked at the centre of its runtime rectangle |
| Items table; Select the address / Select a product lists | An opaque `Pane` (custom-drawn NatTable): no rows, cells, headers or grid pattern | OCR inside the pane's UIA rectangle; edited by keyboard |
| Selector search box | Unnamed `Edit` after "Search:" | Label-anchored |
| Dialogs | A child `Window` of the main window, not top-level | Searched under the main window |

AutomationIds are window handles that change every run, so I never use them as locators.

**The locator, strongest tier first:**
1. **UIA Name and control type**, inside a known ancestor (the active editor tab or dialog).
2. **Label-anchored:** find the `Text` label, then the next sibling of the expected type. This covers No., Date, the price-mode combo and the search boxes.
3. **Click at a runtime rectangle**, for elements with no pattern (the picker icons). The click point is the centre of the element's UIA rectangle, read just before the click.
4. **OCR inside a NatTable pane's UIA rectangle.** I need this to read selector rows: the exact-match and ambiguity rules in 2.3 and 3.3 compare the visible Company, First Name, Name, ZIP, City or SKU. I also need it to read item lines.
   - The pane is captured and its gridlines are found from pixels.
   - Each cell is OCR'd alone: padded, upscaled, and retried at several scales.
   - Columns are matched by their header text.
   - A cell is edited by clicking the centre of its box, typing, then Enter and Esc.
   - O/I versus 0/1 in codes is folded before comparing. A truncated cell ("...") matches by prefix only and is confirmed elsewhere.

Every click point comes from a UIA rectangle at run time, so window size, position and DPI don't matter. There are no stored coordinates.

**Fakturama quirks found while building against 2.2.1:**
- Fields ignore UIA Value writes, so I type into them.
- The date fields are CDateTime widgets, typed part by part.
- Select a product picks a lone search result by itself, so every pick is read back from the new line.
- The left panel's New product fails depending on which view is active, so I use the toolbar's (D-018).
- The Debtor editor fills its Payment list when it opens. If I create a payment method while it's open, I close the unsaved Debtor and open it again so the list shows the new method (D-026).
- The Items grid shows about 1.5 rows unless the editor is maximised. A long order is read view by view: the bot clicks the grid's own scrollbar (UIA Invoke is ignored there) and moves down by whole rows, because Page down moves by pixels and can leave a row cut off on every view.

**Waiting.** There are no fixed sleeps. Waits poll for a condition: an editor tab with the expected title exists, a dialog opens or closes, or a list shows the same rows on two reads in a row. That last one is the brief's "wait for the list to stabilise".

## 4. The Order-first flow as ensure-steps
Each step is "ensure X":
1. Check whether X already holds, read from the UI.
2. Act only if it doesn't.
3. Verify by reading back.

A failed check stops the run with a screenshot and the step name. Steps talk to a small `Driver` interface. One implementation drives the live app over UIA; the other is an in-memory Fakturama for tests.

| Stage | Key steps (brief section) | Verified by |
|---|---|---|
| Open Order | Toolbar Order; keep the proposed No.; set Date and Cust.Ref.; Net price mode, With VAT (1.3-1.7) | The values read back from the fields |
| Debtor | Existing-contact icon, search the company, exact match on Company, First Name, Name, ZIP and City, OK. No rows: create. More than one, or a conflict: stop (2.1-2.4) | The invoice and delivery addresses on the Order match the source |
| Create Debtor | New Contact and its fields. Main address with the Invoice role, plus a second address with the Delivery role when billing and delivery differ. Misc: alias, 0%, Net. Payment chosen inside the open Debtor; if the method is missing, check Data › terms of payment, create it there, and reopen the unsaved Debtor (D-026). Save once, then reselect from the Order (2.5-2.13) | The reselection works and the addresses match |
| Products, one per line | Product icon, exact SKU, OK. Otherwise check or create the VAT in Data › VATs (name, value, code S), then New product from the toolbar with gross = net x (1 + VAT/100), rounded to 2 places; save; reselect (3.1-3.12) | The added line's SKU is the one asked for |
| Line | Qty, U.Price, VAT, Discount (3.13-3.16) | Line price = qty x unit x (1 - disc) |
| Save Order | Totals equal the source; save once; Data › Documents shows one Order row (4.1-4.5) | The row's number, date, Cust.Ref., state and total |
| Invoice | Follow-up Invoice from the saved Order, not the toolbar. Check the copied fields and the payment method; if PAID, set paid, the date and the full total; save (4.6-5.4) | The Invoice row's state and total; the Order is still open |

**Exact matches are code, not judgement.** Strings are compared after trimming and Unicode normalisation, case-sensitive unless the brief says otherwise. The one tolerance is for codes read by OCR: O/0 and I/1 swaps, typographic dashes and stray spaces. It applies only when no other known SKU could match the same way. If two could, the run stops (D-027).

**Idempotency.** Cust.Ref. is the key. A re-run finds the saved Order with it and resumes. Steps that already hold are skipped, and master data is searched before it is created. Two Orders with the same Cust.Ref. stop the run for review.

## 5. Verification, fail-safes and evidence
- I read every write back from the UI and compare it after Fakturama's own formatting. A mismatch stops the run with the expected and actual values.
- Before Save, Fakturama's VAT and Total (and Net, when shown) must match the source within 0.01 and be in the order's currency.
  - A fresh install on an English (UK) Windows shows £, so the currency locale has to be set to Ireland (EUR) first.
  - The preflight check catches it.
- Before every step, a guard checks that Fakturama is the foreground window and no unexpected dialog is open. Every step has a timeout and bounded retries; saves are never retried.
- **Kill switch:** a `STOP` file in the run folder, or Ctrl+C, stops the run before the next step.
- **Modes:**
  - `--dry-run` runs only the read-only steps;
  - `--extract-only` never opens Fakturama;
  - `--backup` copies the data folder first.
- Any stop writes `manual_review.json` with the step, the reason, expected versus actual, and screenshots.
- The final check in Data › Documents compares the Order and Invoice rows with the source.
- Each run writes `runs/<run_id>/`:
  - `order.json`;
  - `run.jsonl`: one line per step with target, before, after, outcome, duration and screenshot, with personal data masked;
  - `summary.md`;
  - a screenshot after each step. These are also the evidence the brief asks for.

## 6. Tradeoffs and risks
| Choice | What I get | What it costs |
|---|---|---|
| UIA first, OCR only to read | Window size, position, DPI and theme don't matter | NatTable grids are opaque to UIA, so selector rows and item cells need OCR and the keyboard |
| Two free OCR engines in consensus, Claude optional, arithmetic always | Runs with no key and no cost; misreads are caught before the UI | Label anchoring is tied to labelled layouts; about 25 s per image on CPU |
| Stop on ambiguity | Master data is never corrupted | More manual stops on messy real data |
| Ensure-steps with read-back | A clear failure point, and runs resume | More code than a linear script |
| Python with `uiautomation` | The role asks for strong Python, and the UIA bindings are good | Windows only, but so is the app. C# with FlaUI was the alternative; it wouldn't change the NatTable problem |

**Gaps in the brief, and what I decided** (`docs/DECISIONS.md`):
- **Billing and delivery addresses differ:** the Main address takes the Invoice role, and a second address takes the Delivery role, with the company line as its additional name.
- **An existing Debtor has a different delivery address:** manual review. The bot never edits master data.
- **Customer ID:** Fakturama's proposed ID is kept; the image's CUST-1007 is only logged.

## 7. Built to run unattended
1. **A wrong entry is worse than none.** Ambiguity, disagreeing readers or a failed read-back stop the run with `manual_review.json`. Nothing is guessed.
2. **Steps are idempotent.** Re-running after a crash continues without duplicates.
3. **The UI will change.** Every target lives in one locator map, keyed by what it means. Before a run, `doctor` checks the version, the foreground window, dialogs, the currency, the date format and every locator. `run` refuses to start if any of them fail.
4. **Audit trail.** Every run has an id and one log line per step with before and after values. Personal data is masked in logs; full values are only in the run's extraction files. Each run also writes `summary.md`.
5. **Three test levels:**
   - unit tests: extraction, consensus, and the ensure-steps on the in-memory Fakturama;
   - a locator smoke test: `doctor` on the live app;
   - end to end, on clean and pre-populated data folders, with a backup before and a restore after.

**Not built on purpose:**
- a job queue and workers across machines;
- metrics and alerting;
- a review UI for `manual_review.json`;
- locator maps versioned per Fakturama release.
