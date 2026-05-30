from datetime import date

import pytest

from validation.comparator import (
    ComparisonResult,
    FieldStatus,
    compare,
)

_RUN_DATE = "2026-04-24"
_TARGET_MONTH = "2026-04"

_BASE_PYTHON = {
    "income": 950.50,
    "takings": 950.50,
    "debt": 930.0,
    "appointments": 5,
    "newPatients": 3,
}

_BASE_N8N = {
    "income": 950.50,
    "takings": 950.50,
    "debt": 930.0,
    "appointments": 5,
    "newPatients": 3,
}


def test_identical_docs_pass():
    result = compare(_BASE_PYTHON, _BASE_N8N, _RUN_DATE, _TARGET_MONTH)
    assert result.overall_status == "PASS"
    assert len(result.diverged) == 0
    assert len(result.warned) == 0


def test_small_currency_diff_within_tolerance():
    # $0.50 difference on income — within $1 absolute tolerance
    n8n = {**_BASE_N8N, "income": 950.00}
    result = compare(_BASE_PYTHON, n8n, _RUN_DATE, _TARGET_MONTH)
    income_result = next(f for f in result.fields if f.field == "income")
    assert income_result.status == FieldStatus.MATCH


def test_large_currency_diff_diverged():
    n8n = {**_BASE_N8N, "income": 800.00}
    result = compare(_BASE_PYTHON, n8n, _RUN_DATE, _TARGET_MONTH)
    assert result.overall_status == "FAIL"
    income_result = next(f for f in result.fields if f.field == "income")
    assert income_result.status == FieldStatus.DIVERGED


def test_missing_field_in_python_detected():
    n8n = {**_BASE_N8N, "ftaNumbers": 1}  # n8n has it, python doesn't
    result = compare(_BASE_PYTHON, n8n, _RUN_DATE, _TARGET_MONTH)
    fta_result = next(f for f in result.fields if f.field == "ftaNumbers")
    assert fta_result.status == FieldStatus.MISSING_IN_PYTHON


def test_missing_frontend_field_blocks_cutover():
    n8n = {**_BASE_N8N, "eph": 253.47}  # eph is a frontend field
    result = compare(_BASE_PYTHON, n8n, _RUN_DATE, _TARGET_MONTH)
    eph_result = next(f for f in result.fields if f.field == "eph")
    assert eph_result.blocks_cutover is True


def test_new_field_in_python_detected():
    python = {**_BASE_PYTHON, "billedIncome": 950.50}
    result = compare(python, _BASE_N8N, _RUN_DATE, _TARGET_MONTH)
    billed_result = next(f for f in result.fields if f.field == "billedIncome")
    assert billed_result.status == FieldStatus.NEW_FIELD
    assert billed_result.blocks_cutover is False


def test_manual_fields_are_skipped():
    n8n = {**_BASE_N8N, "googleReviews": 4.8, "npsScore": 72}
    python = {**_BASE_PYTHON}
    result = compare(python, n8n, _RUN_DATE, _TARGET_MONTH)
    field_names = {f.field for f in result.fields}
    assert "googleReviews" not in field_names
    assert "npsScore" not in field_names


def test_overall_warn_on_small_diff():
    # Small percentage difference on a non-currency count field
    n8n = {**_BASE_N8N, "appointments": 6}  # 5 vs 6 = 16.7% diff — DIVERGED
    result = compare(_BASE_PYTHON, n8n, _RUN_DATE, _TARGET_MONTH)
    appt_result = next(f for f in result.fields if f.field == "appointments")
    assert appt_result.status == FieldStatus.DIVERGED
