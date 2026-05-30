from __future__ import annotations

"""One-shot backfill script: run the pipeline for a historical month.

In Phase 1 (shadow mode), prints the comparison report for each day of the month.
In Phase 2+, writes to Firestore (use --collection to target the shadow collection first).

Usage:
    # Phase 1 — dry run, compare against n8n for March 2026
    python scripts/backfill_month.py --month 2026-03 --dry-run

    # Phase 2 — write to shadow collection for validation
    python scripts/backfill_month.py --month 2026-03 --collection kpi_snapshots_v2

    # Phase 2 — write to live collection (cutover)
    python scripts/backfill_month.py --month 2026-03 --collection kpi_snapshots
"""
import argparse
import calendar
import sys
from datetime import date

import structlog

log = structlog.get_logger()


def run_month(year: int, month: int, dry_run: bool, collection: str | None) -> int:
    from config.settings import get_settings
    from dentally.client import DentallyClient
    from gbp.client import GooglePlacesClient
    from gbp.reviews import fetch_google_reviews
    from dentally.income import fetch_income
    from dentally.debt import fetch_debt
    from dentally.appointments import fetch_appointments
    from dentally.patients import fetch_patients, fetch_new_patients_by_fee_schedule
    from dentally.conversion import fetch_emergency_conversion, fetch_recall_attendance
    from aggregator.kpi_builder import build_kpi_snapshot

    settings = get_settings()
    start = date(year, month, 1)
    last_day = calendar.monthrange(year, month)[1]
    end = date(year, month, last_day)

    # We run the pipeline once for the full month and use the end date as snapshot date
    target_date = end

    log.info("Backfill starting", month=f"{year}-{month:02d}", dry_run=dry_run)

    google_client = GooglePlacesClient.from_settings(settings)
    with DentallyClient(settings) as client:
        income = fetch_income(client, start, end)
        debt = fetch_debt(client)
        appointments = fetch_appointments(client, start, end)
        patients, _ = fetch_patients(client, start, end)
        fee_schedule = fetch_new_patients_by_fee_schedule(client, start, end)
        conversion = fetch_emergency_conversion(client, target_date)
        recall = fetch_recall_attendance(client, target_date)

    google_data = fetch_google_reviews(google_client, settings.google_place_id)
    conversion.pop("_by_practitioner", None)
    recall.pop("_by_practitioner", None)

    snapshot = build_kpi_snapshot(
        income, debt, appointments, patients, target_date,
        google_data=google_data,
        conversion_data=conversion,
        recall_data=recall,
        fee_schedule_data=fee_schedule,
    )
    log.info("Snapshot built", fields=len(snapshot))

    if dry_run or settings.shadow_mode:
        # Compare against n8n if possible
        try:
            from firestore.client import get_firestore_client
            from validation.comparator import compare
            from validation.report import print_summary, to_json

            db = get_firestore_client()
            doc = db.collection("kpi_snapshots").document(target_date.isoformat()).get()
            if doc.exists:
                result = compare(
                    snapshot,
                    doc.to_dict(),
                    run_date=date.today().isoformat(),
                    target_month=f"{year}-{month:02d}",
                )
                print(to_json(result))
                print_summary(result)
                return 0 if result.overall_status in ("PASS", "WARN") else 1
        except Exception as exc:
            log.warning("Could not compare against n8n", error=str(exc))

        import json
        print(json.dumps({k: str(v) if hasattr(v, "isoformat") else v
                          for k, v in snapshot.items()}, indent=2, default=str))
        return 0

    # Write to Firestore
    target_collection = collection or settings.active_kpi_collection()
    from firestore.client import get_firestore_client
    from firestore.writer import write_kpi_snapshot

    db = get_firestore_client()
    doc_id = write_kpi_snapshot(db, snapshot, target_date, target_collection)
    log.info("Wrote snapshot", doc_id=doc_id, collection=target_collection)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill a historical month of KPI data")
    parser.add_argument(
        "--month",
        required=True,
        help="Month to backfill in YYYY-MM format (e.g. 2026-03)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not write to Firestore — print comparison report only",
    )
    parser.add_argument(
        "--collection",
        default=None,
        help="Override the target Firestore collection",
    )
    args = parser.parse_args()

    try:
        year, month = [int(p) for p in args.month.split("-")]
    except ValueError:
        print("ERROR: --month must be in YYYY-MM format", file=sys.stderr)
        sys.exit(2)

    sys.exit(run_month(year, month, dry_run=args.dry_run, collection=args.collection))


if __name__ == "__main__":
    main()
