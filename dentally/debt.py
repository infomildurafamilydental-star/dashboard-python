"""Fetches outstanding debt and aging buckets from the Dentally API.

Debt is a point-in-time snapshot — no date range. All invoices are fetched
and aged client-side using amount_outstanding and dated_on, matching the
n8n workflow exactly.
"""
from datetime import date, datetime, timedelta, timezone

from dentally.client import DentallyClient

_AEST = timezone(timedelta(hours=10))


def _today_aest() -> date:
    return datetime.now(_AEST).date()


def fetch_debt(client: DentallyClient) -> dict:
    """Fetch total outstanding debt and aging breakdown.

    Returns keys:
        debt                — total outstanding balance
        debtAging0to30
        debtAging30to60
        debtAging60to90
        debtAging90plus
    """
    invoices = client.paginate("/invoices")

    today = _today_aest()
    total = 0.0
    bucket_0_30 = 0.0
    bucket_31_60 = 0.0
    bucket_61_90 = 0.0
    bucket_90_plus = 0.0

    for inv in invoices:
        outstanding = _to_float(inv.get("amount_outstanding", 0))
        if outstanding <= 0:
            continue

        dated_on = inv.get("dated_on", "")
        try:
            invoice_date = date.fromisoformat(dated_on)
        except (ValueError, TypeError):
            continue

        age_days = (today - invoice_date).days

        total += outstanding
        if age_days <= 30:
            bucket_0_30 += outstanding
        elif age_days <= 60:
            bucket_31_60 += outstanding
        elif age_days <= 90:
            bucket_61_90 += outstanding
        else:
            bucket_90_plus += outstanding

    return {
        "debt": round(total, 2),
        "debtAging0to30": round(bucket_0_30, 2),
        "debtAging30to60": round(bucket_31_60, 2),
        "debtAging60to90": round(bucket_61_90, 2),
        "debtAging90plus": round(bucket_90_plus, 2),
    }


def _to_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
