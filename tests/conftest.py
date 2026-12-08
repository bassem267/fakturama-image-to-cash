from pathlib import Path

import pytest

from order_bot.models import Order

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture
def sample_order() -> Order:
    return Order.model_validate_json((SAMPLES / "00-sample-order.expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def fake_tree_editor():
    """The New Order editor as a fake UIA tree (same shape as the probe dump)."""
    from test_locator import new_order_tree

    return new_order_tree()


# --- opt-in levels: unit tests always run; live ones need Fakturama and an explicit flag -----------

def pytest_addoption(parser):
    parser.addoption("--live", action="store_true",
                     help="also run locator smoke tests against a running Fakturama (read-only)")
    parser.addoption("--e2e", action="store_true",
                     help="also run end-to-end tests that WRITE to Fakturama (see docs/testing.md)")


def pytest_configure(config):
    config.addinivalue_line("markers", "live: read-only checks against a running Fakturama (--live)")
    config.addinivalue_line("markers", "e2e: end-to-end runs that write to Fakturama (--e2e)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        for mark, flag in (("live", "--live"), ("e2e", "--e2e")):
            if mark in item.keywords and not config.getoption(flag):
                item.add_marker(pytest.mark.skip(reason=f"opt-in: pass {flag}"))
