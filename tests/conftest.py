from pathlib import Path

import pytest

from order_bot.models import Order

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture
def sample_order() -> Order:
    return Order.model_validate_json((SAMPLES / "00-sample-order.expected.json").read_text(encoding="utf-8"))
