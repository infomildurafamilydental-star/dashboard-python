from __future__ import annotations

"""Phase 2+ entrypoint: fetch KPI data and write to Firestore.

Controlled by settings.shadow_mode:
  True  → dry run, no writes (same as shadow_run.py but without comparison)
  False → writes to the configured collection

Usage:
    python -m jobs.daily_sync
    python -m jobs.daily_sync --date 2026-04-01
    python -m jobs.daily_sync --dry-run
"""
import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import structlog

from config.settings import get_settings
from dentally.client import DentallyClient
from gbp.client import GooglePlacesClient
from gbp.reviews import fetch_google_reviews
from dentally.income import (
    fetch_income,
    fetch_income_by_practitioner,
)
from dentally.debt import fetch_debt
from dentally.appointments import (
    fetch_appointments,
    fetch_appointments_by_practitioner,
)
from dentally.patients import (
    fetch_patients,
    fetch_new_patients_by_fee_schedule,
    fetch_no_future_appt_by_practitioner,
)
from dentally.conversion import fetch_emergency_conversion, fetch_recall_attendance
from dentally.practitioners import fetch_practitioners
from aggregator.kpi_builder import build_kpi_snapshot
from aggregator.practitioner_kpi_builder import build_practitioner_snapshots

log = structlog.get_logger()


def _month_range(target: date) -> tuple[date, date]:
    import calendar
    first = target.replace(day=1)
    last = target.replace(day=calendar.monthrange(target.year, target.month)[1])
    return first, last


def run(target_date: date, dry_run: bool = False) -> int:
    settings = get_settings()
    start, end = _month_range(target_date)
    collection = settings.active_kpi_collection()

    log.info(
        "Daily sync starting",
        target_date=str(target_date),
        collection=collection,
        dry_run=dry_run or settings.shadow_mode,
    )

    google_client = GooglePlacesClient.from_settings(settings)
    with DentallyClient(settings) as client:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {
                pool.submit(fetch_income, client, start, end): "income",
                pool.submit(fetch_debt, client): "debt",
                pool.submit(fetch_appointments, client, start, end): "appointments",
                pool.submit(fetch_patients, client, start, end): "patients",
                pool.submit(
                    fetch_google_reviews, google_client, settings.google_place_id
                ): "google",
                pool.submit(fetch_emergency_conversion, client, target_date): "conversion",
                pool.submit(fetch_recall_attendance, client, target_date): "recall",
                pool.submit(fetch_new_patients_by_fee_schedule, client, start, end): "fee_schedule",
            }
            data: dict = {}
            for future in as_completed(futures):
                domain = futures[future]
                try:
                    data[domain] = future.result()
                    log.info("Fetched", domain=domain)
                except Exception as exc:
                    log.error("Fetcher failed", domain=domain, error=str(exc))
                    _write_status(target_date, "failed", str(exc), settings, dry_run)
                    return 1

        # Unpack fetch_patients tuple — second element is reused for practitioner stats
        patients_kpi, next_appt_null_ids = data["patients"]
        data["patients"] = patients_kpi

        # Practitioner-level data (sequential — reuses same client session)
        practitioner_info = fetch_practitioners(client)
        income_by_prac = fetch_income_by_practitioner(client, start, end)
        appts_by_prac = fetch_appointments_by_practitioner(client, start, end)
        patient_ids_by_prac = {
            pid: appts["patientIds"]
            for pid, appts in appts_by_prac.items()
            if "patientIds" in appts
        }
        no_future_appt_by_prac = fetch_no_future_appt_by_practitioner(patient_ids_by_prac, next_appt_null_ids)

    conversion = data.get("conversion") or {}
    conversion_by_prac = conversion.pop("_by_practitioner", {})

    recall = data.get("recall") or {}
    recall_by_prac = recall.pop("_by_practitioner", {})

    snapshot = build_kpi_snapshot(
        data["income"], data["debt"], data["appointments"], data["patients"], target_date,
        google_data=data.get("google"),
        conversion_data=conversion,
        recall_data=recall,
        fee_schedule_data=data.get("fee_schedule"),
        start_date=start,
        clinic_chairs=settings.clinic_chairs,
        clinic_hours_weekday=settings.clinic_hours_weekday,
        clinic_hours_saturday=settings.clinic_hours_saturday,
    )
    practitioner_snapshots = build_practitioner_snapshots(
        income_by_prac, appts_by_prac, no_future_appt_by_prac, target_date,
        conversion_by_practitioner=conversion_by_prac,
        recall_by_practitioner=recall_by_prac,
        excluded_practitioner_ids=settings.get_excluded_practitioner_ids(),
    )

    if dry_run or settings.shadow_mode:
        log.info("Dry run — skipping Firestore writes", snapshot_keys=len(snapshot))
        return 0

    from firestore.client import get_firestore_client
    from firestore.writer import write_kpi_snapshot, write_practitioner_snapshot

    db = get_firestore_client()
    doc_id = write_kpi_snapshot(db, snapshot, target_date, collection)
    log.info("Wrote clinic snapshot", doc_id=doc_id, collection=collection)

    for prac_snapshot in practitioner_snapshots:
        pid = prac_snapshot["practitionerId"]
        write_practitioner_snapshot(
            db, pid, prac_snapshot, target_date,
            practitioner_meta=practitioner_info.get(pid),
            collection=collection,
        )
    log.info("Wrote practitioner snapshots", count=len(practitioner_snapshots))

    _write_status(target_date, "success", "", settings, dry_run)
    return 0


def _write_status(
    target_date: date, status: str, error: str, settings, dry_run: bool
) -> None:
    """Write a run-status marker to Firestore for alerting."""
    if dry_run or settings.shadow_mode:
        return
    try:
        from firestore.client import get_firestore_client
        import google.cloud.firestore as firestore

        db = get_firestore_client()
        db.collection("kpi_sync_runs").document(target_date.isoformat()).set({
            "date": target_date.isoformat(),
            "status": status,
            "error": error,
            "updatedAt": firestore.SERVER_TIMESTAMP,
        })
    except Exception as exc:
        log.warning("Failed to write run status", error=str(exc))


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily KPI sync to Firestore")
    parser.add_argument("--date", help="Target date (YYYY-MM-DD). Defaults to yesterday.")
    parser.add_argument("--dry-run", action="store_true", help="Skip Firestore writes")
    args = parser.parse_args()

    settings = get_settings()
    target = date.fromisoformat(args.date) if args.date else settings.resolved_target_date()

    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.log_level)
        )
    )

    sys.exit(run(target, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
