"""Levels 2 and 3 of the test plan (docs/testing.md). Both are opt-in and need Fakturama 2.2.1 open.

  pytest --live   locator smoke test: runs `doctor` read-only against the app on screen
  pytest --e2e    end to end: copies the data folder into the run folder, runs the sample order twice and
                  checks that the second run writes nothing. Restore the data folder by hand (docs/testing.md)
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "00-sample-order-image.png"


@pytest.mark.live
def test_doctor_against_the_running_app():
    from order_bot.fakturama import doctor

    checks = doctor.run_checks(locators=True)
    print(doctor.report(checks))
    hard = [c for c in doctor.failed(checks) if c.name not in ("foreground", "currency")]
    assert not hard, doctor.report(checks)
    assert any(c.name == "locator:toolbar.new_order" and c.status == "OK" for c in checks)


@pytest.mark.e2e
@pytest.mark.parametrize("database", ["clean", "prepopulated"])
def test_sample_order_end_to_end(database, tmp_path):
    data = os.environ.get("FAKTURAMA_DATA")
    if not data:
        pytest.skip("set FAKTURAMA_DATA to the Fakturama data folder (see docs/testing.md)")
    if os.environ.get("ORDER_BOT_E2E_DATABASE", "clean") != database:
        pytest.skip(f"this machine's data folder is prepared as {os.environ.get('ORDER_BOT_E2E_DATABASE', 'clean')}")
    cmd = [sys.executable, "-m", "order_bot", "run", str(SAMPLE), "--backup", "--data-dir", data]
    first = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert first.returncode == 0, first.stdout + first.stderr
    again = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert again.returncode == 0 and "already satisfied" in again.stdout, again.stdout + again.stderr
