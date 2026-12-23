"""The whole Order-first flow against the in-memory Fakturama: state transitions without the app."""
import json
from dataclasses import replace
from decimal import Decimal

import pytest

from order_bot.flow.driver import ContactRow, ProductRow, VatRow
from order_bot.flow.engine import Outcome, Runner
from order_bot.flow.ensure import build_steps
from order_bot.flow.fake import FakeDb, FakeFakturama, SimulatedCrash


def run(order, fake, tmp_path, name="run"):
    ctx = {"order": order, "driver": fake}
    result = Runner(tmp_path / name, retry_delay=0).run(build_steps(order), ctx)
    return result, ctx


def kinds(db):
    return sorted(d["kind"] for d in db.documents)


def test_fresh_database_creates_everything_once(sample_order, tmp_path):
    fake = FakeFakturama()
    result, ctx = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK, result.reason
    db = fake.db
    assert kinds(db) == ["Invoice", "Order"]
    order, invoice = sorted(db.documents, key=lambda d: d["kind"], reverse=True)
    assert order["total"] == invoice["total"] == Decimal("678.30")
    assert invoice["paid"] and str(invoice["paid_on"]) == "2026-07-18" and invoice["source_order"] == order["number"]
    assert order["price_mode"] == "Net" and order["cust_ref"] == "WEB-2026-0714-A17"
    assert len(db.contacts) == 1 and len(db.products) == 2 and db.payment_methods == ["Bank Transfer"]
    assert fake.calls["save"] == 2  # the Order once, the Invoice once
    assert (ctx["order_no"], ctx["invoice_no"]) == (order["number"], invoice["number"])


def test_second_run_changes_nothing(sample_order, tmp_path):
    db = FakeDb()
    run(sample_order, FakeFakturama(db), tmp_path, "first")
    fake = FakeFakturama(db)
    result, ctx = run(sample_order, fake, tmp_path, "second")
    assert result.outcome is Outcome.OK
    assert kinds(db) == ["Invoice", "Order"] and len(db.contacts) == 1 and len(db.products) == 2
    assert fake.calls.get("save", 0) == 0
    assert "ensure_order_saved" in ctx["_already_satisfied"] and "ensure_invoice_saved" in ctx["_already_satisfied"]


@pytest.mark.parametrize("crash", [("finish_contact", 1), ("create_product", 1), ("create_product", 2), ("save", 1),
                                   ("create_follow_up_invoice", 1), ("save", 2)])
def test_crash_anywhere_then_rerun_finishes_without_duplicates(sample_order, tmp_path, crash):
    db = FakeDb()
    with pytest.raises(SimulatedCrash):
        run(sample_order, FakeFakturama(db, crash_on=crash), tmp_path, "crashed")
    result, _ = run(sample_order, FakeFakturama(db), tmp_path, "rerun")  # new process: editor state is gone
    assert result.outcome is Outcome.OK, result.reason
    assert kinds(db) == ["Invoice", "Order"]
    assert len(db.contacts) == 1 and len(db.products) == 2


def test_prepopulated_database_reuses_master_data(sample_order, tmp_path):
    d = sample_order.debtor
    db = FakeDb(payment_methods=["Bank Transfer"])
    db.vats.append((VatRow("VAT 19%", Decimal(19)), "S"))
    db.contacts.append(ContactRow("7", d.company, d.first_name, d.last_name, d.billing, d.delivery))
    for item in sample_order.items:
        db.products.append(ProductRow(item.sku, item.description, item.product_gross_price, item.vat_pct))
    fake = FakeFakturama(db)
    result, ctx = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK
    assert len(db.contacts) == 1 and len(db.products) == 2 and "finish_contact" not in fake.calls
    assert "create_product" not in fake.calls and len(db.vats) == 2 and db.payment_methods == ["Bank Transfer"]


def test_two_exact_debtors_stop_for_review(sample_order, tmp_path):
    d = sample_order.debtor
    db = FakeDb()
    db.contacts += [ContactRow(i, d.company, d.first_name, d.last_name, d.billing, d.delivery) for i in ("1", "2")]
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.outcome is Outcome.MANUAL_REVIEW and result.stopped_at == "ensure_debtor_selected"
    assert "2 Debtors match exactly" in result.reason
    review = json.loads((tmp_path / "run" / "manual_review.json").read_text(encoding="utf-8"))
    assert review["details"]["contact_ids"] == ["1", "2"]


def test_existing_debtor_with_other_delivery_address_stops(sample_order, tmp_path):
    d = sample_order.debtor
    db = FakeDb()
    db.contacts.append(ContactRow("1", d.company, d.first_name, d.last_name, d.billing, d.billing))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_debtor_selected" and "D-004" in result.reason
    assert db.contacts[0].delivery == d.billing  # master data untouched


def test_similar_debtor_is_not_duplicated(sample_order, tmp_path):
    d = sample_order.debtor
    db = FakeDb()
    db.contacts.append(ContactRow("1", d.company, "Other", "Person", d.billing, d.delivery))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_debtor_selected" and "near-duplicate" in result.reason
    assert len(db.contacts) == 1


def test_two_orders_with_the_same_ref_stop(sample_order, tmp_path):
    db = FakeDb()
    run(sample_order, FakeFakturama(db), tmp_path, "first")
    db.documents.append({**db.documents[0], "number": "PO999999"})
    result, _ = run(sample_order, FakeFakturama(db), tmp_path, "second")
    assert result.stopped_at == "ensure_order_open" and "2 Orders" in result.reason


def test_wrong_currency_stops_before_save(sample_order, tmp_path):
    fake = FakeFakturama(currency_symbol="£")
    result, _ = run(sample_order, fake, tmp_path)
    assert result.stopped_at == "check_order_totals" and "save" not in fake.calls
    assert fake.db.documents == []


def test_unpaid_order_leaves_invoice_unpaid(sample_order, tmp_path):
    unpaid = sample_order.model_copy(update={"payment": sample_order.payment.model_copy(
        update={"status": "UNPAID", "paid_on": None})})
    fake = FakeFakturama()
    result, _ = run(unpaid, fake, tmp_path)
    assert result.outcome is Outcome.OK
    invoice = next(d for d in fake.db.documents if d["kind"] == "Invoice")
    assert not invoice["paid"] and invoice["paid_on"] is None


def test_audit_log_masks_pii(sample_order, tmp_path):
    from order_bot.audit import Masker

    runner = Runner(tmp_path / "run", retry_delay=0)
    runner.masker = Masker(sample_order)
    runner.log(event="note", text=f"{sample_order.debtor.email} {sample_order.debtor.phone} "
                                  f"{sample_order.debtor.billing.street}")
    runner.run(build_steps(sample_order), {"order": sample_order, "driver": FakeFakturama()})
    log = runner.log_path.read_text(encoding="utf-8")
    for secret in (sample_order.debtor.email, sample_order.debtor.phone, sample_order.debtor.billing.street):
        assert secret not in log
    assert "m***@example.test" in log and "**20" in log


def test_vat_with_conflicting_value_stops(sample_order, tmp_path):
    db = FakeDb()
    db.vats.append((VatRow("VAT 19%", Decimal(16)), "S"))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_product_1" and "value" in result.reason


def test_vat_with_other_code_stops(sample_order, tmp_path):
    db = FakeDb()
    db.vats.append((VatRow("VAT 19%", Decimal(19)), "AE"))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_product_1" and "code" in result.reason


def test_two_payment_methods_with_one_name_stop(sample_order, tmp_path):
    result, _ = run(sample_order, FakeFakturama(FakeDb(payment_methods=["Bank Transfer", "Bank Transfer"])), tmp_path)
    assert result.stopped_at == "ensure_debtor_selected" and "2 times" in result.reason


def test_payment_method_created_while_the_debtor_is_open(sample_order, tmp_path):
    """2.10: missing from the Debtor's Payment list → searched and created, then selected; the
    Debtor is saved once, after that."""
    fake = FakeFakturama()
    order_of_calls = []
    for name in ("start_contact", "payment_methods", "create_payment_method", "finish_contact"):
        orig = getattr(fake, name)
        setattr(fake, name, lambda *a, _o=orig, _n=name: (order_of_calls.append(_n), _o(*a))[1])
    result, _ = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK
    # the open Debtor's list doesn't show the new method (D-026): reopened once, saved once
    assert order_of_calls == ["start_contact", "payment_methods", "create_payment_method", "start_contact",
                              "finish_contact"]
    assert fake.calls["discard_contact"] == 1 and fake.calls["finish_contact"] == 1


def test_existing_payment_method_is_selected_not_created(sample_order, tmp_path):
    db = FakeDb(payment_methods=["Bank Transfer"])
    fake = FakeFakturama(db)
    result, _ = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK and db.payment_methods == ["Bank Transfer"]
    assert "discard_contact" not in fake.calls


def test_vat_is_only_checked_when_a_product_must_be_created(sample_order, tmp_path):
    """3.4: Data › VATs is opened only on the creation branch."""
    db = FakeDb()
    for item in sample_order.items:
        db.products.append(ProductRow(item.sku, item.description, item.product_gross_price, item.vat_pct))
    db.vats.append((VatRow("VAT 19%", Decimal(16)), "S"))  # would stop the run if it were checked
    fake = FakeFakturama(db)
    result, _ = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK and "create_product" not in fake.calls


def test_selector_auto_picking_another_product_stops(sample_order, tmp_path):
    """2.2.1 takes a lone search result at once: if that isn't the exact SKU, stop (Order unsaved)."""
    db = FakeDb()
    db.products.append(ProductRow("CHR-ERG-01X", "Other chair", Decimal("100.00"), Decimal(19)))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_product_1" and "CHR-ERG-01X" in result.reason
    assert not any(d["kind"] == "Order" for d in db.documents)


def test_vat_name_format():
    from order_bot.flow.ensure import vat_name

    assert vat_name(Decimal("19")) == "VAT 19%" and vat_name(Decimal("7.50")) == "VAT 7.5%"


def test_line_check_tolerates_ocr_letter_swaps_in_the_sku(sample_order, tmp_path):
    """A re-run reads the saved lines by OCR before any SKU is known to the driver ('CHR-ERG-OI'):
    the line still counts as there, so no second line is added (live re-run, 2026-12-08)."""
    from dataclasses import replace as dc_replace

    db = FakeDb()
    run(sample_order, FakeFakturama(db), tmp_path, "first")

    class OcrFake(FakeFakturama):
        def lines(self):
            return [dc_replace(ln, sku=ln.sku.replace("01", "OI")) for ln in super().lines()]

    fake = OcrFake(db)
    result, _ = run(sample_order, fake, tmp_path, "second")
    assert result.outcome is Outcome.OK, result.reason
    assert fake.calls.get("save", 0) == 0


def _with_skus(order, *skus):
    items = [it.model_copy(update={"sku": s}) for it, s in zip(order.items, skus)]
    return order.model_copy(update={"items": items})


def test_lookalike_sku_of_an_existing_product_stops(sample_order, tmp_path):
    """D-027: expected ABC-10, the selector's lone row is the existing ABC-1O. They are equal only up
    to O/0, and ABC-1O is a known product, so the tolerant match is ambiguous: stop, Order unsaved."""
    order = _with_skus(sample_order, "ABC-10", "MAT-DESK-02")
    db = FakeDb()
    db.products.append(ProductRow("ABC-1O", "Other chair", Decimal("100.00"), Decimal(19)))
    result, _ = run(order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_product_1"
    assert "ABC-1O" in result.reason and "look alike" in result.reason
    assert not any(d["kind"] == "Order" for d in db.documents)


def test_exact_sku_is_preferred_over_a_lookalike(sample_order, tmp_path):
    """Both ABC-10 and ABC-1O exist: the exact row is picked and the run goes through."""
    order = _with_skus(sample_order, "ABC-10", "MAT-DESK-02")
    db = FakeDb()
    db.products += [ProductRow("ABC-1O", "Other chair", Decimal("100.00"), Decimal(19)),
                    ProductRow("ABC-10", "Ergonomic chair", Decimal("297.50"), Decimal(19))]
    result, _ = run(order, FakeFakturama(db), tmp_path)
    assert result.outcome is Outcome.OK, result.reason
    order_doc = next(d for d in db.documents if d["kind"] == "Order")
    assert sorted(ln.sku for ln in order_doc["lines"]) == ["ABC-10", "MAT-DESK-02"]


def test_order_with_two_lookalike_skus_stops_instead_of_reusing_a_line(sample_order, tmp_path):
    """The order itself has ABC-10 and ABC-1O: the ABC-10 line must not count as ABC-1O's line."""
    order = _with_skus(sample_order, "ABC-10", "ABC-1O")
    result, _ = run(order, FakeFakturama(), tmp_path)
    assert result.stopped_at == "ensure_product_2" and "look alike" in result.reason


# --- 5.1: what the linked Invoice copied from the Order ------------------------------------------

class BadCopy(FakeFakturama):
    """A Fakturama whose follow-up Invoice differs from its Order in one way."""

    def __init__(self, change, **kw):
        super().__init__(**kw)
        self.change = change

    def create_follow_up_invoice(self) -> str:
        number = super().create_follow_up_invoice()
        self.change(self)
        return number


def _other_delivery(fake):
    c = fake.selected_contact()
    elsewhere = c.billing.model_copy(update={"street": "Hafenstrasse 1", "city": "Hamburg", "zip": "20095"})
    fake.db.contacts[0] = replace(c, delivery=elsewhere)


def test_the_invoice_copy_is_confirmed_once_before_the_payment(sample_order, tmp_path):
    fake = FakeFakturama()
    result, ctx = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.OK and ctx["invoice_copy_checked"]
    assert fake.calls["invoice_header"] == 1  # the check and the verify of the step share one reading
    step = next(e for e in map(json.loads, (tmp_path / "run" / "run.jsonl").read_text(encoding="utf-8").splitlines())
                if e.get("step") == "ensure_invoice_payment")
    assert step["after"]["order_date"] == "2026-07-14" and step["after"]["lines"] == 2  # what was read is logged
    assert sample_order.debtor.billing.street not in json.dumps(step)


@pytest.mark.parametrize("change, says", [
    (lambda f: f.ed.update(date=f.ed["date"].replace(day=15)), "Order Date is 2026-07-15"),
    (lambda f: f.ed.update(price_mode="Gross"), "price mode is 'Gross'"),
    (lambda f: f.ed.update(vat="Without VAT"), "VAT is 'Without VAT'"),
    (lambda f: f.ed["lines"].pop(), "1 item line(s), the order has 2"),
    (lambda f: f.ed["lines"].__setitem__(0, replace(f.ed["lines"][0], quantity=Decimal(3))), "Qty. is 3"),
    (_other_delivery, "the Delivery address differs"),
])
def test_an_invoice_that_differs_from_the_order_stops_unsaved(sample_order, tmp_path, change, says):
    fake = BadCopy(change)
    result, _ = run(sample_order, fake, tmp_path)
    assert result.outcome is Outcome.MANUAL_REVIEW and result.stopped_at == "ensure_invoice_payment"
    assert "5.1" in result.reason
    review = json.loads((tmp_path / "run" / "manual_review.json").read_text(encoding="utf-8"))
    assert any(says in p for p in review["details"]["problems"]), review["details"]["problems"]
    assert kinds(fake.db) == ["Order"] and fake.calls["save"] == 1  # the Invoice was never saved
    assert fake.payment().paid is False  # and its payment never touched


def test_an_invoice_with_another_cust_ref_is_not_taken_as_the_follow_up(sample_order, tmp_path):
    fake = BadCopy(lambda f: f.ed.update(cust_ref="WEB-2026-0714-A18"))
    result, _ = run(sample_order, fake, tmp_path)
    assert result.stopped_at == "ensure_invoice_linked" and kinds(fake.db) == ["Order"]


def test_the_copy_is_checked_even_when_the_payment_is_already_as_wanted(sample_order, tmp_path):
    from order_bot.flow.engine import ManualReview
    from order_bot.flow.ensure import payment_ok

    unpaid = sample_order.model_copy(update={"payment": sample_order.payment.model_copy(
        update={"status": "UNPAID", "paid_on": None})})
    db = FakeDb()
    run(unpaid, FakeFakturama(db), tmp_path)
    fake = FakeFakturama(db)
    invoice = next(d for d in db.documents if d["kind"] == "Invoice")
    fake.open_document(invoice["number"])  # method set, not paid: exactly what the order wants
    fake.ed["cust_ref"] = "SOMETHING-ELSE"
    with pytest.raises(ManualReview, match="5.1"):
        payment_ok({"order": unpaid, "driver": fake})


def test_a_second_run_judges_the_saved_invoice_by_its_documents_row(sample_order, tmp_path):
    db = FakeDb()
    run(sample_order, FakeFakturama(db), tmp_path, "first")
    fake = FakeFakturama(db)
    result, _ = run(sample_order, fake, tmp_path, "second")
    assert result.outcome is Outcome.OK and "invoice_header" not in fake.calls  # 5.6: not reopened


def test_invoice_copy_problems_reports_everything_at_once(sample_order, tmp_path):
    from order_bot.flow.ensure import invoice_copy_problems

    fake = BadCopy(lambda f: f.ed.update(cust_ref="X", price_mode="Gross"))
    run(sample_order, fake, tmp_path)
    problems = invoice_copy_problems({"order": sample_order, "driver": fake})
    assert len(problems) == 2 and not any(sample_order.debtor.billing.street in p for p in problems)
