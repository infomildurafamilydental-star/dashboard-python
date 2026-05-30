import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
import respx
from httpx import Response

from dentally.debt import fetch_debt

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def mock_debt(dentally_client):
    """Mock /invoices with debt-specific fixture data."""
    data = json.loads((FIXTURES_DIR / "debt_invoices.json").read_text())
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        mock.get("/invoices").mock(return_value=Response(200, json=data))
        yield mock


# Freeze today so aging buckets are deterministic regardless of when tests run.
# debt_invoices.json dated_on values are set relative to 2026-04-24:
#   inv-2: 2026-04-09 →  15 days → 0–30
#   inv-3: 2026-03-10 →  45 days → 31–60
#   inv-4: 2026-02-08 →  75 days → 61–90
#   inv-5: 2025-12-25 → 120 days → 90+
FROZEN_TODAY = date(2026, 4, 24)


def test_fetch_debt_totals(mock_debt, dentally_client):
    with patch("dentally.debt._today_aest", return_value=FROZEN_TODAY):
        result = fetch_debt(dentally_client)

    assert result["debt"] == 930.00


def test_fetch_debt_aging_buckets(mock_debt, dentally_client):
    with patch("dentally.debt._today_aest", return_value=FROZEN_TODAY):
        result = fetch_debt(dentally_client)

    assert result["debtAging0to30"] == 500.00
    assert result["debtAging30to60"] == 250.00
    assert result["debtAging60to90"] == 100.00
    assert result["debtAging90plus"] == 80.00


def test_fetch_debt_skips_zero_outstanding(mock_debt, dentally_client):
    with patch("dentally.debt._today_aest", return_value=FROZEN_TODAY):
        result = fetch_debt(dentally_client)

    # inv-1 has amount_outstanding=0 and should not be counted
    assert result["debt"] == 930.00


def test_fetch_debt_returns_all_expected_keys(mock_debt, dentally_client):
    with patch("dentally.debt._today_aest", return_value=FROZEN_TODAY):
        result = fetch_debt(dentally_client)

    expected = {"debt", "debtAging0to30", "debtAging30to60", "debtAging60to90", "debtAging90plus"}
    assert expected.issubset(result.keys())


def test_fetch_debt_buckets_sum_to_total(mock_debt, dentally_client):
    with patch("dentally.debt._today_aest", return_value=FROZEN_TODAY):
        result = fetch_debt(dentally_client)

    bucket_sum = (
        result["debtAging0to30"]
        + result["debtAging30to60"]
        + result["debtAging60to90"]
        + result["debtAging90plus"]
    )
    assert abs(bucket_sum - result["debt"]) < 0.01
