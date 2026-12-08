"""Format gates and consensus resolution on synthetic disagreements (no OCR needed)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from order_bot.extract import gates
from order_bot.extract.consensus import Candidate, combine, flatten_raw
from order_bot.extract.validate import validate

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def sample_texts() -> dict[str, str]:
    """The sample as flat field texts, the way the OCR readers produce them."""
    d = json.loads((SAMPLES / "00-sample-order.expected.json").read_text(encoding="utf-8"))
    deb = d["debtor"]
    out = {"external_reference": d["external_ref"], "order_date": d["order_date"], "currency": d["currency"],
           "customer_id": deb["source_customer_id"], "company": deb["company"],
           "customer_alias": deb["alias"], "contact_name": f"{deb['first_name']} {deb['last_name']}",
           "email": deb["email"], "phone": deb["phone"], "payment_method": d["payment"]["method"],
           "paid_status": d["payment"]["status"], "payment_date": d["payment"]["paid_on"],
           "net_total": f"EUR {d['net_total']}", "vat_total": f"EUR {d['vat_total']}",
           "gross_total": f"EUR {d['gross_total']}"}
    for a in ("billing", "delivery"):
        out |= {f"{a}.{k}": v for k, v in deb[a].items()}
    for n, it in enumerate(d["items"]):
        out |= {f"items.{n}.sku": it["sku"], f"items.{n}.description": it["description"],
                f"items.{n}.quantity": it["quantity"], f"items.{n}.unit": it["unit"],
                f"items.{n}.unit_net": it["unit_net"], f"items.{n}.discount": f"{it['discount_pct']}%",
                f"items.{n}.vat": f"{it['vat_pct']}%", f"items.{n}.line_net": it["line_net"]}
    return out


def readers(changes: dict[str, dict[str, str | None]] | None = None, conf: dict | None = None):
    """Two readers that both read the sample, then apply per-reader changes (None = didn't read)."""
    out = {}
    for src in ("windows", "rapid"):
        texts = sample_texts() | (changes or {}).get(src, {})
        out[src] = {k: Candidate(src, v, (conf or {}).get((src, k))) for k, v in texts.items() if v is not None}
    return out


# --- gates ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("key, text", [
    ("items.0.sku", "CHR-ERG-01"), ("order_date", "2026-07-14"), ("net_total", "EUR 570.00"),
    ("items.0.discount", "10%"), ("billing.zip", "10117"), ("email", "marta.klein@example.test"),
    ("phone", "+49 30 5550 1420"), ("payment_method", "Bank Transfer"), ("paid_status", "PAID"),
    ("items.0.quantity", "2"), ("contact_name", "Marta Klein"),
])
def test_gate_accepts(key, text):
    assert gates.check(key, text) is None


@pytest.mark.parametrize("key, text", [
    ("items.0.sku", "CHR-ERG-OI"), ("order_date", "2026-07-41"), ("order_date", "14.07.2026"),
    ("net_total", "EUR 57O.00"), ("items.0.discount", "1O%"), ("billing.zip", "1O117"),
    ("email", "marta.klein@example"), ("payment_method", "Bank transfer"), ("paid_status", "PAYED"),
    ("items.0.quantity", "0"), ("contact_name", "Marta"), ("company", ""),
])
def test_gate_rejects(key, text):
    assert gates.check(key, text) is not None


def test_sku_pattern_is_configurable(monkeypatch):
    monkeypatch.setenv("ORDER_BOT_SKU_PATTERN", r"\d{6}")
    assert gates.check("items.0.sku", "123456") is None
    assert gates.check("items.0.sku", "CHR-ERG-01") is not None


def test_payment_date_before_order_date_is_flagged(sample_order):
    pay = sample_order.payment.model_copy(update={"paid_on": sample_order.order_date.replace(day=1)})
    assert [i.check for i in validate(sample_order.model_copy(update={"payment": pay}))] == ["payment_date"]


# --- consensus -----------------------------------------------------------------------------------

def test_full_agreement():
    result = combine(readers())
    assert result.review == {} and set(result.summary()) == {"agree"}


def test_whitespace_only_difference_is_agreement_and_keeps_the_spaced_text():
    f = combine(readers({"rapid": {"billing.street": "Friedrichstrasse88"}})).fields["billing.street"]
    assert (f.status, f.value) == ("agree", "Friedrichstrasse 88")


def test_sku_conflict_resolved_by_format():
    f = combine(readers({"windows": {"items.0.sku": "CHR-ERG-OI"}})).fields["items.0.sku"]
    assert (f.status, f.value) == ("resolved_by_format", "CHR-ERG-01")
    assert f.sources == {"windows": "CHR-ERG-OI", "rapid": "CHR-ERG-01"}


def test_percent_conflict_resolved_by_format():
    f = combine(readers({"rapid": {"items.0.discount": "1O%"}})).fields["items.0.discount"]
    assert (f.status, f.value) == ("resolved_by_format", "10%")


def test_numeric_conflict_resolved_by_arithmetic():
    # Both '2' and '3' are valid quantities; only 2 makes 2 × 250.00 × 0.9 = 450.00.
    f = combine(readers({"rapid": {"items.0.quantity": "3"}})).fields["items.0.quantity"]
    assert (f.status, f.value) == ("resolved_by_arithmetic", "2")


def test_total_conflict_that_both_fit_nothing_stops():
    # Both readers read a different, well-formed gross total; neither adds up → review.
    result = combine(readers({"windows": {"gross_total": "EUR 678.03"}, "rapid": {"gross_total": "EUR 687.30"}}))
    assert result.fields["gross_total"].status == "review"
    assert result.fields["gross_total"].sources == {"windows": "EUR 678.03", "rapid": "EUR 687.30"}


def test_name_conflict_that_arithmetic_cannot_settle_stops():
    result = combine(readers({"rapid": {"company": "Northstar Offices GmbH"}}))
    assert result.fields["company"].status == "review"


def test_noncritical_conflict_takes_the_primary_reader():
    f = combine(readers({"rapid": {"billing.street": "Friedrichstr. 88"}})).fields["billing.street"]
    assert (f.status, f.value) == ("disagree_noncritical", "Friedrichstrasse 88")


def test_single_source_accepted_if_it_passes_its_gate():
    f = combine(readers({"rapid": {"items.0.quantity": None}})).fields["items.0.quantity"]
    assert (f.status, f.value) == ("single_source", "2")


def test_single_low_confidence_source_on_critical_field_stops():
    r = readers({"windows": {"items.0.sku": None}}, conf={("rapid", "items.0.sku"): 0.31})
    assert combine(r).fields["items.0.sku"].status == "review"


def test_required_field_nobody_read_stops():
    result = combine(readers({"windows": {"items.1.vat": None}, "rapid": {"items.1.vat": None}}))
    assert result.fields["items.1.vat"].status == "review"


def test_single_wrong_value_fails_the_gate_and_stops():
    result = combine(readers({"windows": {"billing.zip": None}, "rapid": {"billing.zip": "1O117"}}))
    assert result.fields["billing.zip"].status == "review"


def test_third_vote_breaks_a_tie():
    r = readers({"rapid": {"company": "Northstar Offices GmbH"}})
    r["claude"] = {k: Candidate("claude", v) for k, v in sample_texts().items()}
    f = combine(r).fields["company"]
    # Both forms pass the gate and arithmetic can't tell; with three readers, 2 of 3 decide.
    assert (f.status, f.value) == ("resolved_by_majority", "Northstar Office GmbH")
    assert len(f.sources) == 3


def test_three_way_split_stops():
    r = readers({"rapid": {"company": "Northstar Offices GmbH"}})
    r["claude"] = {k: Candidate("claude", v) for k, v in (sample_texts() | {"company": "Nordstar Office GmbH"}).items()}
    assert combine(r).fields["company"].status == "review"


def test_flatten_raw_uses_reader_keys():
    from tests.test_normalize import raw_sample

    flat = flatten_raw(raw_sample())
    assert flat["billing.zip"] == "10117" and flat["items.1.sku"] == "MAT-DESK-02"
    assert set(flat) <= set(sample_texts())
