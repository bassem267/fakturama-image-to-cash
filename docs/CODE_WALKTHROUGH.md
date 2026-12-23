# Code walkthrough

This is how the code fits together, in the order one run goes through it. Function names are followed by their line number.

## 1. One run, end to end

`python -m order_bot run samples\00-sample-order-image.png`

1. **CLI.** `cli.main` (`src/order_bot/cli.py:210`) loads `.env` if there is one and dispatches to `cmd_run` (`cli.py:110`). The run gets an id and a folder, `runs/<run_id>/`.
2. **Extraction.** `extract.extract_full` (`extract/__init__.py:94`) picks the extractor. The default `auto` is `consensus`, which goes to `run_consensus` (`extract/__init__.py:51`).
   - Windows OCR and RapidOCR each read the image through `ocr_extract.read_fields` (`extract/ocr_extract.py:317`). Each produces a flat map of field paths, such as `items.0.sku`, to raw text.
   - Claude adds a third reading if `ANTHROPIC_API_KEY` is set.
3. **Consensus.** `consensus.combine` (`extract/consensus.py:192`) runs `decide` (`consensus.py:107`) per field:
   - agreement first;
   - then the format gate (`gates.check`, `extract/gates.py:67`);
   - then a majority, when there are 3 or more readers;
   - then `_arithmetic` (`consensus.py:149`), which tries the combinations of disputed values and keeps the one that makes the order add up.
   - Anything still unsettled that is critical (`gates.is_critical`, `gates.py:38`) raises `NeedsReview`.
4. **Normalise and validate.** The agreed text becomes a typed `Order` (`models.py`, pydantic, `Decimal` money). `validate.validate` (`extract/validate.py:28`) checks every line net, the net/VAT/gross totals and the payment date rule. The payment method is limited to the brief's three by the model itself. Any issue stops the run with exit code 2, before Fakturama is touched.
5. **Preflight.** `doctor.run_checks` (`fakturama/doctor.py:160`) runs before Fakturama is touched. If a check fails, the run exits with code 4.
   - Fakturama is running. A version other than 2.2.1 is a warning, not a stop (the version is read from its plugin folder, because the exe has no version resource).
   - It is brought to the front (`locator.bring_to_front`, D-028) and no stray dialog is open.
   - When a document editor is open, the currency is EUR and the date format is known. On a fresh start both are skipped, and a wrong currency is caught at the totals check, before the Order is saved.
   - `python -m order_bot doctor` adds the locator pass: every entry in `locators.py` that the current screen can show must resolve. `screens_shown` (`fakturama/doctor.py:77`) decides that from the document in front: an Order or an Invoice.
6. **Ensure-steps.** `ensure.build_steps` (`flow/ensure.py:450`) turns the order into a list of `Step`s:
   - order open, header;
   - Debtor;
   - per item, a product step and a line step;
   - totals, save, invoice, payment, invoice save;
   - final check.
   
   `engine.Runner.run` (`flow/engine.py:171`) runs them.
7. **Each step.** `Runner._run_step` (`engine.py:235`):
   1. calls the guard (Fakturama in front, no unexpected dialog);
   2. calls `ok(ctx)`; if it's already true, it logs `already_satisfied` and moves on;
   3. otherwise calls `act(ctx)`, then `ok(ctx)` again to verify.
   
   Retries are bounded, and a step that clicks Save has `retries=0`. A `ManualReview` raised anywhere stops the run. That writes `manual_review.json` and gives exit code 3.
8. **Audit.** Every step writes one line to `run.jsonl` (`Runner.log`, `engine.py:143`): target, before, after, outcome, duration and screenshot. E-mail, phone and street are masked by `audit.Masker` (`audit.py:50`). At the end, `audit.write_summary` (`audit.py:78`) writes `summary.md`.

## 2. Module by module

### `extract/ocr_extract.py`: reading an image by its labels
- **Purpose:** turn OCR lines into field values without storing any pixel positions.
- **Key functions:**
  - `find_label` (`:69`) and `lines_below` (`:80`): a value is the nearest line under its label whose x-range overlaps the label's.
  - `address_lines` (`:100`): the 4-line address block.
  - `read_items` (`:266`): the items table.
    - It finds the header row; any correctly read title is enough.
    - It splits the columns by the table's own vertical rules (`vertical_rules` `:139`, `table_columns` `:167`).
    - It re-reads each cell alone at 3x (`read_cell` `:207`).
  - `fix_identifier` (`:243`): re-reads SKU segments with O/0 or I/1.
  - `read_header_cell` (`:158`): re-reads a misread header title, inverted, from its own cell.
  - `read_cell_with_prefix` (`:217`): the last try for a lone "1".
- **Design choice:** label anchoring, not template coordinates. It survives a shifted or rescaled layout.
- **Rejected:** a fixed template (it breaks on any shift), and whole-page OCR alone (it lost 3 of 16 item cells).

### `extract/consensus.py` and `gates.py`: two readers, one answer
- **Purpose:** never trust one OCR engine.
- **Design choice:** a field is accepted only by agreement, by a format gate, by majority or by arithmetic. Otherwise it goes to review.
- **Rejected:** a local vision model as a third vote. Reviewers can't be expected to have a 6 GB GPU model (D-011).

### `fakturama/locator.py` and `locators.py`: finding controls
- `locators.py` maps semantic names (`editor.cust_ref`, `dialog.select_product`, `toolbar.new_product`) to a strategy. `resolve` (`locators.py:189`) applies the strategy under a root node.
- **Strategies in `locator.py`:**
  - `by_name` (`:61`): Name and control type.
  - `by_label` (`:69`): the next control of a type after a `Text` label.
  - `nth_image_after_label` (`:91`): the picker icons.
  - `nth_after_label` (`:325`).
  - `rect_click` (`:230`): clicks the centre of the element's UIA rectangle, read just before the click.
- **Typing:** `type_text` (`:272`) and `paste_text` (`:442`), because Fakturama ignores UIA Value writes. `type_date` (`:360`) handles the CDateTime fields part by part.
- **Design choice:** one map of every control the bot looks up, checked by `doctor`. A UI change is a one-line fix there.
- **Rejected:** AutomationIds (they are window handles that change every run; the scrollbar's fixed part ids are the one exception) and stored coordinates.

### `fakturama/grid.py`: reading NatTable grids
- **Purpose:** UIA sees the Items grid and both selector lists as an empty pane, so they are read from pixels inside the pane's UIA rectangle.
- **Key functions:**
  - `capture` (`:272`).
  - `find_lines` (`:94`): finds gridlines from pixel rows and columns that are mostly dark. It ignores the inside of a selected row's fill, including a fill that covers only part of the width.
  - `read_grid` (`:287`): OCRs each cell alone and matches columns by header (`match_columns` `:142`).
  - `read_stable` (`:319`): the same rows on two reads in a row.
  - `read_all` (`:407`) and `scroll_to` (`:429`): scroll long grids by whole rows with the pane's own scrollbar (D-025).
- **Design choice:** OCR is only for reading. Clicks still come from the cell boxes, which come from the pane's UIA rectangle.

### `fakturama/driver.py`: `LiveDriver`
- **Purpose:** the `Driver` protocol (`flow/driver.py`) over the real app. The flow code never touches UIA directly.
- **Documents and the header:** `documents` (`:139`) searches Data › Documents by Cust.Ref.; `open_new_order` (`:246`); `set_header` (`:268`).
- **Debtor:**
  - `find_contacts` (`:395`);
  - `start_contact` (`:402`), `contact_payment_methods` (`:433`), `discard_contact` (`:437`), `finish_contact` (`:464`).
- **Master data:** `create_payment_method` (`:634`), `vat_code` (`:657`), `create_vat` (`:672`), `create_product` (`:689`), which uses the toolbar button (D-018).
- **Lines:** `select_product` (`:783`), `lines` (`:746`), `set_line` (`:764`).
- **Totals, the linked Invoice and payment:** `totals` (`:822`), `invoice_header` (`:827`), `payment` (`:840`), `set_payment` (`:858`).
- `save` (`:287`) clicks Save once and waits for the editor tab to take the document's number as its title ("New Order" becomes "PO000001"), which only happens once it is saved.

### `flow/ensure.py`: the brief as ensure-steps
- **Purpose:** each brief stage as `ok` (is it already done?) and `act` (do it).
- **Debtor:** `ensure_debtor_selected` (`:131`) and `create_debtor` (`:156`).
- **Product and line:** `ensure_product` (`:239`) and `ensure_line` (`:263`).
- **Order and invoice:** `check_totals` (`:288`), `ensure_invoice` (`:318`), `invoice_copy_problems` (`:339`) for the brief's 5.1, `ensure_payment` (`:413`), `final_check` (`:428`).
- **Design choice:** the steps run against an interface, so they are unit-tested on `flow/fake.py`, an in-memory Fakturama. That fake can also simulate a crash at any call.

### `fakturama/safety.py`, `doctor.py`, `audit.py`
- `same_value` (`safety.py:48`): compares a read-back with what was written, after Fakturama's formatting. `LiveDriver._type` (`driver.py:477`) and `_combo` (`driver.py:486`) call it after every typed field and dropdown.
- `totals_mismatches` (`safety.py:62`): the totals check before Save, called from `check_totals` (`ensure.py:288`).
- `make_guard` (`safety.py:86`): the foreground/dialog guard before each step.
- `backup_data_folder` (`safety.py:113`): the `--backup` copy. It refuses a folder that contains the run folder.

## 3. The tricky parts

**NatTable grids.**
- UIA exposes no rows or cells. I capture the pane's rectangle, find the gridlines from pixels, OCR every cell alone, and match columns by header text.
- A selected row is a dark fill, so the gaps between its white letters can look like lines. That fill is masked: across the full width when the row is selected all the way, and only where it is when the row is selected only as wide as its columns.
- Items further down are reached with the grid's own scrollbar, clicked at its UIA rectangle because it ignores Invoke. The bot goes to the top with Page up, then moves down with Line down, (rows shown - 1) clicks at a time. Page down isn't used: it moves by pixels, and live it left line 8 of 15 cut off on both views.
- A row cut off by the header or the pane's edge is marked `clipped` and skipped while scrolling; overlapping views are merged.

**Label-anchored locators.** No., Date and the Net/Gross combo have empty Names. The `Text` label before each one is stable, so I find the label and take the next control of the expected type.

**Idempotency.**
- Every step checks before it acts, and Cust.Ref. is the key.
- A re-run finds the saved Order in Data › Documents and opens it. Steps that already hold are skipped.
- The tests kill the fake at several points (`tests/test_ensure.py`, crash parameters) and check that a re-run finishes without duplicates.
- Live: the re-run of the sample did 3 read-only steps and wrote nothing.

**O/0 and I/1 in SKUs (D-027).**
- OCR reads `CHR-ERG-01` as `CHR-ERG-OI` now and then, and once read `PLT-ART-14` as `PLT—ART— 14`.
- `codes.fold_ocr` (`codes.py:14`) normalises dashes, spaces, O/0 and I/1 before comparing.
- `ensure.sku_matches` (`ensure.py:214`) accepts an exact match first. It accepts a folded match only if no other known SKU folds to the same thing. If two could, the run stops for review.

**Read-back.** Every typed value is read back and compared after Fakturama's formatting: "250" is shown as "€250.00", and "10" as "-10.00 %". A mismatch stops the run with the expected and actual values.

**Debtor reopen (D-026).**
- The Debtor editor fills its Payment list when it opens. If the payment method has to be created first, the open Debtor won't show it.
- `create_debtor` creates the method in terms of payment. Then it closes the unsaved Debtor through the Save Parts dialog, unticked so nothing is saved, and opens New Contact again.
- The Debtor is still saved once.

**Toolbar New product (D-018).** The left panel's New product fails with a callEditor error, depending on which view is active. The toolbar's Product button opens the same editor every time. The blocker screenshot is in `docs/evidence/blockers/`.

## 4. Running and debugging each piece

| What | Command |
|---|---|
| All unit tests | `python -m pytest` |
| Read an image only | `python -m order_bot extract samples\00-sample-order-image.png --report report.json` |
| One OCR engine | `--extractor ocr` (Windows) or `--extractor rapid` |
| The flow without the app | `python -m order_bot run samples\00-sample-order-image.png --simulate` |
| Is Fakturama ready? | `python -m order_bot doctor` |
| Read-only against the app | `run ... --dry-run` |
| A full run with a safety copy | `run ... --backup` |
| Stop a run | create `runs\<run_id>\STOP`, or Ctrl+C |

**After a stop:**
- `runs/<run_id>/manual_review.json` has the step, the reason and expected versus actual.
- `run.jsonl` has one line per step.
- The `NN-step-STOPPED.png` screenshot shows the screen at that moment.
