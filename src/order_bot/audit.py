"""Audit trail (D-014): a run id, PII masking for logs, and summary.md at the end of a run.

The step log (run.jsonl) never carries full personal data: e-mail, phone and street are partly
masked. The full values stay in the run folder's own files (order.json, extraction.json and, after
a stop, manual_review.json), which a reviewer needs to check the run. The console report of a
disputed field also shows the readers' raw values.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

RUNS_DIR = Path("runs")

EMAIL = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
# International (+49 …, 0049 …) or national (030 …) numbers with 9+ digits; dates and amounts don't start with + or 0.
PHONE = re.compile(r"(?<![\w.-])(?:\+|0)\d[\d ()/-]{6,}\d(?![\w.-])")


def new_run_id(now: datetime | None = None) -> str:
    """Sortable and unique: 20261208-170332-3f9a."""
    return f"{(now or datetime.now()):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def mask_email(text: str) -> str:
    return EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", text)


def mask_phone(text: str) -> str:
    def keep_last_two(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) < 9:
            return m.group(0)
        return ("+" if m.group(0).startswith("+") else "") + "*" * (len(digits) - 2) + digits[-2:]

    return PHONE.sub(keep_last_two, text)


def mask_street(street: str) -> str:
    """'Friedrichstrasse 88' → 'Fr*************88': enough to recognise, not to copy."""
    s = street.strip()
    if len(s) <= 4:
        return "*" * len(s)
    return s[:2] + "*" * (len(s) - 4) + s[-2:]


class Masker:
    """Masks known personal values (from the order) and any e-mail or phone pattern, recursively."""

    def __init__(self, order=None):
        self.known: dict[str, str] = {}
        if order is not None:
            d = order.debtor
            for addr in (d.billing, d.delivery):
                self.known[addr.street] = mask_street(addr.street)
            for value in (d.email, d.phone):
                if value:
                    self.known[value] = mask_phone(mask_email(value))

    def text(self, s: str) -> str:
        for full, masked in sorted(self.known.items(), key=lambda kv: -len(kv[0])):
            s = s.replace(full, masked)
        return mask_phone(mask_email(s))

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v) for v in value]
        return value


def write_summary(out_dir: Path, result, order=None, ctx: dict | None = None, extractor: str | None = None,
                  dry_run: bool = False) -> Path:
    """summary.md: the outcome a person reads first."""
    ctx = ctx or {}
    lines = [f"# Run {out_dir.name}", ""]
    lines.append(f"- **Outcome:** {result.outcome}" + (" (dry run)" if dry_run else ""))
    if order is not None:
        lines.append(f"- **Order reference (Cust.Ref.):** {order.external_ref}")
        lines.append(f"- **Source totals:** net {order.net_total}, VAT {order.vat_total}, gross {order.gross_total} "
                     f"{order.currency}")
    if extractor:
        lines.append(f"- **Extractor:** {extractor}")
    for key, label in (("order_no", "Fakturama Order No."), ("invoice_no", "Fakturama Invoice No.")):
        if ctx.get(key):
            lines.append(f"- **{label}:** {ctx[key]}")
    lines.append(f"- **Steps done:** {len(result.steps_done)}"
                 + (f" ({', '.join(result.steps_done)})" if result.steps_done else ""))
    skipped = ctx.get("_already_satisfied") or []
    if skipped:
        lines.append(f"- **Already satisfied (skipped):** {', '.join(skipped)}")
    if result.stopped_at or result.reason:
        lines += ["", "## Manual review", f"- **Stopped at:** {result.stopped_at or '-'}",
                  f"- **Reason:** {Masker(order).text(result.reason or '')}",
                  f"- **Details:** `{result.review_path.name if result.review_path else 'manual_review.json'}`"]
    lines += ["", "Log: `run.jsonl` (one line per step). Full extracted values: `order.json`, `extraction.json`."]
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
