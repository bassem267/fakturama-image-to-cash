"""python -m order_bot extract IMAGE              → print the extracted, validated order as JSON
python -m order_bot run IMAGE [--dry-run]       → extract, validate, then drive Fakturama
python -m order_bot run --order-json FILE ...   → skip the LLM and use an order JSON (offline / repeatable)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from order_bot.extract.validate import validate
from order_bot.models import Order


def _load_order(args: argparse.Namespace) -> Order:
    if args.order_json:
        return Order.model_validate_json(Path(args.order_json).read_text(encoding="utf-8"))
    if not args.image:
        sys.exit("give an IMAGE or --order-json FILE")
    from order_bot.extract.llm import extract

    return extract(Path(args.image), model=args.model)


def _screenshot(path: Path) -> None:
    from order_bot.fakturama import locator as L
    from PIL import ImageGrab

    ImageGrab.grab(bbox=L.rect(L.main_window(timeout=2)), all_screens=True).save(path)


def cmd_extract(args: argparse.Namespace) -> int:
    order = _load_order(args)
    print(order.model_dump_json(indent=2))
    issues = validate(order)
    for issue in issues:
        print(f"VALIDATION: {issue}", file=sys.stderr)
    return 1 if issues else 0


def cmd_run(args: argparse.Namespace) -> int:
    from order_bot.flow.engine import Runner
    from order_bot.flow.stages import build_steps

    order = _load_order(args)
    runner = Runner(Runner.new_run_dir(), screenshot=None if args.dry_run else _screenshot)
    (runner.out_dir / "order.json").write_text(order.model_dump_json(indent=2), encoding="utf-8")
    runner.log(event="extracted", external_ref=order.external_ref, items=len(order.items),
               source_customer_id=order.debtor.source_customer_id)  # D-005: logged only

    issues = validate(order)
    runner.log(event="validated", issues=[str(i) for i in issues])
    if issues:
        print("Manual review: the extracted order doesn't add up:", *issues, sep="\n  ")
        return 2
    if args.dry_run:
        print(f"Dry run: order {order.external_ref} extracted and validated; log in {runner.out_dir}")
        return 0

    result = runner.run(build_steps(order), {"order": order})
    print(f"{result.outcome}: {len(result.steps_done)} steps done"
          + (f"; stopped at {result.stopped_at}: {result.reason}" if result.stopped_at else ""))
    print(f"log and screenshots: {runner.out_dir}")
    return 0 if result.outcome == "ok" else 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="order_bot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in (("extract", cmd_extract), ("run", cmd_run)):
        p = sub.add_parser(name)
        p.add_argument("image", nargs="?", help="order image (PNG/JPEG)")
        p.add_argument("--order-json", help="use this order JSON instead of calling the LLM")
        p.add_argument("--model", help="Claude model id (default: ORDER_BOT_MODEL or claude-opus-5-5)")
        p.set_defaults(fn=fn)
        if name == "run":
            p.add_argument("--dry-run", action="store_true", help="extract and validate only; don't touch Fakturama")
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
