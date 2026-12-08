"""The whole Order-first flow against the in-memory Fakturama: state transitions without the app."""
import json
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


@pytest.mark.parametrize("crash", [("create_contact", 1), ("create_product", 2), ("save", 1),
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
    assert len(db.contacts) == 1 and len(db.products) == 2 and "create_contact" not in fake.calls
    assert {"ensure_payment_method", "ensure_product_1", "ensure_product_2", "ensure_vat_19"} <= set(ctx["_already_satisfied"])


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
    assert result.stopped_at == "ensure_vat_19" and "value" in result.reason


def test_vat_with_other_code_stops(sample_order, tmp_path):
    db = FakeDb()
    db.vats.append((VatRow("VAT 19%", Decimal(19)), "AE"))
    result, _ = run(sample_order, FakeFakturama(db), tmp_path)
    assert result.stopped_at == "ensure_vat_19" and "code" in result.reason


def test_two_payment_methods_with_one_name_stop(sample_order, tmp_path):
    result, _ = run(sample_order, FakeFakturama(FakeDb(payment_methods=["Bank Transfer", "Bank Transfer"])), tmp_path)
    assert result.stopped_at == "ensure_payment_method"


def test_vat_name_format():
    from order_bot.flow.ensure import vat_name

    assert vat_name(Decimal("19")) == "VAT 19%" and vat_name(Decimal("7.50")) == "VAT 7.5%"
