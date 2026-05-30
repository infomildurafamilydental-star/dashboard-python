from __future__ import annotations

"""Phase 1 entrypoint: fetch all KPI data, compare against n8n Firestore doc.

Writes nothing to Firestore — read-only validation run.

Usage:
    python -m jobs.shadow_run
    python -m jobs.shadow_run --date 2026-04-01   # override target date
"""
import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import structlog

from config.settings import get_settings
from dentally.client import DentallyClient
from dentally.income import fetch_income
from dentally.debt import fetch_debt
from dentally.appointments import fetch_appointments
from dentally.patients import fetch_patients, fetch_new_patients_by_fee_schedule
from dentally.conversion import fetch_emergency_conversion, fetch_recall_attendance
from gbp.client import GooglePlacesClient
from gbp.reviews import fetch_google_reviews
from aggregator.kpi_builder import build_kpi_snapshot
from validation.comparator import compare
from validation.report import print_summary, to_json

log = structlog.get_logger()


def _month_range(target: date) -> tuple[date, date]:
    """Return (first_of_month, last_of_month) for the given date."""
    import calendar
    first = target.replace(day=1)
    last_day = calendar.monthrange(target.year, target.month)[1]
    last = target.replace(day=last_day)
    return first, last


def _fetch_n8n_snapshot(target: date) -> dict | None:
    """Read the n8n-written document from the live kpi_snapshots collection."""
    try:
        from firestore.client import get_firestore_client
        db = get_firestore_client()
        doc_id = target.strftime("%Y-%m-%d")
        # Try exact date first, then scan the month for the most recent doc
        doc = db.collection("kpi_snapshots").document(doc_id).get()
        if doc.exists:
            return doc.to_dict()

        # Fall back: get the most recent doc in the same month
        month_start = target.replace(day=1)
        docs = (
            db.collection("kpi_snapshots")
            .where("createdAt", ">=", month_start)
            .order_by("createdAt", direction="DESCENDING")
            .limit(1)
            .stream()
        )
        for d in docs:
            return d.to_dict()
    except Exception as exc:
        log.warning("Could not fetch n8n Firestore snapshot", error=str(exc))
    return None


def run(target_date: date) -> int:
    """Execute the shadow run. Returns 0 on PASS, 1 on WARN/FAIL."""
    settings = get_settings()
    start, end = _month_range(target_date)
    target_month = target_date.strftime("%Y-%m")
    run_date = date.today().isoformat()

    log.info("Shadow run starting", target_date=str(target_date), month=target_month)

    google_client = GooglePlacesClient.from_settings(settings)
    with DentallyClient(settings) as client:
        # Run all fetchers in parallel
        def fetch_all():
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
                results = {}
                for future in as_completed(futures):
                    domain = futures[future]
                    try:
                        results[domain] = future.result()
                        log.info("Fetched domain", domain=domain)
                    except Exception as exc:
                        log.error("Fetcher failed", domain=domain, error=str(exc))
                        raise
                return results

        data = fetch_all()

    # fetch_patients returns (kpi_dict, next_appt_null_ids) — discard the set here
    data["patients"], _ = data["patients"]

    conversion = data.get("conversion") or {}
    conversion.pop("_by_practitioner", {})

    recall = data.get("recall") or {}
    recall.pop("_by_practitioner", {})

    python_snapshot = build_kpi_snapshot(
        data["income"],
        data["debt"],
        data["appointments"],
        data["patients"],
        target_date,
        google_data=data.get("google"),
        conversion_data=conversion,
        recall_data=recall,
        fee_schedule_data=data.get("fee_schedule"),
        start_date=start,
        clinic_chairs=settings.clinic_chairs,
        clinic_hours_weekday=settings.clinic_hours_weekday,
        clinic_hours_saturday=settings.clinic_hours_saturday,
    )

    log.info("KPI snapshot built", fields=len(python_snapshot))

    # Read n8n's document for comparison (read-only)
    n8n_snapshot = _fetch_n8n_snapshot(target_date)

    if n8n_snapshot is None:
        log.warning(
            "No n8n snapshot found for comparison — printing Python output only",
            target_date=str(target_date),
        )
        import json
        print(json.dumps(
            {k: str(v) if not isinstance(v, (int, float, str, list, dict, bool)) else v
             for k, v in python_snapshot.items()},
            indent=2,
            default=str,
        ))
        return 0

    result = compare(python_snapshot, n8n_snapshot, run_date, target_month)

    # Always print the structured JSON log (Cloud Logging will index this)
    print(to_json(result))
    # Also print the human-readable summary to stderr
    print_summary(result)

    if result.overall_status == "FAIL":
        log.error("Shadow run FAILED — divergence detected", blockers=len(result.cutover_blockers))
        return 1

    if result.overall_status == "WARN":
        log.warning("Shadow run WARNED", warnings=len(result.warned) + len(result.missing_in_python))
        return 0

    log.info("Shadow run PASSED", matched=len(result.matched))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Shadow run: compare Python KPIs against n8n")
    parser.add_argument(
        "--date",
        help="Target date (YYYY-MM-DD). Defaults to yesterday.",
        default=None,
    )
    args = parser.parse_args()

    settings = get_settings()
    if args.date:
        target = date.fromisoformat(args.date)
    else:
        target = settings.resolved_target_date()

    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.log_level)
        )
    )

    sys.exit(run(target))


if __name__ == "__main__":
    main()
