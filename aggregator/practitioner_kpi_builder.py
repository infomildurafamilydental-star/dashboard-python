from __future__ import annotations

"""Assembles per-practitioner KPI snapshots.

Mirrors kpi_builder.py but operates on practitioner-level data slices.
No API calls — inputs come from the *_by_practitioner fetcher functions.

Firestore schema (mirrors n8n output):
  appointmentsWorkedOn, createdAt, emergencyCodes, emergencyCoTreatments,
  eph, hoursWorked, patientsWithNoFutureAppointment, patientsWorkedOn, totalBilling
"""
from datetime import date, datetime, time, timedelta, timezone


def build_practitioner_snapshots(
    income_by_practitioner: dict[str, dict],
    appointments_by_practitioner: dict[str, dict],
    no_future_appt_by_practitioner: dict[str, int],
    snapshot_date: date,
    conversion_by_practitioner: dict[str, dict] | None = None,
    recall_by_practitioner: dict[str, dict] | None = None,
    excluded_practitioner_ids: list[str] | None = None,
) -> list[dict]:
    """Build a list of per-practitioner KPI snapshot dicts.

    Each dict includes a `practitionerId` field matching the Dentally practitioner ID.
    Practitioners are the union of all IDs found across the two input dicts.
    A practitioner with no data in a given domain gets zero values.

    `appointments_by_practitioner` values must contain a `patientIds` set
    (as returned by fetch_appointments_by_practitioner).
    """
    practitioner_ids = (
        set(income_by_practitioner) | set(appointments_by_practitioner)
    ) - {"unknown"}

    if excluded_practitioner_ids:
        practitioner_ids -= set(excluded_practitioner_ids)

    aest = timezone(timedelta(hours=10))
    created_at = datetime.combine(snapshot_date, time(8, 0), tzinfo=aest)

    snapshots = []
    for pid in sorted(practitioner_ids):
        income = income_by_practitioner.get(pid, {})
        appts = appointments_by_practitioner.get(pid, {})

        total_billing = income.get("income", 0.0)
        hours_worked = appts.get("hoursWorked", 0.0)
        eph = round(total_billing / hours_worked, 2) if hours_worked > 0 else 0.0
        patients_worked_on = len(appts.get("patientIds", set()))

        _empty_codes = {"013": {"count": 0, "revenue": 0.0}, "014": {"count": 0, "revenue": 0.0},
                        "88013": {"count": 0, "revenue": 0.0}}

        snapshot = {
            "practitionerId": pid,
            "createdAt": created_at,
            "totalBilling": total_billing,
            "appointmentsWorkedOn": appts.get("appointments", 0),
            "hoursWorked": hours_worked,
            "eph": eph,
            "patientsWorkedOn": patients_worked_on,
            "patientsWithNoFutureAppointment": no_future_appt_by_practitioner.get(pid, 0),
            "emergencyCodes": income.get("emergencyCodes", _empty_codes),
            "emergencyCoTreatments": income.get("emergencyCoTreatments", []),
            **((conversion_by_practitioner or {}).get(pid, {
                "emergencyConversionBase": 0,
                "emergencyConversionCount": 0,
                "emergencyConversionRate": 0.0,
            })),
            **((recall_by_practitioner or {}).get(pid, {
                "recallAttendanceBase": 0,
                "recallAttendanceCount": 0,
                "recallAttendanceRate": 0.0,
            })),
        }
        snapshots.append(snapshot)

    return snapshots
