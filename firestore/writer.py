"""Idempotent Firestore writer for KPI snapshots.

Phase 1: this module exists but shadow_run.py never calls it (shadow_mode=True).
Phase 2: daily_sync.py calls write_kpi_snapshot() with shadow_mode=False.
"""
from __future__ import annotations

from datetime import date

import google.cloud.firestore as firestore

# Fields entered manually (not from Dentally) — preserved on every write
MANUAL_FIELDS = frozenset({
    "npsScore",
    "avgLifetimeValue",
    "referralSources",  # may come from a non-Dentally source
    # Written by jobs/monthly_metrics.py on the 1st of each month
    "avgPatientValue3yr",
    "avgPatientValue3yrPatients",
    # Written by the n8n case acceptance workflow on the 1st of each month
    "treatmentPlansCreated",
    "treatmentPlansIgnored",
    "treatmentPlansValid",
    "treatmentPlansAccepted",
    "treatmentPlansCompleted",
    "treatmentPlansWip",
    "treatmentPlansNotProceeded",
    "caseAcceptanceRate",
    "treatmentCompletionRate",
    "nonConversionRate",
})


def write_kpi_snapshot(
    db: firestore.Client,
    snapshot: dict,
    target_date: date,
    collection: str,
    dry_run: bool = False,
) -> str:
    """Write a KPI snapshot to Firestore. Returns the document ID.

    Document ID is YYYY-MM-DD for idempotency — reruns on the same date
    safely overwrite the document. Manual fields (googleReviews, etc.) are
    preserved from the existing document if present.
    """
    doc_id = target_date.strftime("%Y-%m-%d")
    doc_ref = db.collection(collection).document(doc_id)

    merged = _merge_with_manual_fields(doc_ref, snapshot)
    merged["_source"] = "python"
    merged["_updated_at"] = firestore.SERVER_TIMESTAMP

    if dry_run:
        return doc_id

    doc_ref.set(merged)
    return doc_id


def write_practitioner_snapshot(
    db: firestore.Client,
    practitioner_id: str,
    snapshot: dict,
    target_date: date,
    practitioner_meta: dict | None = None,
    collection: str = "kpi_snapshots",
    dry_run: bool = False,
) -> str:
    """Write a per-practitioner KPI snapshot and upsert the parent doc. Returns the document ID.

    `practitioner_meta` should contain {name, dentally_practitioner_id}. If supplied,
    the parent practitioners/{id} document is upserted (merge=True so existing fields survive).
    """
    doc_id = target_date.strftime("%Y-%m-%d")
    parent_ref = db.collection("practitioners").document(practitioner_id)
    snap_ref = parent_ref.collection(collection).document(doc_id)

    to_write = {**snapshot, "_source": "python", "_updated_at": firestore.SERVER_TIMESTAMP}

    if dry_run:
        return doc_id

    if practitioner_meta:
        parent_ref.set(practitioner_meta, merge=True)

    snap_ref.set(to_write)
    return doc_id


def _merge_with_manual_fields(doc_ref: firestore.DocumentReference, snapshot: dict) -> dict:
    """Read the existing document and restore any manually-entered fields."""
    existing = doc_ref.get()
    if not existing.exists:
        return dict(snapshot)

    existing_data = existing.to_dict() or {}
    manual_values = {k: v for k, v in existing_data.items() if k in MANUAL_FIELDS}
    return {**snapshot, **manual_values}
