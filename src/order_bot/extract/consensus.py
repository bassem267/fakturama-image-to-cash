"""Consensus of independent readers, field by field.

Readers: two free OCR engines ("windows", "rapid"), plus Claude when ANTHROPIC_API_KEY is set. Each gives flat field texts ('items.0.sku' → 'CHR-ERG-01'). For every field:

  agree               every reader that read it gives the same value (after normalisation)
  single_source       only one reader read it; accepted if it passes its format gate
                      (a critical field read by one low-confidence reader goes to review)
  resolved_by_format  readers disagree, exactly one value passes the format gate
  resolved_by_majority    3+ readers: one gate-passing value has a strict majority
  resolved_by_arithmetic  several values pass their gates; exactly one combination makes the
                      whole order add up (line nets, totals, VAT, gross)
  disagree_noncritical    unresolved, but the field is not critical: the primary reader wins
  review              unresolved critical field, or a required field nobody could read

Any `review` field stops the run before Fakturama is touched, with every reader's value reported.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from order_bot.extract import gates
from order_bot.extract.validate import validate

PRIMARY = "windows"
MIN_CONF = 0.5          # below this an engine's own confidence is too low to decide a critical field alone
MAX_COMBINATIONS = 256  # bound for the arithmetic search


@dataclass(frozen=True)
class Candidate:
    source: str
    text: str
    conf: float | None = None

    @property
    def low_conf(self) -> bool:
        return self.conf is not None and self.conf < MIN_CONF


@dataclass
class FieldResult:
    value: str | None
    status: str
    sources: dict[str, str] = field(default_factory=dict)
    reason: str | None = None


@dataclass
class ConsensusResult:
    fields: dict[str, FieldResult]
    readers: list[str]
    reader_problems: dict[str, list[str]] = field(default_factory=dict)

    @property
    def review(self) -> dict[str, FieldResult]:
        return {k: f for k, f in self.fields.items() if f.status == "review"}

    def texts(self) -> dict[str, str]:
        return {k: f.value for k, f in self.fields.items() if f.value}

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for f in self.fields.values():
            counts[f.status] = counts.get(f.status, 0) + 1
        return counts

    def to_json(self) -> dict:
        return {"readers": self.readers, "summary": self.summary(), "reader_problems": self.reader_problems,
                "fields": {k: asdict(v) for k, v in self.fields.items()}}


def comparable(key: str, text: str) -> str:
    """Normalise a value so equal meanings compare equal across readers."""
    from order_bot.extract.llm import parse_decimal
    from order_bot.extract.ocr_extract import ExtractionError, parse_percent

    leaf = key.rsplit(".", 1)[-1]
    t = text.strip()
    try:
        if leaf in ("discount", "vat"):
            return str(Decimal(parse_percent(t)).normalize())
        if leaf in ("net_total", "vat_total", "gross_total", "unit_net", "line_net"):
            return str(parse_decimal(t))
        if leaf == "quantity":
            return str(Decimal(t).normalize())
    except (ExtractionError, ValueError, ArithmeticError):
        pass
    return re.sub(r"\s+", "", t)  # 'Friedrichstrasse88' == 'Friedrichstrasse 88'


def _best_text(cands: list[Candidate]) -> str:
    """Of equal-meaning texts, prefer the primary reader's, then the one with the most spacing."""
    return sorted(cands, key=lambda c: (c.source != PRIMARY, -c.text.count(" ")))[0].text


def _country(readings: dict[str, dict[str, Candidate]], key: str) -> str | None:
    prefix = key.rsplit(".", 1)[0]
    for r in readings.values():
        if f"{prefix}.country" in r:
            return r[f"{prefix}.country"].text
    return None


def decide(readings: dict[str, dict[str, Candidate]]) -> dict[str, FieldResult]:
    """Per-field decision without arithmetic (formats only)."""
    keys = sorted({k for r in readings.values() for k in r})
    paid = next((r["paid_status"].text.upper() for r in readings.values() if "paid_status" in r), None)
    out: dict[str, FieldResult] = {}
    for key in keys:
        cands = [r[key] for r in readings.values() if key in r and r[key].text.strip()]
        sources = {c.source: c.text for c in cands}
        groups: dict[str, list[Candidate]] = {}
        for c in cands:
            groups.setdefault(comparable(key, c.text), []).append(c)
        country = _country(readings, key)
        passing = {g: cs for g, cs in groups.items() if gates.check(key, cs[0].text, country) is None}

        if len(groups) == 1:
            (cs,) = groups.values()
            text = _best_text(cs)
            fail = gates.check(key, text, country)
            if fail:
                status = "review" if gates.is_critical(key) or gates.is_required(key, paid) else "disagree_noncritical"
                out[key] = FieldResult(text if status != "review" else None, status, sources, f"format: {fail}")
            elif len(cs) == 1 and len(readings) > 1:
                if gates.is_critical(key) and cs[0].low_conf:
                    out[key] = FieldResult(None, "review", sources,
                                           f"only {cs[0].source} read it, with low confidence {cs[0].conf:.2f}")
                else:
                    out[key] = FieldResult(text, "single_source", sources)
            else:
                out[key] = FieldResult(text, "agree", sources)
        elif len(passing) == 1:
            (cs,) = passing.values()
            out[key] = FieldResult(_best_text(cs), "resolved_by_format", sources,
                                   "the other values fail the format gate")
        elif len(readings) >= 3 and passing and (top := max(passing.values(), key=len)) and len(top) * 2 > len(cands):
            out[key] = FieldResult(_best_text(top), "resolved_by_majority", sources,
                                   f"{len(top)} of {len(cands)} readers agree")
        else:
            reason = "readers disagree" + ("" if passing else "; no value passes the format gate")
            out[key] = FieldResult(None, "conflict", sources, reason)
    return out


def _arithmetic(fields: dict[str, FieldResult], readings: dict[str, dict[str, Candidate]]) -> None:
    """Resolve conflicts by trying every combination of gate-passing values against the order's arithmetic."""
    from order_bot.extract.llm import normalize
    from order_bot.extract.ocr_extract import to_raw_order

    conflicts = [k for k, f in fields.items() if f.status == "conflict"]
    if not conflicts:
        return
    options = []
    for k in conflicts:
        groups: dict[str, str] = {}
        for r in readings.values():
            if k in r and gates.check(k, r[k].text, _country(readings, k)) is None:
                groups.setdefault(comparable(k, r[k].text), r[k].text)
        options.append(list(groups.values()) or [None])
    combos = list(itertools.islice(itertools.product(*options), MAX_COMBINATIONS))
    base = {k: f.value for k, f in fields.items() if f.value}
    winners = []
    for combo in combos:
        if None in combo:
            continue
        texts = base | dict(zip(conflicts, combo))
        try:
            if not validate(normalize(to_raw_order(texts))):
                winners.append(combo)
        except Exception:
            continue
    if len(winners) == 1:
        for k, v in zip(conflicts, winners[0]):
            fields[k].value, fields[k].status = v, "resolved_by_arithmetic"
            fields[k].reason = "only this value makes the order add up"
        return
    for k in conflicts:
        f = fields[k]
        if gates.is_critical(k):
            f.status = "review"
            f.reason = (f.reason or "") + (f"; {len(winners)} combinations add up" if winners else "")
        else:
            primary = readings.get(PRIMARY, {}).get(k)
            f.value = primary.text if primary else next(iter(f.sources.values()))
            f.status = "disagree_noncritical"


def combine(readings: dict[str, dict[str, Candidate]],
            reader_problems: dict[str, list[str]] | None = None) -> ConsensusResult:
    fields = decide(readings)
    _arithmetic(fields, readings)
    # Required fields that no reader produced at all.
    paid = (fields.get("paid_status").value or "").upper() if fields.get("paid_status") else None
    from order_bot.extract.ocr_extract import item_count

    n_items = item_count(fields)
    expected = [k for k in ("external_reference", "order_date", "company", "contact_name", "payment_method",
                            "paid_status", "net_total", "vat_total", "gross_total", "payment_date")
                if gates.is_required(k, paid)]
    expected += [f"{a}.{p}" for a in ("billing", "delivery") for p in ("name_line", "street", "zip", "city", "country")]
    expected += [f"items.{n}.{c}" for n in range(n_items)
                 for c in ("sku", "description", "quantity", "unit_net", "discount", "vat", "line_net")]
    for k in expected:
        if k not in fields:
            fields[k] = FieldResult(None, "review", {}, "no reader could read this required field")
    return ConsensusResult(dict(sorted(fields.items())), sorted(readings), reader_problems or {})


def flatten_raw(raw) -> dict[str, str]:
    """A RawOrder (from Claude) → the same flat keys the OCR readers use."""
    d = raw.model_dump()
    out = {k: v for k, v in d.items()
           if k not in ("billing_address", "delivery_address", "items") and v is not None}
    for src, dst in (("billing_address", "billing"), ("delivery_address", "delivery")):
        out |= {f"{dst}.{k}": v for k, v in d[src].items() if v is not None}
    for n, item in enumerate(d["items"]):
        out |= {f"items.{n}.{k}": v for k, v in item.items() if v is not None}
    return out
