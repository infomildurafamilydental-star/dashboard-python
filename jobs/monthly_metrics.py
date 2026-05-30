"""Monthly metrics job — runs on the 1st of each month.

Computes metrics that are too expensive to run daily (e.g. 2-year invoice
history for avg patient value) and merges them into the kpi_snapshots document
for the last day of the previous month.

Usage:
    python -m jobs.monthly_metrics
    python -m jobs.monthly_metrics --month 2026-04   # target a specific month
    python -m jobs.monthly_metrics --dry-run
"""
from __future__ import annotations

import argparse
import calendar
import sys
from datetime import date

import structlog

from config.settings import get_settings
from dentally.client import DentallyClient
from dentally.lifetime_value import fetch_avg_patient_value

log = structlog.get_logger()


def _last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _previous_month(ref: date) -> tuple[int, int]:
    if ref.month == 1:
        return ref.year - 1, 12
    return ref.year, ref.month - 1


def run(target_month: date | None = None, dry_run: bool = False) -> int:
    settings = get_settings()
    collection = settings.active_kpi_collection()

    ref = target_month or date.today()
    year, month = _previous_month(ref)
    doc_date = _last_day_of_month(year, month)
    doc_id = doc_date.strftime("%Y-%m-%d")

    log.info(
        "Monthly metrics starting",
        target_doc=doc_id,
        collection=collection,
        dry_run=dry_run,
    )

    client = DentallyClient(settings)
    metrics = fetch_avg_patient_value(client, lookback_years=2)

    log.info("Computed avg patient value", **metrics)

    if dry_run or settings.shadow_mode:
        log.info("Dry run — no write", doc_id=doc_id)
        return 0

    from google.cloud import firestore
    db = firestore.Client(project=settings.gcp_project_id)

    doc_ref = db.collection(collection).document(doc_id)
    doc_ref.set(
        {**metrics, "_monthly_updated_at": firestore.SERVER_TIMESTAMP},
        merge=True,
    )
    log.info("Wrote monthly metrics", doc_id=doc_id, collection=collection)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Monthly metrics job")
    parser.add_argument("--month", help="Target month YYYY-MM (default: previous month)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target = date.fromisoformat(f"{args.month}-01") if args.month else None
    sys.exit(run(target_month=target, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
