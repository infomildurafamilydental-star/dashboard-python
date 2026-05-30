from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, sentinel

import pytest

from firestore.writer import write_kpi_snapshot, write_practitioner_snapshot


SNAPSHOT = {
    "income": 5000.0,
    "debt": 1200.0,
    "appointments": 42,
}

TARGET_DATE = date(2026, 4, 24)


def _make_db(existing_data: dict | None = None) -> tuple[MagicMock, MagicMock]:
    """Return (db_mock, doc_ref_mock). existing_data=None means doc doesn't exist."""
    db = MagicMock()
    doc_ref = MagicMock()
    db.collection.return_value.document.return_value = doc_ref

    existing = MagicMock()
    existing.exists = existing_data is not None
    existing.to_dict.return_value = existing_data or {}
    doc_ref.get.return_value = existing

    return db, doc_ref


# ---------------------------------------------------------------------------
# write_kpi_snapshot
# ---------------------------------------------------------------------------

def test_write_kpi_snapshot_new_doc():
    db, doc_ref = _make_db(existing_data=None)

    doc_id = write_kpi_snapshot(db, SNAPSHOT, TARGET_DATE, "kpi_snapshots")

    assert doc_id == "2026-04-24"
    doc_ref.set.assert_called_once()
    written = doc_ref.set.call_args[0][0]
    assert written["income"] == 5000.0
    assert written["_source"] == "python"
    assert "_updated_at" in written


def test_write_kpi_snapshot_preserves_manual_fields():
    existing = {
        "income": 4900.0,
        "npsScore": 9.2,
        "avgLifetimeValue": 1500.0,
        "referralSources": {"friend": 10},
    }
    db, doc_ref = _make_db(existing_data=existing)

    doc_id = write_kpi_snapshot(db, SNAPSHOT, TARGET_DATE, "kpi_snapshots")

    assert doc_id == "2026-04-24"
    written = doc_ref.set.call_args[0][0]
    # Calculated field comes from new snapshot
    assert written["income"] == 5000.0
    # Manual fields preserved from existing doc
    assert written["npsScore"] == 9.2
    assert written["avgLifetimeValue"] == 1500.0
    assert written["referralSources"] == {"friend": 10}
    # googleReviews is now auto-calculated — not in MANUAL_FIELDS


def test_write_kpi_snapshot_does_not_preserve_non_manual_fields():
    existing = {"income": 4900.0, "someOtherField": "old"}
    db, doc_ref = _make_db(existing_data=existing)

    write_kpi_snapshot(db, SNAPSHOT, TARGET_DATE, "kpi_snapshots")

    written = doc_ref.set.call_args[0][0]
    # Non-manual field from old doc must NOT bleed into the new write
    assert "someOtherField" not in written


def test_write_kpi_snapshot_dry_run():
    db, doc_ref = _make_db(existing_data=None)

    doc_id = write_kpi_snapshot(db, SNAPSHOT, TARGET_DATE, "kpi_snapshots", dry_run=True)

    assert doc_id == "2026-04-24"
    doc_ref.set.assert_not_called()


def test_write_kpi_snapshot_uses_correct_doc_id():
    db, doc_ref = _make_db()
    target = date(2026, 1, 5)
    write_kpi_snapshot(db, SNAPSHOT, target, "kpi_snapshots_v2")
    db.collection.assert_called_with("kpi_snapshots_v2")
    db.collection.return_value.document.assert_called_with("2026-01-05")


# ---------------------------------------------------------------------------
# write_practitioner_snapshot
# ---------------------------------------------------------------------------

def _make_prac_db() -> tuple[MagicMock, MagicMock]:
    """Return (db_mock, prac_doc_ref_mock) for practitioner sub-collection path."""
    db = MagicMock()
    prac_doc_ref = MagicMock()
    (
        db.collection.return_value
        .document.return_value
        .collection.return_value
        .document.return_value
    ) = prac_doc_ref
    return db, prac_doc_ref


def test_write_practitioner_snapshot():
    db, prac_doc_ref = _make_prac_db()
    prac_snapshot = {"practitionerId": "prac-1", "income": 2000.0}

    doc_id = write_practitioner_snapshot(db, "prac-1", prac_snapshot, TARGET_DATE, collection="kpi_snapshots")

    assert doc_id == "2026-04-24"
    prac_doc_ref.set.assert_called_once()
    written = prac_doc_ref.set.call_args[0][0]
    assert written["practitionerId"] == "prac-1"
    assert written["income"] == 2000.0
    assert written["_source"] == "python"
    assert "_updated_at" in written


def test_write_practitioner_snapshot_correct_path():
    db, _ = _make_prac_db()
    write_practitioner_snapshot(db, "prac-42", {}, TARGET_DATE, collection="kpi_snapshots_v2")

    db.collection.assert_called_with("practitioners")
    db.collection.return_value.document.assert_called_with("prac-42")
    db.collection.return_value.document.return_value.collection.assert_called_with("kpi_snapshots_v2")
    db.collection.return_value.document.return_value.collection.return_value.document.assert_called_with("2026-04-24")


def test_write_practitioner_snapshot_dry_run():
    db, prac_doc_ref = _make_prac_db()

    doc_id = write_practitioner_snapshot(db, "prac-1", {}, TARGET_DATE, dry_run=True)

    assert doc_id == "2026-04-24"
    prac_doc_ref.set.assert_not_called()
