"""Assembles raw fetcher outputs into a KpiSnapshot dict.

This module is a pure calculation layer — it never calls the Dentally API.
All inputs come from the dentally/ fetcher modules.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone


def _available_chair_hours(
    start: date, end: date, chairs: int, weekday_hours: int, saturday_hours: int
) -> float:
    """Sum available chair hours between start and end inclusive.
    Mon–Fri = weekday_hours, Sat = saturday_hours, Sun = 0.
    """
    total = 0.0
    for i in range((end - start).days + 1):
        wd = (start + timedelta(days=i)).weekday()
        if wd < 5:        # Mon–Fri
            total += chairs * weekday_hours
        elif wd == 5:     # Sat
            total += chairs * saturday_hours
    return total


# AEST/AEDT offsets — use a fixed +10:00 for storage consistency.
# The frontend groups by calendar month, so storing 8am AEST keeps
# the timestamp unambiguously within the correct local date.
_AEST = timezone.utc  # placeholder; see note below


def build_kpi_snapshot(
    income_data: dict,
    debt_data: dict,
    appointment_data: dict,
    patient_data: dict,
    snapshot_date: date,
    google_data: dict | None = None,
    conversion_data: dict | None = None,
    recall_data: dict | None = None,
    fee_schedule_data: dict | None = None,
    start_date: date | None = None,
    clinic_chairs: int = 2,
    clinic_hours_weekday: int = 12,
    clinic_hours_saturday: int = 8,
) -> dict:
    """Merge fetcher dicts into a single KpiSnapshot-shaped dict.

    The returned dict matches the Firestore document schema expected by the
    frontend. Field names are camelCase to match the existing TypeScript types.
    """
    # Derive EPH (earnings per hour) — uses income (billed), not takings (collected).
    # Verified from live data: income=163198.1 / hoursWorked=269.17 = 606.3 eph
    income = income_data.get("income", 0.0)
    hours_worked = appointment_data.get("hoursWorked", 0.0)
    eph = round(income / hours_worked, 2) if hours_worked > 0 else 0.0

    # createdAt: 8am AEST on the snapshot date.
    # Stored as a Python datetime (Firestore writer converts to Timestamp).
    # AEST = UTC+10. Using a fixed offset is safe — Firestore stores UTC internally
    # and the frontend formats in local time from the browser.
    from datetime import timezone, timedelta

    aest = timezone(timedelta(hours=10))
    created_at = datetime.combine(snapshot_date, time(8, 0), tzinfo=aest)

    snapshot = {
        "createdAt": created_at,
        # Income
        **income_data,
        # Debt
        **debt_data,
        # Appointments (overwrite eph placeholder with calculated value)
        **appointment_data,
        "eph": eph,
        # Patients
        **patient_data,
        # Google Business Profile (reviews count + rating)
        **(google_data or {}),
        # Emergency-to-regular conversion (trailing 2-month metric)
        **(conversion_data or {}),
        # 6-month recall attendance for emergency patients
        **(recall_data or {}),
        # New patients by fee schedule (first-invoice approach)
        **(fee_schedule_data or {}),
    }

    no_future_pct = patient_data.get("patientsNoFutureAppointmentPercentage", 0.0)
    retention_rate = round(100 - no_future_pct, 2)
    snapshot["patientRetentionRate"] = retention_rate
    snapshot["retentionAboveTarget"] = retention_rate >= 99.0

    period_start = start_date if start_date is not None else snapshot_date.replace(day=1)
    available_hours = _available_chair_hours(
        period_start, snapshot_date, clinic_chairs, clinic_hours_weekday, clinic_hours_saturday
    )
    snapshot["availableChairHours"] = available_hours
    snapshot["chairUtilisationPercentage"] = (
        round(hours_worked / available_hours * 100, 1) if available_hours > 0 else 0.0
    )

    return snapshot


def build_monthly_snapshot(
    income_data: dict,
    debt_data: dict,
    appointment_data: dict,
    patient_data: dict,
    snapshot_date: date,
) -> dict:
    """Convenience wrapper — same as build_kpi_snapshot.

    Kept as a named alias so callers can be explicit about intent.
    """
    return build_kpi_snapshot(
        income_data, debt_data, appointment_data, patient_data, snapshot_date
    )
