"""One-time migration: copy n8n practitioner docs to Dentally-ID-based Firestore paths.

n8n wrote practitioners/{auto_id}/kpi_snapshots/... using its own auto-generated IDs.
Python writes to practitioners/{dentally_id}/kpi_snapshots/... Existing historical data
must be copied to the new paths so nothing is lost.

This script NEVER deletes anything. After running --execute, verify the new docs in the
Firestore console, then manually delete the old docs from practitioners/{old_id}.

Usage:
    # Dry run (safe, read-only) — also prints the full Dentally practitioner table
    python -m scripts.migrate_practitioner_ids

    # Execute the copy
    python -m scripts.migrate_practitioner_ids --execute
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field

import structlog

log = structlog.get_logger()


_TITLE_RE = re.compile(r"^(dr\.?|prof\.?|mr\.?|mrs\.?|ms\.?)\s+", re.IGNORECASE)


def _normalise(name: str | None) -> str:
    if not name:
        return ""
    name = _TITLE_RE.sub("", name.strip())
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", name.lower())).strip()


@dataclass
class Match:
    old_id: str
    dentally_id: str
    name: str
    method: str  # "field", "name", or "skip"
    snapshot_count: int = 0


@dataclass
class Unmatched:
    old_id: str
    name: str | None
    dentally_id_field: str | None


def _load_dentally_practitioners(settings) -> tuple[dict[str, str], dict[str, str]]:
    """Returns (dentally_id→name, normalised_name→dentally_id) and prints the table."""
    from dentally.client import DentallyClient
    from dentally.practitioners import fetch_practitioners

    with DentallyClient(settings) as client:
        prac_info = fetch_practitioners(client)

    print("\n=== Dentally Practitioners (set EXCLUDED_PRACTITIONER_IDS to filter staff) ===")
    print(f"  {'ID':<40}  Name")
    print(f"  {'-'*40}  {'-'*30}")

    id_to_name: dict[str, str] = {}
    name_to_id: dict[str, str] = {}
    for dentally_id, meta in sorted(prac_info.items(), key=lambda x: x[1]["name"]):
        name = meta["name"]
        print(f"  {dentally_id:<40}  {name}")
        id_to_name[dentally_id] = name
        norm = _normalise(name)
        if norm in name_to_id:
            # Two practitioners normalise to the same string — mark ambiguous
            name_to_id[norm] = "__ambiguous__"
        else:
            name_to_id[norm] = dentally_id
    print()
    return id_to_name, name_to_id


def _count_snapshots(db, practitioner_doc_id: str) -> int:
    return sum(
        1 for _ in db.collection("practitioners")
        .document(practitioner_doc_id)
        .collection("kpi_snapshots")
        .stream()
    )


def _load_and_match(db, id_to_name: dict[str, str], name_to_id: dict[str, str]) -> tuple[list[Match], list[Unmatched]]:
    matches: list[Match] = []
    unmatched: list[Unmatched] = []

    for doc in db.collection("practitioners").stream():
        old_id = doc.id
        data = doc.to_dict() or {}
        dentally_id_field = str(data["dentally_practitioner_id"]) if data.get("dentally_practitioner_id") else None
        name = data.get("name")

        # Already written by Python pipeline — no migration needed
        if old_id in id_to_name:
            snap_count = _count_snapshots(db, old_id)
            matches.append(Match(old_id=old_id, dentally_id=old_id, name=id_to_name[old_id],
                                 method="skip", snapshot_count=snap_count))
            continue

        # Pass 1: match by dentally_practitioner_id field
        if dentally_id_field and dentally_id_field in id_to_name:
            snap_count = _count_snapshots(db, old_id)
            matches.append(Match(old_id=old_id, dentally_id=dentally_id_field,
                                 name=id_to_name[dentally_id_field], method="field",
                                 snapshot_count=snap_count))
            continue

        # Pass 2: normalised name match
        norm = _normalise(name)
        candidate = name_to_id.get(norm)
        if candidate and candidate != "__ambiguous__":
            snap_count = _count_snapshots(db, old_id)
            matches.append(Match(old_id=old_id, dentally_id=candidate,
                                 name=id_to_name[candidate], method="name",
                                 snapshot_count=snap_count))
            continue

        unmatched.append(Unmatched(old_id=old_id, name=name, dentally_id_field=dentally_id_field))

    return matches, unmatched


def _copy_kpi_snapshots(db, old_id: str, dentally_id: str) -> int:
    """Copy all kpi_snapshots from old path to new path. Returns count copied."""
    import google.cloud.firestore as firestore

    src_col = db.collection("practitioners").document(old_id).collection("kpi_snapshots")
    dst_parent = db.collection("practitioners").document(dentally_id)

    batch = db.batch()
    batch_count = 0
    total = 0

    for snap_doc in src_col.stream():
        data = snap_doc.to_dict() or {}
        data["_migrated_from"] = old_id
        data["_migrated_at"] = firestore.SERVER_TIMESTAMP
        dst_ref = dst_parent.collection("kpi_snapshots").document(snap_doc.id)
        batch.set(dst_ref, data)
        batch_count += 1
        total += 1
        if batch_count >= 400:
            batch.commit()
            batch = db.batch()
            batch_count = 0

    if batch_count > 0:
        batch.commit()

    return total


def _print_report(matches: list[Match], unmatched: list[Unmatched], dry_run: bool) -> None:
    verb = "Will copy" if dry_run else "Copied"
    print("=== Migration Plan ===" if dry_run else "=== Migration Results ===")
    for m in sorted(matches, key=lambda x: x.method):
        if m.method == "skip":
            print(f"  SKIP     old_id={m.old_id}  (already a Dentally ID — {m.name}, {m.snapshot_count} snapshots)")
        else:
            print(f"  MATCH ({m.method:<5})  old_id={m.old_id}  →  {m.dentally_id}  ({m.name})  [{m.snapshot_count} snapshots]")

    if unmatched:
        print("\n=== Unmatched (NOT migrated) ===")
        for u in unmatched:
            print(f"  old_id={u.old_id}  name={u.name!r}  dentally_id_field={u.dentally_id_field!r}")

    to_migrate = [m for m in matches if m.method != "skip"]
    print(f"\nSummary: {len(to_migrate)} to migrate, "
          f"{sum(1 for m in matches if m.method == 'skip')} already correct, "
          f"{len(unmatched)} unmatched")

    if dry_run and to_migrate:
        print("\nRun with --execute to copy the data.")
    if unmatched:
        print("WARNING: unmatched docs were NOT migrated. Check names against Dentally table above.")


def run(dry_run: bool) -> int:
    from config.settings import get_settings
    from firestore.client import get_firestore_client

    settings = get_settings()
    id_to_name, name_to_id = _load_dentally_practitioners(settings)

    db = get_firestore_client()
    matches, unmatched = _load_and_match(db, id_to_name, name_to_id)

    if not dry_run:
        to_migrate = [m for m in matches if m.method != "skip"]
        copied_old_ids: list[str] = []
        for m in to_migrate:
            count = _copy_kpi_snapshots(db, m.old_id, m.dentally_id)
            m.snapshot_count = count
            copied_old_ids.append(m.old_id)
            log.info("Copied snapshots", old_id=m.old_id, dentally_id=m.dentally_id, count=count)

        if copied_old_ids:
            print("\n=== Old doc IDs to delete manually (after verifying new docs) ===")
            for old_id in copied_old_ids:
                print(f"  practitioners/{old_id}")
            print()

    _print_report(matches, unmatched, dry_run)
    return 1 if unmatched else 0


def main() -> None:
    import logging
    import structlog as _structlog

    parser = argparse.ArgumentParser(
        description="Copy n8n practitioner docs to Dentally-ID-based Firestore paths. Never deletes."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Copy data to new paths. Default is dry-run (read-only).",
    )
    args = parser.parse_args()

    _structlog.configure(
        wrapper_class=_structlog.make_filtering_bound_logger(logging.INFO)
    )
    sys.exit(run(dry_run=not args.execute))


if __name__ == "__main__":
    main()
