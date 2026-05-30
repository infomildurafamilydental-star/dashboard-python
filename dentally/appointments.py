from __future__ import annotations

"""Fetches appointment statistics from the Dentally API.

Returns a flat dict whose keys match KpiSnapshot field names.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

from dentally.client import DentallyClient


def fetch_appointments(client: DentallyClient, start_date: date, end_date: date) -> dict:
    """Fetch appointment counts, FTA/cancellation rates, and booking stats.

    Returns keys:
        appointments                    — total appointments in period
        ftaNumbers                      — did-not-attend count
        ftaPercentage                   — fta / total * 100
        ftaHours                        — chair hours lost to FTAs
        cancelledNotRebookedNumbers     — cancelled without a follow-up booking
        cancelledNotRebookedHours       — chair hours lost to cancelled-not-rebooked
        cancelledPercentage             — cancelled / total * 100
        onlineBookings                  — count of appointments booked online
        openCotsNextAppointment         — open slots in next appointment window
        hoursWorked                     — sum of scheduled chair time in hours
        uniquePatientsSeen              — distinct patients who attended in the period
        eph                             — earnings per hour (calculated in kpi_builder, set 0 here)

    Note: emergency stats (emergencyVisits, emergencyRevenue, emergencyCodes,
    emergencyCoTreatments, totalEmergencyVisitRevenue) come from fetch_income via
    invoice_items — do not add them here or they will overwrite the correct values.
    """
    start = start_date.isoformat()
    end = end_date.isoformat()

    # state=Completed matches n8n exactly — FTAs/cancellations are separate API calls
    completed = client.paginate(
        "/appointments",
        {"after": start, "before": end, "state": "Completed"},
    )

    total = len(completed)
    total_minutes = 0.0
    unique_patients: set[str] = set()

    for appt in completed:
        duration = _to_float(appt.get("duration") or 0)
        total_minutes += duration

        pid = str(appt.get("patient_id") or "")
        if pid:
            unique_patients.add(pid)

    # n8n uses booked_via_api=1 filter + meta.total — one cheap request, no iteration
    online_booking_count = client.count(
        "/appointments",
        {"after": start, "before": end, "booked_via_api": 1},
    )

    # FTAs — separate call with state=Failed To Attend
    fta_appts = client.paginate(
        "/appointments",
        {"after": start, "before": end, "state": "Did not attend"},
    )
    fta_count = len(fta_appts)
    fta_minutes = sum(_to_float(a.get("duration") or 0) for a in fta_appts)

    # Cancelled-not-rebooked — separate call with state=Cancelled
    cancelled_appts = client.paginate(
        "/appointments",
        {"after": start, "before": end, "state": "Cancelled"},
    )
    rescheduled_within_period = _build_rescheduled_patient_ids(cancelled_appts, completed)
    cancelled_not_rebooked_count, cancelled_not_rebooked_hours = _fetch_cancelled_not_rebooked(
        client, cancelled_appts, rescheduled_within_period
    )

    hours_worked = round(total_minutes / 60, 2)
    fta_hours = round(fta_minutes / 60, 2)
    fta_pct = round(fta_count / total * 100, 2) if total else 0.0
    cancelled_pct = round(cancelled_not_rebooked_count / total * 100, 2) if total else 0.0

    open_cots = _fetch_open_cots(client)

    return {
        "appointments": total,  # completed only, matching n8n's "number_of_appointments_seen"
        "ftaNumbers": fta_count,
        "ftaPercentage": fta_pct,
        "ftaHours": fta_hours,
        "cancelledNotRebookedNumbers": cancelled_not_rebooked_count,
        "cancelledNotRebookedHours": cancelled_not_rebooked_hours,
        "cancelledPercentage": cancelled_pct,
        "onlineBookings": online_booking_count,
        "openCotsNextAppointment": open_cots,
        "hoursWorked": hours_worked,
        "uniquePatientsSeen": len(unique_patients),
        "eph": 0.0,  # Calculated in kpi_builder once income is available
    }


def fetch_appointments_by_practitioner(
    client: DentallyClient, start_date: date, end_date: date
) -> dict[str, dict]:
    """Returns appointment stats keyed by practitioner_id."""
    start = start_date.isoformat()
    end = end_date.isoformat()

    completed = client.paginate(
        "/appointments",
        {"after": start, "before": end, "state": "Completed"},
    )
    fta_appts = client.paginate(
        "/appointments",
        {"after": start, "before": end, "state": "Did not attend"},
    )

    by_practitioner: dict[str, dict] = {}

    def _ensure(pid: str) -> None:
        if pid not in by_practitioner:
            by_practitioner[pid] = {
                "appointments": 0,
                "ftaNumbers": 0,
                "ftaHours": 0.0,
                "hoursWorked": 0.0,
                "onlineBookings": 0,
                "uniquePatientsSeen": set(),
            }

    for appt in completed:
        pid = str(appt.get("practitioner_id") or appt.get("dentist_id") or "unknown")
        _ensure(pid)
        by_practitioner[pid]["appointments"] += 1
        duration = _to_float(appt.get("duration") or 0)
        by_practitioner[pid]["hoursWorked"] += duration / 60
        if appt.get("online_booking") or appt.get("booked_online"):
            by_practitioner[pid]["onlineBookings"] += 1
        patient_id = str(appt.get("patient_id") or "")
        if patient_id:
            by_practitioner[pid]["uniquePatientsSeen"].add(patient_id)

    for appt in fta_appts:
        pid = str(appt.get("practitioner_id") or appt.get("dentist_id") or "unknown")
        _ensure(pid)
        duration = _to_float(appt.get("duration") or 0)
        by_practitioner[pid]["ftaNumbers"] += 1
        by_practitioner[pid]["ftaHours"] += duration / 60

    for pid, data in by_practitioner.items():
        data["hoursWorked"] = round(data["hoursWorked"], 2)
        data["ftaHours"] = round(data["ftaHours"], 2)
        # Keep patientIds as a set — used downstream to compute patientsWithNoFutureAppointment.
        # uniquePatientsSeen (int count) is derived from it in practitioner_kpi_builder.
        data["patientIds"] = data.pop("uniquePatientsSeen")
        total = data["appointments"]
        data["ftaPercentage"] = round(data["ftaNumbers"] / total * 100, 2) if total else 0.0

    return by_practitioner


def _build_rescheduled_patient_ids(
    cancelled_appts: list[dict], completed_appts: list[dict]
) -> frozenset[str]:
    """Return patient IDs who rescheduled within the period.

    A patient rescheduled if they have a completed appointment whose created_at
    is after their earliest cancellation in the period. This handles the case
    where the patient called to change their timeslot — the old appointment is
    cancelled and a new one is booked and attended, all within the same period.
    At report time the patient has no future appointment so next_appointment_date
    is None, but they should not be counted as having abandoned.
    """
    earliest_cancel: dict[str, datetime] = {}
    for appt in cancelled_appts:
        pid = str(appt.get("patient_id") or "")
        cancelled_at_str = appt.get("cancelled_at")
        if not pid or not cancelled_at_str:
            continue
        try:
            cancelled_at = datetime.fromisoformat(cancelled_at_str)
        except ValueError:
            continue
        if pid not in earliest_cancel or cancelled_at < earliest_cancel[pid]:
            earliest_cancel[pid] = cancelled_at

    rescheduled: set[str] = set()
    for appt in completed_appts:
        pid = str(appt.get("patient_id") or "")
        created_at_str = appt.get("created_at")
        if not pid or not created_at_str or pid not in earliest_cancel:
            continue
        try:
            created_at = datetime.fromisoformat(created_at_str)
        except ValueError:
            continue
        if created_at > earliest_cancel[pid]:
            rescheduled.add(pid)

    return frozenset(rescheduled)


def _fetch_cancelled_not_rebooked(
    client: DentallyClient,
    cancelled_appts: list[dict],
    rescheduled_within_period: frozenset[str],
) -> tuple[int, float]:
    """A11/A12: from already-fetched cancelled appointments, get unique patient_ids,
    exclude patients who rescheduled within the period, then call
    /patients/{id}/stats?per_page=1&page=299 for the rest — count those with no
    next_appointment_date, sum per-patient hours (rounded per patient then summed,
    matching n8n's toFixed(2) per patient approach).
    """
    minutes_by_patient: dict[str, float] = {}
    for appt in cancelled_appts:
        pid = str(appt.get("patient_id") or "")
        if not pid or pid in rescheduled_within_period:
            continue
        duration = _to_float(appt.get("duration") or 0)
        minutes_by_patient[pid] = minutes_by_patient.get(pid, 0.0) + duration

    patient_ids = list(minutes_by_patient.keys())
    if not patient_ids:
        return 0, 0.0

    def has_no_next_appointment(patient_id: str) -> bool:
        try:
            data = client.get(f"/patients/{patient_id}/stats", {"per_page": 1, "page": 299})
            stat = data.get("patient_stat") or {}
            return not stat.get("next_appointment_date")
        except Exception:
            return False

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(has_no_next_appointment, patient_ids))

    count = 0
    hours = 0.0
    for pid, not_rebooked in zip(patient_ids, results):
        if not_rebooked:
            count += 1
            hours += round(minutes_by_patient[pid] / 60, 2)

    return count, round(hours, 2)



def _fetch_open_cots(client: DentallyClient) -> int:
    """Fetch open chair/slot count for the next appointment window."""
    try:
        data = client.get("/availability/open_slots")
        return _to_int(data.get("open_slots") or data.get("available_slots") or 0)
    except Exception:
        return 0


def _to_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: object) -> int:
    try:
        return int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
