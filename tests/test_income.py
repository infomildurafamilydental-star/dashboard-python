from datetime import date

import pytest

from dentally.income import fetch_income


def test_fetch_income_totals(mock_dentally, dentally_client):
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    # 450 + 320.50 + 180 = 950.50
    assert result["income"] == 950.50
    # billedIncome = 60+60+35+50+85+35+150 = 475.00
    assert result["billedIncome"] == 475.00


def test_fetch_income_takings_by_type(mock_dentally, dentally_client):
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    assert result["takingsEftpos"] == 450.00
    assert result["takingsCash"] == 100.00
    assert result["takingsBankTransfer"] == 220.50
    assert result["takingsStripe"] == 80.00
    assert result["takingsClaim"] == 100.00
    assert result["takingsOther"] == 0.00
    assert result["takings"] == 950.50


def test_fetch_income_procedures_aggregated(mock_dentally, dentally_client):
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    procs = {p["code"]: p for p in result["procedures"] if p["code"]}
    assert procs["011"]["quantity"] == 2
    assert procs["011"]["total"] == 120.00
    # 022 appears in inv-3 and inv-5 (emergency co-treatment)
    assert procs["022"]["quantity"] == 2
    assert procs["022"]["total"] == 70.00


def test_fetch_income_returns_all_expected_keys(mock_dentally, dentally_client):
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    expected_keys = {
        "income", "billedIncome", "takings",
        "takingsCash", "takingsBankTransfer", "takingsEftpos",
        "takingsStripe", "takingsClaim", "takingsOther",
        "feeScheduleIncome",
        "procedures",
        "emergencyVisits", "emergencyRevenue", "totalEmergencyVisitRevenue",
        "emergencyCodes", "emergencyCoTreatments",
    }
    assert expected_keys.issubset(result.keys())


def test_fetch_income_fee_schedule_breakdown(mock_dentally, dentally_client):
    """Payments are grouped by payment plan name; null plan_id → Unallocated."""
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    fsi = result["feeScheduleIncome"]

    # p-1 (450.00) + p-3 (220.50) → Private - Mildura = 670.50
    assert fsi["Private - Mildura"] == 670.50
    # p-2 (100.00) → CDBS
    assert fsi["CDBS"] == 100.00
    # p-4 (80.00) → HCF
    assert fsi["HCF"] == 80.00
    # p-5 (100.00, payment_plan_id=null) → Unallocated
    assert fsi["Unallocated"] == 100.00
    # Total matches overall takings
    assert round(sum(fsi.values()), 2) == result["takings"]


def test_fetch_income_emergency_stats(mock_dentally, dentally_client):
    result = fetch_income(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    # inv-5 (013 + 022) and inv-6 (014) are emergency invoices
    assert result["emergencyVisits"] == 2
    # Only emergency line items: 85.00 (013) + 150.00 (014)
    assert result["emergencyRevenue"] == 235.00
    # Full invoice totals: (85+35) + 150 = 270.00
    assert result["totalEmergencyVisitRevenue"] == 270.00

    codes = result["emergencyCodes"]
    assert codes["013"]["count"] == 1
    assert codes["013"]["revenue"] == 85.00
    assert codes["014"]["count"] == 1
    assert codes["014"]["revenue"] == 150.00
    assert codes["88013"]["count"] == 0

    # 022 appears once in inv-5 as a co-treatment
    co = {t["code"]: t for t in result["emergencyCoTreatments"]}
    assert "022" in co
    assert co["022"]["count"] == 1
    assert co["022"]["revenue"] == 35.00
