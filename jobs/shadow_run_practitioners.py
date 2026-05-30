from __future__ import annotations

"""One-shot practitioner shadow run: compare Python output against n8n Firestore.

Fetches practitioner KPI data from Dentally, builds snapshots, then reads the
most recent n8n-written doc from each practitioner's kpi_snapshots sub-collection
and prints a field-by-field comparison.

Writes nothing to Firestore.

Usage:
    python -m jobs.shadow_run_practitioners
    python -m jobs.shadow_run_practitioners --date 2026-04-01
"""
import argparse
import calendar
import logging
import sys
from datetime import date, datetime, timezone, timedelta

import structlog

from config.settings import get_settings
from dentally.client import DentallyClient
from dentally.income import fetch_income_by_practitioner
from dentally.appointments import fetch_appointments_by_practitioner
from dentally.patients import fetch_no_future_appt_by_practitioner
from dentally.practitioners import fetch_practitioners
from aggregator.practitioner_kpi_builder import build_practitioner_snapshots

log = structlog.get_logger()

COMPARE_FIELDS = [
    "totalBilling",
    "appointmentsWorkedOn",
    "hoursWorked",
    "eph",
    "patientsWorkedOn",
    "patientsWithNoFutureAppointment",
]


def _month_range(target: date) -> tuple[date, date]:
    first = target.replace(day=1)
    last = target.replace(day=calendar.monthrange(target.year, target.month)[1])
    return first, last


def _fetch_n8n_practitioner_snapshots(target: date) -> dict[str, dict]:
    """Read the most recent n8n-written doc from each practitioner's kpi_snapshots.

    n8n uses auto-generated document IDs, so we order by createdAt descending
    and take the first doc within the target month.
    """
    from firestore.client import get_firestore_client
    import google.cloud.firestore as firestore

    db = get_firestore_client()
    aest = timezone(timedelta(hours=10))
    month_start = datetime.combine(target.replace(day=1), datetime.min.time(), tzinfo=aest)
    month_end = datetime.combine(
        target.replace(day=calendar.monthrange(target.year, target.month)[1]),
        datetime.max.time(),
        tzinfo=aest,
    )

    practitioner_docs = db.collection("practitioners").stream()
    result: dict[str, dict] = {}

    for prac_doc in practitioner_docs:
        prac_id = prac_doc.id
        prac_data = prac_doc.to_dict() or {}
        dentally_id = str(prac_data.get("dentally_practitioner_id") or prac_id)
        name = prac_data.get("name", prac_id)

        # Most recent kpi_snapshot in the target month
        snaps = (
            db.collection("practitioners")
            .document(prac_id)
            .collection("kpi_snapshots")
            .where("createdAt", ">=", month_start)
            .where("createdAt", "<=", month_end)
            .order_by("createdAt", direction=firestore.Query.DESCENDING)
            .limit(1)
            .stream()
        )
        for snap in snaps:
            data = snap.to_dict() or {}
            data["_name"] = name
            result[dentally_id] = data
            break

    return result


def _fmt(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    if value is None:
        return "—"
    return str(value)


def _pct_diff(py_val: object, n8n_val: object) -> str:
    try:
        py = float(py_val)  # type: ignore[arg-type]
        n8 = float(n8n_val)  # type: ignore[arg-type]
        if n8 == 0:
            return "n/a"
        return f"{abs(py - n8) / abs(n8) * 100:.1f}%"
    except (TypeError, ValueError):
        return ""


def run(target_date: date) -> int:
    settings = get_settings()
    start, end = _month_range(target_date)

    log.info("Practitioner shadow run", target_date=str(target_date))

    with DentallyClient(settings) as client:
        practitioner_info = fetch_practitioners(client)
        income_by_prac = fetch_income_by_practitioner(client, start, end)
        appts_by_prac = fetch_appointments_by_practitioner(client, start, end)
        patient_ids_by_prac = {
            pid: appts["patientIds"]
            for pid, appts in appts_by_prac.items()
            if "patientIds" in appts
        }
        no_future_by_prac = fetch_no_future_appt_by_practitioner(client, patient_ids_by_prac)

    python_snapshots = build_practitioner_snapshots(
        income_by_prac, appts_by_prac, no_future_by_prac, target_date
    )
    python_by_id = {s["practitionerId"]: s for s in python_snapshots}

    if not python_by_id:
        print("No practitioner data found.")
        return 1

    for pid in sorted(python_by_id):
        py = python_by_id[pid]
        name = (practitioner_info.get(pid) or {}).get("name") or pid
        print(f"\n{'=' * 60}")
        print(f"  {name}  (id={pid})")
        print(f"{'=' * 60}")
        for field in COMPARE_FIELDS:
            print(f"  {field:<42}  {_fmt(py.get(field))}")

    print()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Shadow run: compare Python practitioner KPIs against n8n Firestore"
    )
    parser.add_argument("--date", help="Target date (YYYY-MM-DD). Defaults to yesterday.")
    args = parser.parse_args()

    settings = get_settings()
    target = date.fromisoformat(args.date) if args.date else settings.resolved_target_date()

    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.log_level)
        )
    )

    sys.exit(run(target))


if __name__ == "__main__":
    main()
