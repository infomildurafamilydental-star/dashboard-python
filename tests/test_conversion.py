"""Tests for fetch_emergency_conversion.

Scenario setup:
  target_date = 2026-04-30
  lookback month = February 2026 (T-2)
  followup window = March 1 – April 30 2026 (T-1 and T)

Invoice/patient layout:
  patient 1 — had 013 in Feb → had 011 in March   (CONVERTED)
  patient 2 — had 014 in Feb → had 012 in April   (CONVERTED)
  patient 3 — had 013 in Feb → no regular exam     (NOT converted)
  patient 4 — had 011 in March only, no emergency  (not in base)
"""
from datetime import date

import pytest
import respx
from httpx import Response

from dentally.client import DentallyClient
from dentally.conversion import fetch_emergency_conversion, fetch_recall_attendance

TARGET_DATE = date(2026, 4, 30)

# ---------------------------------------------------------------------------
# Shared invoice/item fixtures
# ---------------------------------------------------------------------------

_LOOKBACK_INVOICES = {
    "invoices": [
        {"id": 1001, "patient_id": 1, "dated_on": "2026-02-10"},
        {"id": 1002, "patient_id": 2, "dated_on": "2026-02-15"},
        {"id": 1003, "patient_id": 3, "dated_on": "2026-02-20"},
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_LOOKBACK_ITEMS = {
    "invoice_item": [
        {"invoice_id": 1001, "name": "013 - Emergency Exam"},
        {"invoice_id": 1002, "name": "014 - Emergency Treatment"},
        {"invoice_id": 1003, "name": "013 - Emergency Exam"},
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_FOLLOWUP_INVOICES = {
    "invoices": [
        {"id": 2001, "patient_id": 1, "dated_on": "2026-03-05"},  # patient 1 returns
        {"id": 2002, "patient_id": 2, "dated_on": "2026-04-10"},  # patient 2 returns
        {"id": 2003, "patient_id": 4, "dated_on": "2026-03-20"},  # patient 4 (no emergency)
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_FOLLOWUP_ITEMS = {
    "invoice_item": [
        {"invoice_id": 2001, "name": "011 - Periodic Exam"},      # patient 1 → converted
        {"invoice_id": 2002, "name": "012 - Limited Exam"},        # patient 2 → converted
        {"invoice_id": 2003, "name": "011 - Periodic Exam"},       # patient 4 (not in base)
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}


@pytest.fixture
def dentally_client(settings):
    from dentally.client import DentallyClient
    client = DentallyClient(settings)
    yield client
    client.close()


@pytest.fixture
def mock_conversion():
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        yield mock


def _setup_standard_mocks(mock):
    """Wire up the standard 4-invoice/4-item scenario."""
    def invoice_dispatcher(request):
        after = request.url.params.get("dated_on_after", "")
        # Lookback = Feb, followup = Mar+Apr
        if after.startswith("2026-02"):
            return Response(200, json=_LOOKBACK_INVOICES)
        return Response(200, json=_FOLLOWUP_INVOICES)

    def items_dispatcher(request):
        after = request.url.params.get("updated_after", "")
        if "2026-01" in after:  # lookback items: after = 2026-01-31T11:00:00
            return Response(200, json=_LOOKBACK_ITEMS)
        return Response(200, json=_FOLLOWUP_ITEMS)

    mock.get("/invoices").mock(side_effect=invoice_dispatcher)
    mock.get("/invoice_items").mock(side_effect=items_dispatcher)


def test_conversion_rate_normal(mock_conversion, dentally_client):
    _setup_standard_mocks(mock_conversion)
    result = fetch_emergency_conversion(dentally_client, TARGET_DATE)
    assert result["emergencyConversionBase"] == 3    # patients 1, 2, 3
    assert result["emergencyConversionCount"] == 2   # patients 1 and 2 converted
    assert result["emergencyConversionRate"] == 66.7


def test_conversion_zero_base(mock_conversion, dentally_client):
    """No emergency patients in lookback → rate is 0.0, no division error."""
    empty = {"invoices": [], "meta": {"total": 0, "total_pages": 1, "current_page": 1}}
    empty_items = {"invoice_item": [], "meta": {"total": 0, "total_pages": 1, "current_page": 1}}
    mock_conversion.get("/invoices").mock(return_value=Response(200, json=empty))
    mock_conversion.get("/invoice_items").mock(return_value=Response(200, json=empty_items))

    result = fetch_emergency_conversion(dentally_client, TARGET_DATE)
    assert result["emergencyConversionBase"] == 0
    assert result["emergencyConversionCount"] == 0
    assert result["emergencyConversionRate"] == 0.0


def test_conversion_patient_counted_once_with_multiple_codes(mock_conversion, dentally_client):
    """Patient with both 011 and 012 in followup should only be counted once."""
    lookback_inv = {"invoices": [{"id": 1, "patient_id": 99, "dated_on": "2026-02-01"}],
                    "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    lookback_items = {"invoice_item": [{"invoice_id": 1, "name": "013 - Emergency"}],
                      "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    followup_inv = {"invoices": [{"id": 2, "patient_id": 99, "dated_on": "2026-03-01"},
                                  {"id": 3, "patient_id": 99, "dated_on": "2026-04-01"}],
                    "meta": {"total": 2, "total_pages": 1, "current_page": 1}}
    followup_items = {"invoice_item": [{"invoice_id": 2, "name": "011 - Periodic Exam"},
                                        {"invoice_id": 3, "name": "012 - Limited Exam"}],
                      "meta": {"total": 2, "total_pages": 1, "current_page": 1}}

    def invoice_dispatcher(request):
        after = request.url.params.get("dated_on_after", "")
        return Response(200, json=lookback_inv if after.startswith("2026-02") else followup_inv)

    def items_dispatcher(request):
        after = request.url.params.get("updated_after", "")
        return Response(200, json=lookback_items if "2026-01" in after else followup_items)

    mock_conversion.get("/invoices").mock(side_effect=invoice_dispatcher)
    mock_conversion.get("/invoice_items").mock(side_effect=items_dispatcher)

    result = fetch_emergency_conversion(dentally_client, TARGET_DATE)
    assert result["emergencyConversionBase"] == 1
    assert result["emergencyConversionCount"] == 1
    assert result["emergencyConversionRate"] == 100.0


def test_conversion_returns_expected_keys(mock_conversion, dentally_client):
    _setup_standard_mocks(mock_conversion)
    result = fetch_emergency_conversion(dentally_client, TARGET_DATE)
    assert set(result.keys()) == {
        "emergencyConversionBase",
        "emergencyConversionCount",
        "emergencyConversionRate",
        "_by_practitioner",
    }


# ---------------------------------------------------------------------------
# fetch_recall_attendance tests
# Scenario: target_date = 2026-04-30
#   T-6 lookback = October 2025
#   T-5..T followup = November 2025 – April 2026
#
#   patient 10 — had 013 in Oct → had 012 in Nov   (ATTENDED — exam code)
#   patient 11 — had 014 in Oct → had 114 in Feb   (ATTENDED — clean code)
#   patient 12 — had 013 in Oct → no 012/114        (NOT attended)
#   patient 13 — had 012/114 in followup, no emergency (not in base)
# ---------------------------------------------------------------------------

_RECALL_LOOKBACK_INVOICES = {
    "invoices": [
        {"id": 3001, "patient_id": 10, "dated_on": "2025-10-05"},
        {"id": 3002, "patient_id": 11, "dated_on": "2025-10-12"},
        {"id": 3003, "patient_id": 12, "dated_on": "2025-10-20"},
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_RECALL_LOOKBACK_ITEMS = {
    "invoice_item": [
        {"invoice_id": 3001, "name": "013 - Emergency Exam"},
        {"invoice_id": 3002, "name": "014 - Emergency Treatment"},
        {"invoice_id": 3003, "name": "013 - Emergency Exam"},
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_RECALL_FOLLOWUP_INVOICES = {
    "invoices": [
        {"id": 4001, "patient_id": 10, "dated_on": "2025-11-10"},  # patient 10 returns
        {"id": 4002, "patient_id": 11, "dated_on": "2026-02-15"},  # patient 11 returns
        {"id": 4003, "patient_id": 13, "dated_on": "2026-03-01"},  # patient 13 (no emergency)
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}

_RECALL_FOLLOWUP_ITEMS = {
    "invoice_item": [
        {"invoice_id": 4001, "name": "012 - Periodic Oral Examination"},  # patient 10 → attended
        {"invoice_id": 4002, "name": "114 - Removal Of Calculus"},        # patient 11 → attended
        {"invoice_id": 4003, "name": "012 - Periodic Oral Examination"},  # patient 13 (not in base)
    ],
    "meta": {"total": 3, "total_pages": 1, "current_page": 1},
}


def _setup_recall_mocks(mock):
    def invoice_dispatcher(request):
        after = request.url.params.get("dated_on_after", "")
        if after.startswith("2025-10"):
            return Response(200, json=_RECALL_LOOKBACK_INVOICES)
        return Response(200, json=_RECALL_FOLLOWUP_INVOICES)

    def items_dispatcher(request):
        after = request.url.params.get("updated_after", "")
        if "2025-09" in after:  # lookback: after = 2025-09-30T11:00:00
            return Response(200, json=_RECALL_LOOKBACK_ITEMS)
        return Response(200, json=_RECALL_FOLLOWUP_ITEMS)

    mock.get("/invoices").mock(side_effect=invoice_dispatcher)
    mock.get("/invoice_items").mock(side_effect=items_dispatcher)


def test_recall_attendance_normal(mock_conversion, dentally_client):
    _setup_recall_mocks(mock_conversion)
    result = fetch_recall_attendance(dentally_client, TARGET_DATE)
    assert result["recallAttendanceBase"] == 3    # patients 10, 11, 12
    assert result["recallAttendanceCount"] == 2   # patients 10 and 11
    assert result["recallAttendanceRate"] == 66.7


def test_recall_attendance_zero_base(mock_conversion, dentally_client):
    empty = {"invoices": [], "meta": {"total": 0, "total_pages": 1, "current_page": 1}}
    empty_items = {"invoice_item": [], "meta": {"total": 0, "total_pages": 1, "current_page": 1}}
    mock_conversion.get("/invoices").mock(return_value=Response(200, json=empty))
    mock_conversion.get("/invoice_items").mock(return_value=Response(200, json=empty_items))

    result = fetch_recall_attendance(dentally_client, TARGET_DATE)
    assert result["recallAttendanceBase"] == 0
    assert result["recallAttendanceCount"] == 0
    assert result["recallAttendanceRate"] == 0.0


def test_recall_attendance_exam_only_counts(mock_conversion, dentally_client):
    """012 alone (no 114) is sufficient to count as attended."""
    lookback_inv = {"invoices": [{"id": 1, "patient_id": 99, "dated_on": "2025-10-01"}],
                    "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    lookback_items = {"invoice_item": [{"invoice_id": 1, "name": "013 - Emergency"}],
                      "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    followup_inv = {"invoices": [{"id": 2, "patient_id": 99, "dated_on": "2026-01-01"}],
                    "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    followup_items = {"invoice_item": [{"invoice_id": 2, "name": "012 - Periodic Oral Examination"}],
                      "meta": {"total": 1, "total_pages": 1, "current_page": 1}}

    def invoice_dispatcher(request):
        after = request.url.params.get("dated_on_after", "")
        return Response(200, json=lookback_inv if after.startswith("2025-10") else followup_inv)

    def items_dispatcher(request):
        after = request.url.params.get("updated_after", "")
        return Response(200, json=lookback_items if "2025-09" in after else followup_items)

    mock_conversion.get("/invoices").mock(side_effect=invoice_dispatcher)
    mock_conversion.get("/invoice_items").mock(side_effect=items_dispatcher)

    result = fetch_recall_attendance(dentally_client, TARGET_DATE)
    assert result["recallAttendanceBase"] == 1
    assert result["recallAttendanceCount"] == 1
    assert result["recallAttendanceRate"] == 100.0


def test_recall_attendance_clean_only_counts(mock_conversion, dentally_client):
    """114 alone (no 012) is sufficient to count as attended."""
    lookback_inv = {"invoices": [{"id": 1, "patient_id": 99, "dated_on": "2025-10-01"}],
                    "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    lookback_items = {"invoice_item": [{"invoice_id": 1, "name": "013 - Emergency"}],
                      "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    followup_inv = {"invoices": [{"id": 2, "patient_id": 99, "dated_on": "2026-01-01"}],
                    "meta": {"total": 1, "total_pages": 1, "current_page": 1}}
    followup_items = {"invoice_item": [{"invoice_id": 2, "name": "114 - Removal Of Calculus"}],
                      "meta": {"total": 1, "total_pages": 1, "current_page": 1}}

    def invoice_dispatcher(request):
        after = request.url.params.get("dated_on_after", "")
        return Response(200, json=lookback_inv if after.startswith("2025-10") else followup_inv)

    def items_dispatcher(request):
        after = request.url.params.get("updated_after", "")
        return Response(200, json=lookback_items if "2025-09" in after else followup_items)

    mock_conversion.get("/invoices").mock(side_effect=invoice_dispatcher)
    mock_conversion.get("/invoice_items").mock(side_effect=items_dispatcher)

    result = fetch_recall_attendance(dentally_client, TARGET_DATE)
    assert result["recallAttendanceBase"] == 1
    assert result["recallAttendanceCount"] == 1
    assert result["recallAttendanceRate"] == 100.0


def test_recall_attendance_returns_expected_keys(mock_conversion, dentally_client):
    _setup_recall_mocks(mock_conversion)
    result = fetch_recall_attendance(dentally_client, TARGET_DATE)
    assert set(result.keys()) == {
        "recallAttendanceBase",
        "recallAttendanceCount",
        "recallAttendanceRate",
        "_by_practitioner",
    }
