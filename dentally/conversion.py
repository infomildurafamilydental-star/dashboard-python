"""Fetches emergency-to-regular patient conversion rate.

Measures how many patients who had an emergency visit (013/014) in month T-2
returned within the next 2 months for a regular examination (011/012).

This is a trailing metric — fully calculable at report time, no backfills needed.
Per-practitioner breakdown attributes the emergency visit to the practitioner who
performed it; the follow-up can be with any practitioner (Option A).
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from dentally.client import DentallyClient

_EMERGENCY_CODES: frozenset[str] = frozenset({"013", "014", "88013"})
_REGULAR_EXAM_CODES: frozenset[str] = frozenset({"011", "012"})
_RECALL_CODES: frozenset[str] = frozenset({"012", "114"})


def fetch_emergency_conversion(client: DentallyClient, target_date: date) -> dict:
    """Return emergency-to-regular conversion stats for the reporting month.

    Lookback:  month T-2 (patients who had 013/014)
    Follow-up: months T-1 and T (did those patients return for 011/012?)

    Returns clinic-level fields plus a `_by_practitioner` dict (prefixed with _
    so it is stripped before writing to Firestore and passed separately to the
    practitioner snapshot builder):

        emergencyConversionBase   — distinct patients with 013/014 in T-2
        emergencyConversionCount  — how many of those had 011/012 in T-1 or T
        emergencyConversionRate   — count / base × 100, rounded to 1dp
        _by_practitioner          — {practitioner_id: {base, count, rate}}
    """
    lookback_start, lookback_end = _month_bounds(_subtract_months(target_date, 2))
    followup_start = _month_bounds(_subtract_months(target_date, 1))[0]
    followup_end = _month_bounds(target_date)[1]

    lookback_inv = _fetch_invoice_patient_map(client, lookback_start, lookback_end)
    followup_inv = _fetch_invoice_patient_map(client, followup_start, followup_end)

    lookback_items = _fetch_invoice_items(client, lookback_start, lookback_end)
    followup_items = _fetch_invoice_items(client, followup_start, followup_end)

    # Clinic-wide emergency patients and regular returners
    emergency_patients = _patient_ids_with_codes(lookback_items, lookback_inv, _EMERGENCY_CODES)
    regular_patients = _patient_ids_with_codes(followup_items, followup_inv, _REGULAR_EXAM_CODES)

    base = len(emergency_patients)
    converted = len(emergency_patients & regular_patients)
    rate = round(converted / base * 100, 1) if base > 0 else 0.0

    # Per-practitioner: group emergency patients by who performed the emergency visit
    by_prac = _emergency_patients_by_practitioner(lookback_items, lookback_inv)
    prac_stats: dict[str, dict] = {}
    for pid, prac_patients in by_prac.items():
        prac_base = len(prac_patients)
        prac_converted = len(prac_patients & regular_patients)
        prac_stats[pid] = {
            "emergencyConversionBase": prac_base,
            "emergencyConversionCount": prac_converted,
            "emergencyConversionRate": round(prac_converted / prac_base * 100, 1) if prac_base > 0 else 0.0,
        }

    return {
        "emergencyConversionBase": base,
        "emergencyConversionCount": converted,
        "emergencyConversionRate": rate,
        "_by_practitioner": prac_stats,
    }


def fetch_recall_attendance(client: DentallyClient, target_date: date) -> dict:
    """Return 6-month recall attendance stats for emergency patients.

    Lookback:  month T-6 (patients who had 013/014)
    Follow-up: months T-5 through T (did those patients return for 012 or 114?)

    A patient "attended recall" if they had either code 012 (Periodic Oral Examination)
    or 114 (Removal Of Calculus) billed in the follow-up window.

    Returns clinic-level fields plus a `_by_practitioner` dict:

        recallAttendanceBase   — distinct patients with 013/014 in T-6
        recallAttendanceCount  — how many of those had 012 or 114 in T-5..T
        recallAttendanceRate   — count / base × 100, rounded to 1dp
        _by_practitioner       — {practitioner_id: {base, count, rate}}
    """
    lookback_start, lookback_end = _month_bounds(_subtract_months(target_date, 6))
    followup_start = _month_bounds(_subtract_months(target_date, 5))[0]
    followup_end = _month_bounds(target_date)[1]

    lookback_inv = _fetch_invoice_patient_map(client, lookback_start, lookback_end)
    followup_inv = _fetch_invoice_patient_map(client, followup_start, followup_end)
    lookback_items = _fetch_invoice_items(client, lookback_start, lookback_end)
    followup_items = _fetch_invoice_items(client, followup_start, followup_end)

    emergency_patients = _patient_ids_with_codes(lookback_items, lookback_inv, _EMERGENCY_CODES)
    recall_patients = _patient_ids_with_codes(followup_items, followup_inv, _RECALL_CODES)

    base = len(emergency_patients)
    count = len(emergency_patients & recall_patients)
    rate = round(count / base * 100, 1) if base > 0 else 0.0

    by_prac = _emergency_patients_by_practitioner(lookback_items, lookback_inv)
    prac_stats: dict[str, dict] = {}
    for pid, prac_patients in by_prac.items():
        pb = len(prac_patients)
        pc = len(prac_patients & recall_patients)
        prac_stats[pid] = {
            "recallAttendanceBase": pb,
            "recallAttendanceCount": pc,
            "recallAttendanceRate": round(pc / pb * 100, 1) if pb > 0 else 0.0,
        }

    return {
        "recallAttendanceBase": base,
        "recallAttendanceCount": count,
        "recallAttendanceRate": rate,
        "_by_practitioner": prac_stats,
    }


def _fetch_invoice_patient_map(
    client: DentallyClient, start: date, end: date
) -> dict[str, int]:
    """Fetch invoices for a date range and return {invoice_id: patient_id}."""
    invoices = client.paginate(
        "/invoices",
        {"dated_on_after": start.isoformat(), "dated_on_before": end.isoformat()},
    )
    return {str(inv["id"]): int(inv["patient_id"]) for inv in invoices if inv.get("patient_id")}


def _fetch_invoice_items(client: DentallyClient, start: date, end: date) -> list[dict]:
    """Fetch invoice_items using the same timezone-offset window as income.py."""
    after = (start - timedelta(days=1)).isoformat() + "T11:00:00"
    before = end.isoformat() + "T10:50:00"
    return client.paginate("/invoice_items", {"updated_after": after, "updated_before": before})


def _patient_ids_with_codes(
    items: list[dict],
    invoice_patient_map: dict[str, int],
    codes: frozenset[str],
) -> set[int]:
    """Return distinct patient IDs where at least one invoice_item has a matching code."""
    patients: set[int] = set()
    for item in items:
        invoice_id = str(item.get("invoice_id") or "")
        patient_id = invoice_patient_map.get(invoice_id)
        if patient_id is None:
            continue
        raw_name = item.get("name") or ""
        m = re.match(r"^([^\-\s]+)\s*-\s*", raw_name)
        code = m.group(1) if m else None
        if code and code in codes:
            patients.add(patient_id)
    return patients


def _emergency_patients_by_practitioner(
    items: list[dict],
    invoice_patient_map: dict[str, int],
) -> dict[str, set[int]]:
    """Return {practitioner_id: set of patient_ids} for emergency visits."""
    by_prac: dict[str, set[int]] = {}
    for item in items:
        invoice_id = str(item.get("invoice_id") or "")
        patient_id = invoice_patient_map.get(invoice_id)
        if patient_id is None:
            continue
        raw_name = item.get("name") or ""
        m = re.match(r"^([^\-\s]+)\s*-\s*", raw_name)
        code = m.group(1) if m else None
        if code and code in _EMERGENCY_CODES:
            prac_id = str(item.get("practitioner_id") or "unknown")
            by_prac.setdefault(prac_id, set()).add(patient_id)
    return by_prac


def _month_bounds(d: date) -> tuple[date, date]:
    first = d.replace(day=1)
    last = d.replace(day=calendar.monthrange(d.year, d.month)[1])
    return first, last


def _subtract_months(d: date, months: int) -> date:
    month = d.month - months
    year = d.year
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1)
