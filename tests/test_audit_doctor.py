import re
from datetime import datetime
from typing import get_args

from order_bot.audit import Masker, mask_email, mask_phone, mask_street, new_run_id, write_summary
from order_bot.fakturama import doctor
from order_bot.fakturama.locators import LOCATORS, Screen, Strategy, resolve
from order_bot.flow.engine import Outcome, RunResult


def test_run_id_is_sortable_and_unique():
    a, b = new_run_id(datetime(2026, 12, 8, 17, 3, 32)), new_run_id(datetime(2026, 12, 8, 17, 3, 32))
    assert all(re.fullmatch(r"20261208-170332-[0-9a-f]{4}", x) for x in (a, b))


def test_masking():
    assert mask_email("write to marta.klein@example.test now") == "write to m***@example.test now"
    assert mask_phone("+49 30 5550 1420") == "+**********20"
    assert mask_phone("order 2026-07-14, total 678.30, PO000001") == "order 2026-07-14, total 678.30, PO000001"
    assert mask_street("Friedrichstrasse 88") == "Fr***************88"


def test_masker_walks_nested_values(sample_order):
    m = Masker(sample_order)
    out = m({"a": [sample_order.debtor.billing.street], "b": 3})
    assert sample_order.debtor.billing.street not in str(out) and out["b"] == 3


def test_summary(tmp_path, sample_order):
    result = RunResult(Outcome.OK, steps_done=["ensure_order_open"])
    path = write_summary(tmp_path, result, sample_order, {"order_no": "PO000001", "_already_satisfied": ["x"]},
                         "consensus")
    text = path.read_text(encoding="utf-8")
    assert "PO000001" in text and "WEB-2026-0714-A17" in text and "Already satisfied" in text


def test_doctor_version_currency_date():
    assert doctor.plugin_version(["x.jar", "com.sebulli.fakturama.rcp_2.2.1.202611170817.jar"]) == "2.2.1.202611170817"
    assert doctor.version_ok("2.2.1.202611170817")
    assert doctor.version_ok("2.2.1.0") and not doctor.version_ok("2.1.0.0") and not doctor.version_ok(None)
    assert doctor.currency_check("€678.30").status == "OK"
    bad = doctor.currency_check("£0.00")
    assert bad.status == "FAIL" and "£" in bad.detail and "EUR" in bad.detail
    assert doctor.currency_check(None).status == "SKIP"
    assert doctor.date_format("8 Dec 2026") == "%d %b %Y" and doctor.date_format("someday") is None


def test_doctor_report_counts_failures():
    checks = [doctor.Check("a", "OK"), doctor.Check("b", "FAIL", "fix it")]
    assert "1 problem(s)" in doctor.report(checks) and doctor.failed(checks) == [checks[1]]


def test_locator_map_resolves_on_a_fake_editor(fake_tree_editor):
    for key in ("toolbar.new_order", "toolbar.save", "editor.number", "editor.date", "editor.cust_ref",
                "editor.price_mode", "editor.addresses_picker", "editor.items_picker"):
        assert resolve(fake_tree_editor, key) is not None, key


def test_every_locator_has_a_known_strategy_and_screen():
    for key, loc in LOCATORS.items():
        assert loc.strategy in get_args(Strategy), key
        assert loc.screen in get_args(Screen), key


def test_dialogs_fakturama_raises_by_itself_are_not_expected_at_rest():
    """doctor resolves every "main" locator on an idle Fakturama, so a dialog that only appears
    mid-flow must not be one of them: it would fail the check on a healthy app."""
    for key in ("dialog.save_parts", "dialog.information"):
        assert LOCATORS[key].screen == "prompt", key
    assert [k for k, loc in LOCATORS.items() if loc.screen == "main" and loc.control == "WindowControl"] == []


def test_buttons_of_a_tab_folder_are_not_looked_up_from_the_main_window():
    """Every tab folder has its own Maximize, and Restore exists only while one is maximised, so
    doctor, which resolves from the main window, must not expect exactly one of each."""
    for key in ("folder.maximize", "folder.restore"):
        assert LOCATORS[key].screen == "editor_folder", key
    assert "editor.total_gross" not in LOCATORS  # shown only in Gross price mode, and nothing used it


def test_doctor_checks_what_the_document_in_front_can_show():
    """An Invoice has no follow-up Invoice button and an Order has no payment row: `doctor` with an
    Invoice in front failed on the Order's button (live, 2026-12-23)."""
    idle = doctor.screens_shown(None, [], editor_open=False)
    order = doctor.screens_shown("Order", [])
    invoice = doctor.screens_shown("Invoice", [])
    assert idle == {"main"} and "select_dialog" in doctor.screens_shown(None, ["Select a product"], editor_open=False)
    assert LOCATORS["editor.follow_up_invoice"].screen in order - invoice
    for key in ("invoice.order_date", "invoice.paid", "invoice.payment_method"):
        assert LOCATORS[key].screen in invoice - order, key
    for key in ("invoice.paid_on", "invoice.value"):  # only while paid is ticked: never expected
        assert LOCATORS[key].screen not in order | invoice, key
    assert {"main", "order_editor"} <= order & invoice and doctor.screens_shown(None, []) == {"main", "order_editor"}
