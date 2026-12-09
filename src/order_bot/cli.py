"""python -m order_bot extract IMAGE [--extractor ...]     → print the extracted, validated order (and its report)
python -m order_bot run IMAGE [options]                   → extract, validate, then drive Fakturama
python -m order_bot run --order-json FILE [options]       → use an order JSON instead of an image
python -m order_bot doctor                                → is Fakturama ready? preflight + locator health check

Extractors: auto (= consensus) | consensus | ocr | rapid | claude | fixture
  consensus: Windows OCR and RapidOCR compared field by field; Claude joins if ANTHROPIC_API_KEY is set.
Run modes:
  --extract-only   extract and validate, don't touch Fakturama
  --dry-run        also run the preflight and Fakturama's read-only checks; no writes, no saves
  --simulate       run the whole flow against an in-memory Fakturama (no app needed): shows the
                   ensure-steps, the audit log and summary.md
  (default)        preflight (doctor), then the full flow with a foreground/dialog guard, read-back of
                   every write, and a kill switch: a file named STOP in the run folder stops it
Every run writes runs/<run_id>/: run.jsonl (masked), summary.md, order.json, screenshots.
Any stop writes manual_review.json and exits non-zero:
  2 = the order could not be read, or extraction/validation needs review,
  3 = the Fakturama flow stopped for review,
  4 = preflight failed (Fakturama not ready, see `doctor`) or the --backup could not be taken.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from order_bot.extract.validate import validate
from order_bot.models import Order

EXIT_EXTRACTION_REVIEW = 2
EXIT_FLOW_REVIEW = 3
EXIT_PREFLIGHT = 4


def _screenshot(path: Path) -> None:
    from order_bot.fakturama import locator as L
    from PIL import ImageGrab

    ImageGrab.grab(bbox=L.rect(L.main_window(timeout=2)), all_screens=True).save(path)


class Unreadable(Exception):
    """The order could not be read at all: a missing or malformed file, or an image a reader can't parse."""


def _extract(args: argparse.Namespace):
    """→ Extraction, or raises NeedsReview (readers disagree) or Unreadable (nothing usable was read)."""
    try:
        return _read_order(args)
    except (OSError, ValueError, RuntimeError) as e:  # pydantic's ValidationError and ExtractionError are ValueErrors
        raise Unreadable(f"{type(e).__name__}: {e}") from e


def _read_order(args: argparse.Namespace):
    from order_bot.extract import Extraction, extract_full, resolve

    if args.order_json:
        return Extraction(Order.model_validate_json(Path(args.order_json).read_text(encoding="utf-8")), "order-json")
    if not args.image:
        sys.exit("give an IMAGE or --order-json FILE")
    name = resolve(args.extractor)
    print(f"extractor: {name}", file=sys.stderr)
    return extract_full(Path(args.image), name, model=args.model)


def _print_report_summary(report: dict | None) -> None:
    if not report:
        return
    print(f"readers: {', '.join(report['readers'])}; fields: {report['summary']}", file=sys.stderr)
    for key, f in report["fields"].items():
        if f["status"] not in ("agree",):
            print(f"  {key}: {f['status']} {f['sources']}" + (f" ({f['reason']})" if f["reason"] else ""),
                  file=sys.stderr)


def cmd_extract(args: argparse.Namespace) -> int:
    from order_bot.extract import NeedsReview

    try:
        extraction = _extract(args)
    except Unreadable as e:
        print(f"MANUAL REVIEW: the order could not be read: {e}", file=sys.stderr)
        return EXIT_EXTRACTION_REVIEW
    except NeedsReview as e:
        _print_report_summary(e.report)
        print(f"MANUAL REVIEW: {e}", file=sys.stderr)
        if args.report:
            Path(args.report).write_text(json.dumps(e.report, indent=2, ensure_ascii=False), encoding="utf-8")
        return EXIT_EXTRACTION_REVIEW
    _print_report_summary(extraction.report)
    if args.report and extraction.report:
        Path(args.report).write_text(json.dumps(extraction.report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(extraction.order.model_dump_json(indent=2))
    issues = validate(extraction.order)
    for issue in issues:
        print(f"VALIDATION: {issue}", file=sys.stderr)
    return EXIT_EXTRACTION_REVIEW if issues else 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from order_bot.fakturama import doctor

    checks = doctor.run_checks(locators=not args.no_locators)
    print(doctor.report(checks))
    return EXIT_PREFLIGHT if doctor.failed(checks) else 0


def cmd_run(args: argparse.Namespace) -> int:
    from order_bot.audit import Masker, write_summary
    from order_bot.extract import NeedsReview
    from order_bot.flow.engine import RunResult, Outcome, Runner, review_summary, write_manual_review
    from order_bot.flow.ensure import build_steps

    out_dir = Runner.new_run_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    def stop(reason: str, details: dict, step: str = "extract", brief: str = "1.1-1.2",
             code: int = EXIT_EXTRACTION_REVIEW) -> int:
        path = write_manual_review(out_dir, reason, step, brief, details)
        result = RunResult(Outcome.MANUAL_REVIEW, stopped_at=step, reason=reason, review_path=path)
        write_summary(out_dir, result)
        print(review_summary(result))
        return code

    data_dir = args.data_dir or os.environ.get("FAKTURAMA_DATA", "")
    wants_backup = args.backup and not args.dry_run and not args.simulate
    if wants_backup and not data_dir:  # checked first: no point reading the image for a run that can't start
        return stop("--backup needs Fakturama's data folder: pass --data-dir or set FAKTURAMA_DATA", {},
                    step="backup", brief="-", code=EXIT_PREFLIGHT)

    try:
        extraction = _extract(args)
    except Unreadable as e:
        return stop(f"the order could not be read: {e}", {"image": args.image, "order_json": args.order_json})
    except NeedsReview as e:
        (out_dir / "extraction.json").write_text(json.dumps(e.report, indent=2, ensure_ascii=False), encoding="utf-8")
        return stop(str(e), {"extraction_report": "extraction.json",
                             "fields_needing_review": {k: f for k, f in e.report.get("fields", {}).items()
                                                       if f["status"] == "review"}})
    order = extraction.order
    (out_dir / "order.json").write_text(order.model_dump_json(indent=2), encoding="utf-8")
    if extraction.report:
        (out_dir / "extraction.json").write_text(json.dumps(extraction.report, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")
    issues = validate(order)
    if issues:
        return stop("the extracted order doesn't add up", {"issues": [str(i) for i in issues]})
    if args.extract_only:
        print(f"Extract only: order {order.external_ref} extracted ({extraction.extractor}) and validated; "
              f"files in {out_dir}")
        return 0

    if args.simulate:
        from order_bot.flow.fake import FakeFakturama

        driver, guard, screenshot = FakeFakturama(), None, None
    else:
        from order_bot.fakturama import doctor
        from order_bot.fakturama.driver import LiveDriver

        checks = doctor.run_checks(locators=False)
        (out_dir / "preflight.txt").write_text(doctor.report(checks), encoding="utf-8")
        if doctor.failed(checks):
            return stop("preflight failed: " + "; ".join(f"{c.name}: {c.detail}" for c in doctor.failed(checks)),
                        {"checks": [c.__dict__ for c in checks]}, step="preflight", brief="-", code=EXIT_PREFLIGHT)
        driver, screenshot = LiveDriver(), _screenshot
        guard = None
        if not args.dry_run:
            from order_bot.fakturama.safety import make_guard

            guard = make_guard()
    runner = Runner(out_dir, screenshot=screenshot, guard=guard, dry_run=args.dry_run)
    runner.masker = Masker(order)
    runner.log(event="extracted", extractor=extraction.extractor, external_ref=order.external_ref,
               items=len(order.items), source_customer_id=order.debtor.source_customer_id)  # D-005: logged only

    if wants_backup:
        from order_bot.fakturama.safety import backup_data_folder

        try:
            runner.log(event="backup", path=str(backup_data_folder(Path(data_dir), out_dir)))
        except (OSError, ValueError) as e:
            return stop(f"backup of the Fakturama data folder failed: {e}", {"data_dir": data_dir},
                        step="backup", brief="-", code=EXIT_PREFLIGHT)

    ctx = {"order": order, "driver": driver, "skip_duplicate_check": args.skip_duplicate_check}
    result = runner.run(build_steps(order), ctx)
    summary = write_summary(out_dir, result, order, ctx, extraction.extractor, args.dry_run)
    if result.outcome is Outcome.MANUAL_REVIEW:
        print(review_summary(result))
        return EXIT_FLOW_REVIEW
    mode = "Dry run" if args.dry_run else ("Simulated run" if args.simulate else "Run")
    print(f"{mode} finished: {len(result.steps_done)} steps done, "
          f"{len(ctx.get('_already_satisfied', []))} already satisfied; summary: {summary}")
    return 0


def load_dotenv(path: Path = Path(".env")) -> None:
    """Read KEY=value lines from .env into the environment (without overriding, never printing)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#") and value.strip():
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # '€', '£', '›' through a pipe on Windows (cp1252 otherwise)
        if not stream.isatty() and (stream.encoding or "").lower() != "utf-8":
            stream.reconfigure(encoding="utf-8")
    load_dotenv()
    parser = argparse.ArgumentParser(prog="order_bot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    doc = sub.add_parser("doctor", help="check Fakturama is ready and the locators the current screen can show resolve")
    doc.add_argument("--no-locators", action="store_true", help="skip the locator health check")
    doc.set_defaults(fn=cmd_doctor)
    for name, fn in (("extract", cmd_extract), ("run", cmd_run)):
        p = sub.add_parser(name)
        p.add_argument("image", nargs="?", help="order image (PNG/JPEG)")
        p.add_argument("--order-json", help="use this order JSON instead of reading an image")
        p.add_argument("--extractor", default="auto",
                       choices=["auto", "consensus", "ocr", "rapid", "claude", "fixture"],
                       help="how to read the image (default auto = consensus of the two free OCR engines)")
        p.add_argument("--model", help="Claude model id (default: ORDER_BOT_MODEL or claude-opus-5-5)")
        p.set_defaults(fn=fn)
        if name == "extract":
            p.add_argument("--report", help="write the per-field consensus report (JSON) to this file")
        if name == "run":
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--extract-only", action="store_true", help="extract and validate; don't touch Fakturama")
            mode.add_argument("--dry-run", action="store_true",
                              help="also run the preflight and Fakturama's read-only checks; no writes, no saves")
            mode.add_argument("--simulate", action="store_true",
                              help="run the whole flow against an in-memory Fakturama (no app needed)")
            p.add_argument("--skip-duplicate-check", action="store_true",
                           help="don't search Data › Documents for this Cust.Ref.; assume a fresh database (faster, knowingly unsafe)")
            p.add_argument("--backup", action="store_true", help="copy the Fakturama data folder into the run folder first")
            p.add_argument("--data-dir", help="Fakturama data folder for --backup (default: FAKTURAMA_DATA)")
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
